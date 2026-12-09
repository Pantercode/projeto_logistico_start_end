// Front-end do SOC Flow (JS puro, sem build).
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || v === '' ? '—' : (typeof v === 'number' ? v.toLocaleString('pt-BR', { maximumFractionDigits: d }) : esc(v)));

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts, body: opts.body ? JSON.stringify(opts.body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove('show'), 3500);
}
function table(rows, cols, { onClick } = {}) {
  if (!rows?.length) return '<p class="muted">Sem registros.</p>';
  const head = cols.map((c) => `<th class="${c.num ? 'num' : ''}">${esc(c.label)}</th>`).join('');
  const body = rows.map((r, i) => `<tr class="${onClick ? 'click' : ''}" data-i="${i}">${cols.map((c) => {
    const v = c.render ? c.render(r) : fmt(r[c.key], c.d);
    return `<td class="${c.num ? 'num' : ''}">${v}</td>`;
  }).join('')}</tr>`).join('');
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
function bindRows(container, rows, onClick) {
  $$('tr.click', container).forEach((tr) => tr.addEventListener('click', () => onClick(rows[Number(tr.dataset.i)])));
}
const pill = (v) => `<span class="pill ${esc(v)}">${esc(v ?? '—')}</span>`;
const plot = (el, data, layout = {}) => window.Plotly?.react(el, data, {
  margin: { t: 10, r: 10, b: 40, l: 50 }, paper_bgcolor: 'transparent', plot_bgcolor: 'transparent',
  font: { family: 'Segoe UI, system-ui', size: 12, color: '#344054' }, xaxis: { gridcolor: '#eef2f6' }, yaxis: { gridcolor: '#eef2f6' },
  legend: { orientation: 'h', y: -0.2 }, ...layout,
}, { displayModeBar: false, responsive: true });

let REF = null;
const loaders = {};

// ---------------------------------------------------------------- navegação
$$('#nav a').forEach((a) => a.addEventListener('click', () => show(a.dataset.view)));
$$('[data-refresh]').forEach((b) => b.addEventListener('click', () => loaders[b.dataset.refresh]?.()));
function show(view) {
  $$('#nav a').forEach((a) => a.classList.toggle('active', a.dataset.view === view));
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
  loaders[view]?.().catch((e) => toast(e.message));
}

// ------------------------------------------------------------------- painel
loaders.painel = async () => {
  const [live, alerts] = await Promise.all([api('/api/live'), api('/api/alerts')]);
  const tile = (label, value, sub, cls = '') => `<div class="tile ${cls}"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;
  $('#live-tiles').innerHTML = [
    tile('Backlog (sem packed)', fmt(live.backlog.total, 0), `${fmt(live.backlog.aged, 0)} envelhecidos > 6h`, live.backlog.total > 600 ? 'crit' : 'ok'),
    tile('CPT em risco', fmt(live.slaRisk.atRisk, 0), `${fmt(live.slaRisk.overdue, 0)} já vencidos`, live.slaRisk.overdue > 0 ? 'crit' : live.slaRisk.atRisk > 50 ? 'warn' : 'ok'),
    tile('EHA aberto', fmt(live.eha.open, 0), `${fmt(live.eha.unclassified, 0)} sem classificação • ${fmt(live.eha.waitingHuman, 0)} aguardam humano`, live.eha.waitingHuman ? 'warn' : ''),
    tile('Recebidos (1h)', fmt(live.lastHour.received ?? 0, 0), 'bipe received'),
    tile('Packed (1h)', fmt(live.lastHour.packed ?? 0, 0), `${fmt(live.lastHour.missorts ?? 0, 0)} missorts`),
    tile('Expedidos (1h)', fmt(live.lastHour.dispatched ?? 0, 0), 'bipe lh_transporting'),
  ].join('');
  $('#live-queues').innerHTML = Object.entries(live.queues).map(([id, q]) => `
    <div style="margin-bottom:10px"><div style="display:flex;justify-content:space-between"><span>${esc(q.name)}</span>
    <span class="muted">${fmt(q.waiting, 0)} na fila • ${fmt(q.inducted, 0)} na esteira • cap ${fmt(q.capacityPerHour, 0)}/h</span></div>
    <div class="bar"><span style="width:${Math.min(100, (100 * q.waiting) / Math.max(1, q.capacityPerHour))}%"></span></div></div>`).join('');
  $('#live-trips').innerHTML = table(live.trips, [
    { label: 'Rota', render: (r) => `${esc(r.route_id)} · ${esc(r.route_name)}` }, { label: 'Doca', key: 'dock' },
    { label: 'Partida (CPT)', key: 'scheduled_departure' }, { label: 'Pacotes', key: 'packages_loaded', num: true },
    { label: 'OPR %', key: 'opr_pct', num: true },
  ]);
  $('#live-alerts').innerHTML = table(alerts.slice(0, 8), [
    { label: 'Quando', key: 'created_at' }, { label: 'Sev.', render: (r) => pill(r.severity === 'CRITICO' ? 'CRITICO' : r.severity === 'ATENCAO' ? 'ATENCAO' : 'INFO') },
    { label: 'Alerta', render: (r) => `<b>${esc(r.title)}</b><br><span class="muted">${esc(r.body).slice(0, 160)}</span>` },
  ]);
  try {
    const bl = await api('/api/kpis/backlog?hours=48');
    plot($('#chart-backlog'), [
      { x: bl.map((r) => r.hour_start), y: bl.map((r) => r.backlog_total), type: 'scatter', mode: 'lines', fill: 'tozeroy', name: 'Backlog', line: { color: '#0f766e' } },
      { x: bl.map((r) => r.hour_start), y: bl.map((r) => r.backlog_aged), type: 'scatter', mode: 'lines', name: 'Envelhecido > 6h', line: { color: '#b91c1c' } },
    ]);
  } catch (e) { $('#chart-backlog').innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
};

// --------------------------------------------------------------------- KPIs
loaders.kpis = async () => {
  const sc = await api('/api/kpis/scorecard');
  $('#kpi-date').textContent = `Dia de referência: ${sc.date}`;
  const pillars = {};
  for (const k of sc.kpis) (pillars[k.pillar] ||= []).push(k);
  $('#kpi-pillars').innerHTML = Object.entries(pillars).map(([p, ks]) => `<div class="card pillar"><h3>${esc(p)}</h3>${table(ks, [
    { label: 'KPI', key: 'kpi_name' }, { label: 'Valor', render: (r) => `${fmt(r.value, 2)} <span class="muted">${esc(r.unit)}</span>`, num: true },
    { label: 'Meta', render: (r) => (r.target === null ? '—' : `${r.direction === 'higher_better' ? '≥' : '≤'} ${fmt(r.target, 2)}`), num: true },
    { label: 'Média 7d', key: 'avg_7d', num: true, d: 2 }, { label: 'W-1', key: 'value_w1', num: true, d: 2 },
    { label: 'Farol', render: (r) => pill(r.status) },
  ], { onClick: true })}</div>`).join('');
  $$('#kpi-pillars .pillar').forEach((el, idx) => bindRows(el, Object.values(pillars)[idx], loadSeries));
  loadSeries(sc.kpis.find((k) => k.kpi_id === 'cpt_on_time_pct') || sc.kpis[0]);
};
async function loadSeries(k) {
  const s = await api(`/api/kpis/series/${k.kpi_id}?days=30`);
  $('#kpi-series-title').textContent = `${k.kpi_name} — últimos ${s.length} dias`;
  const colors = s.map((r) => ({ OK: '#15803d', ATENCAO: '#b45309', CRITICO: '#b91c1c' }[r.status] || '#475467'));
  const data = [{ x: s.map((r) => r.kpi_date), y: s.map((r) => r.value), type: 'bar', marker: { color: colors }, name: k.kpi_name }];
  if (k.target !== null) data.push({ x: s.map((r) => r.kpi_date), y: s.map(() => k.target), mode: 'lines', name: 'Meta', line: { dash: 'dash', color: '#1d2433' } });
  plot($('#chart-kpi'), data);
}

// ------------------------------------------------------------------ inbound
loaders.inbound = async () => {
  const f = $('#form-receive');
  if (!f.sellerId.options.length) {
    f.sellerId.innerHTML = REF.sellers.map((s) => `<option value="${esc(s.seller_id)}">${esc(s.seller_name)} (${esc(s.tier)})</option>`).join('');
    f.routeId.innerHTML = REF.routes.map((r) => `<option value="${esc(r.route_id)}">${esc(r.route_id)} · ${esc(r.route_name)} (CPT ${esc(r.cutoff_time)})</option>`).join('');
  }
  const recent = await api('/api/inbound/recent');
  $('#recent-inbound').innerHTML = table(recent, [
    { label: 'Pacote', key: 'package_id' }, { label: 'Produto', key: 'product_name' }, { label: 'Classe', key: 'size_class' },
    { label: 'Declarado', key: 'seller_declared_size' }, { label: 'Rota', key: 'route_id' }, { label: 'Status', render: (r) => pill(r.status) },
  ]);
};
$('#form-receive').addEventListener('input', async (e) => {
  const f = e.currentTarget;
  const vals = ['weightKg', 'lengthCm', 'widthCm', 'heightCm'].map((n) => Number(f[n].value));
  if (vals.some((v) => !(v > 0))) return;
  try {
    const p = await api('/api/inbound/preview', { method: 'POST', body: { weightKg: vals[0], lengthCm: vals[1], widthCm: vals[2], heightCm: vals[3] } });
    const declared = f.sellerDeclaredSize.value;
    $('#size-preview').innerHTML = `Classe medida: <b>${p.sizeClass}</b> → esteira <b>${p.conveyor}</b>${declared && declared !== p.sizeClass ? ` • <span style="color:#b45309">seller declarou ${declared}</span>` : ''}`;
  } catch { /* ignora */ }
});
$('#form-receive').addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const body = Object.fromEntries(new FormData(f));
  body.isFragile = f.isFragile.checked;
  for (const k of Object.keys(body)) if (body[k] === '') delete body[k];
  try {
    const r = await api('/api/inbound/receive', { method: 'POST', body });
    $('#receive-result').className = 'result';
    $('#receive-result').innerHTML = `✔ <b>${r.packageId}</b> (${r.trackingCode}) • classe ${r.sizeClass} → ${r.conveyor} • CPT prometido ${r.promisedDispatchAt}${r.warnings.map((w) => `<br>⚠ ${esc(w)}`).join('')}`;
    loaders.inbound();
  } catch (err) { $('#receive-result').className = 'result err'; $('#receive-result').textContent = err.message; }
});

// ----------------------------------------------------------------- esteiras
loaders.esteiras = async () => {
  const sel = $('#conveyor-select');
  if (!sel.options.length) sel.innerHTML = REF.conveyors.map((c) => `<option value="${c.conveyor_id}">${esc(c.conveyor_name)}</option>`).join('');
  const q = await api(`/api/conveyors/queue?conveyor=${sel.value}`);
  $('#conveyor-queue').innerHTML = table(q.packages, [
    { label: 'Pacote', key: 'package_id' }, { label: 'Produto', key: 'product_name' }, { label: 'Classe', key: 'size_class' },
    { label: 'Rota', key: 'route_id' }, { label: 'Recebido', key: 'received_at' }, { label: 'CPT', key: 'promised_dispatch_at' },
    { label: 'Status', render: (r) => pill(r.status) },
    { label: '', render: (r) => (r.status === 'RECEBIDO'
      ? `<button class="small" data-act="induct" data-id="${r.package_id}">Induzir</button>`
      : `<button class="small" data-act="sort" data-id="${r.package_id}">Triar (packed)</button>`) },
  ]);
  $$('#conveyor-queue button').forEach((b) => b.addEventListener('click', async () => {
    try {
      const r = await api(`/api/conveyors/${b.dataset.act}`, { method: 'POST', body: { id: b.dataset.id } });
      toast(b.dataset.act === 'induct' ? `${r.packageId} induzido em ${r.conveyor}` : `${r.packageId} packed na TO da ${r.routeId}`);
      loaders.esteiras();
    } catch (err) { toast(err.message); }
  }));
};
$('#conveyor-select').addEventListener('change', () => loaders.esteiras());

// ----------------------------------------------------------------- outbound
loaders.outbound = async () => {
  const rsel = $('#ready-route');
  if (rsel.options.length <= 1) rsel.innerHTML += REF.routes.map((r) => `<option value="${r.route_id}">${esc(r.route_id)} · ${esc(r.route_name)}</option>`).join('');
  const [ready, trips] = await Promise.all([api(`/api/outbound/ready${rsel.value ? `?routeId=${rsel.value}` : ''}`), api('/api/outbound/trips')]);
  $('#ready-list').innerHTML = table(ready, [
    { label: 'Pacote', key: 'package_id' }, { label: 'Classe', key: 'size_class' }, { label: 'Rota', key: 'route_id' },
    { label: 'CPT', key: 'promised_dispatch_at' }, { label: '', render: (r) => `<button class="small" data-id="${r.package_id}">Carregar</button>` },
  ]);
  $$('#ready-list button').forEach((b) => b.addEventListener('click', async () => {
    try {
      const r = await api('/api/outbound/load', { method: 'POST', body: { id: b.dataset.id } });
      toast(`${r.packageId} → ${r.tripId} ${r.cptOnTime ? '(no CPT)' : '(FORA do CPT prometido)'}`);
      loaders.outbound();
    } catch (err) { toast(err.message); }
  }));
  $('#trip-list').innerHTML = table(trips, [
    { label: 'Viagem', key: 'trip_id' }, { label: 'Doca', key: 'dock' }, { label: 'Partida', key: 'scheduled_departure' },
    { label: 'Pacotes', key: 'packages_loaded', num: true }, { label: 'Veíc.', render: (r) => `${r.vehicles}× ${esc(r.vehicle_type)}` },
    { label: 'OPR %', key: 'opr_pct', num: true }, { label: '', render: (r) => `<button class="small" data-trip="${r.trip_id}">Expedir</button>` },
  ]);
  $$('#trip-list button').forEach((b) => b.addEventListener('click', async () => {
    try {
      const r = await api('/api/outbound/dispatch', { method: 'POST', body: { tripId: b.dataset.trip } });
      toast(`${r.tripId}: ${r.packages} pacotes expedidos (atraso ${r.delayMin} min)`);
      loaders.outbound();
    } catch (err) { toast(err.message); }
  }));
};
$('#ready-route').addEventListener('change', () => loaders.outbound());

// ---------------------------------------------------------------------- EHA
loaders.eha = async () => {
  const cases = await api(`/api/eha/cases?status=${$('#eha-filter').value}`);
  $('#eha-list').innerHTML = table(cases, [
    { label: 'Caso', key: 'case_id' }, { label: 'Aberto', key: 'opened_at' }, { label: 'Motivo', key: 'reason' },
    { label: 'Responsável', render: (r) => esc(r.responsibility ?? '—') }, { label: 'Tratativa', render: (r) => esc(r.resolution ?? '—') },
    { label: 'Por', render: (r) => esc(r.classified_by ?? '—') }, { label: 'Conf.', key: 'ai_confidence', num: true, d: 2 },
    { label: 'Status', render: (r) => pill(r.status) },
  ], { onClick: true });
  bindRows($('#eha-list'), cases, (c) => showCase(c.case_id));
};
$('#eha-filter').addEventListener('change', () => loaders.eha());
async function showCase(id) {
  const c = await api(`/api/eha/cases/${id}`);
  const p = c.ai_payload;
  $('#eha-detail').innerHTML = `<h3>${esc(c.case_id)} ${pill(c.status)}</h3>
    <div class="kv"><b>Pacote</b><span>${esc(c.package_id)} · ${esc(c.size_class)} · ${esc(c.product_name)}</span>
    <b>Seller</b><span>${esc(c.seller_name)} (embalagem ${fmt(c.packaging_score, 2)})</span>
    <b>Motivo</b><span>${esc(c.reason)}</span><b>Descrição</b><span>${esc(c.description)}</span>
    <b>Classificação</b><span>${esc(c.process_stage ?? '—')} · ${esc(c.damage_type ?? '—')} · <b>${esc(c.responsibility ?? '—')}</b> → ${esc(c.resolution ?? '—')} (${esc(c.severity ?? '—')})</span>
    <b>Por / confiança</b><span>${esc(c.classified_by ?? '—')} / ${fmt(c.ai_confidence, 2)}</span>
    ${p?.blockers?.length ? `<b>Bloqueios</b><span>${p.blockers.map(esc).join('<br>')}</span>` : ''}
    ${p?.justification ? `<b>Justificativa</b><span>${esc(p.justification)}</span>` : ''}</div>
    <div style="display:flex;gap:8px;margin-top:12px">
      <button id="btn-classify" ${c.status === 'RESOLVIDO' ? 'disabled' : ''}>Classificar com IA</button>
      ${c.status === 'AGUARDANDO_HUMANO' || c.status === 'EM_ANALISE' ? '<button class="ghost" id="btn-approve">Aprovar sugestão e fechar</button>' : ''}
    </div><div id="classify-out"></div>`;
  $('#btn-classify')?.addEventListener('click', async (e) => {
    e.target.disabled = true;
    try {
      const r = await api(`/api/eha/cases/${id}/classify`, { method: 'POST', body: { apply: true } });
      toast(`${r.method}: ${r.final.responsibility} → ${r.final.resolution} (conf ${r.confidence}) ${r.autoClose ? 'FECHADO' : 'ESCALADO'}`);
      await showCase(id);
      $('#classify-out').innerHTML = `<pre class="json">${esc(JSON.stringify({ final: r.final, confidence: r.confidence, blockers: r.blockers, evidences: r.evidences, agreement: r.trace?.agreement, rules: r.trace?.rules?.classification }, null, 2))}</pre>`;
      loaders.eha();
    } catch (err) { toast(err.message); e.target.disabled = false; }
  });
  $('#btn-approve')?.addEventListener('click', async () => {
    try {
      await api(`/api/eha/cases/${id}/decide`, { method: 'POST', body: { process_stage: c.process_stage, damage_type: c.damage_type, responsibility: c.responsibility, resolution: c.resolution === 'AGUARDANDO_ANALISE' ? 'INDENIZAR' : c.resolution, severity: c.severity, close: true, reviewedAi: true } });
      toast('Aprovado e fechado');
      showCase(id); loaders.eha();
    } catch (err) { toast(err.message); }
  });
}
$('#form-eha').addEventListener('submit', async (e) => {
  e.preventDefault();
  const f = e.currentTarget;
  const body = { packageId: f.packageId.value.trim(), reason: f.reason.value, description: f.description.value };
  const file = f.photo.files[0];
  if (file) {
    const b64 = await new Promise((res) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(',')[1]); r.readAsDataURL(file); });
    body.photo = { mimeType: file.type, base64: b64 };
  }
  try {
    const r = await api('/api/eha/cases', { method: 'POST', body });
    $('#eha-result').className = 'result';
    $('#eha-result').textContent = `Caso ${r.caseId} aberto.`;
    f.reset(); loaders.eha(); showCase(r.caseId);
  } catch (err) { $('#eha-result').className = 'result err'; $('#eha-result').textContent = err.message; }
});
$('#btn-autopilot').addEventListener('click', async (e) => {
  e.target.disabled = true; e.target.textContent = 'IA trabalhando…';
  try {
    const r = await api('/api/agent/autopilot', { method: 'POST', body: { maxCases: 10 } });
    toast(`Autopiloto: ${r.eha.classified} classificados, ${r.eha.autoClosed} fechados, ${r.eha.escalated} escalados`);
    loaders.eha();
  } catch (err) { toast(err.message); }
  e.target.disabled = false; e.target.textContent = 'Rodar autopiloto da IA';
});

// --------------------------------------------------------------- segurança
const RITUALS = { DSSMA: 'DSSMA (diálogo de segurança)', GINASTICA_LABORAL: 'Ginástica laboral', OPA: 'OPA (observação)', SAFETY_WALK: 'Safety Walk' };
loaders.seguranca = async () => {
  const s = await api('/api/safety/today');
  $('#spi-shift').textContent = `— ${s.shiftDate} · ${s.shift}`;
  const done = Object.fromEntries(s.rituals.filter((r) => r.shift === s.shift).map((r) => [r.ritual, r]));
  $('#ritual-list').innerHTML = Object.entries(RITUALS).map(([k, label]) => `
    <label class="check" style="display:flex;gap:10px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)">
      <input type="checkbox" data-ritual="${k}" ${done[k]?.done ? 'checked' : ''}/> <span style="flex:1">${label}</span>
      <span class="muted">${done[k] ? `${done[k].done ? 'feito' : 'não feito'} · ${esc(done[k].recorded_by ?? '')}` : 'pendente'}</span></label>`).join('');
  $$('#ritual-list input').forEach((cb) => cb.addEventListener('change', async () => {
    await api('/api/safety/ritual', { method: 'POST', body: { shiftDate: s.shiftDate, shift: s.shift, ritual: cb.dataset.ritual, done: cb.checked, recordedBy: 'APP' } });
    toast('Checklist atualizado'); loaders.seguranca();
  }));
  $('#incident-list').innerHTML = table(s.incidents, [
    { label: 'Quando', key: 'occurred_at' }, { label: 'Tipo', key: 'incident_type' }, { label: 'Área', key: 'area' }, { label: 'Descrição', key: 'description' },
  ]);
};
$('#form-incident').addEventListener('submit', async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.currentTarget));
  try {
    const r = await api('/api/safety/incident', { method: 'POST', body });
    $('#incident-result').textContent = `Registrado ${r.incidentId}`; e.currentTarget.reset(); loaders.seguranca();
  } catch (err) { $('#incident-result').textContent = err.message; }
});

// ------------------------------------------------------------------- agente
const history = [];
function addMsg(role, text, meta = '') {
  const div = document.createElement('div');
  div.className = `msg ${role}`;
  div.innerHTML = `${esc(text)}${meta ? `<div class="meta">${esc(meta)}</div>` : ''}`;
  $('#chat-log').appendChild(div);
  $('#chat-log').scrollTop = 1e9;
}
async function ask(message) {
  addMsg('user', message);
  const btn = $('#form-chat button');
  btn.disabled = true; btn.textContent = 'Pensando…';
  try {
    const r = await api('/api/agent/chat', { method: 'POST', body: { message, history } });
    addMsg('model', r.answer, `${r.status} • ${r.steps} passos • ${r.writes} ações • ${r.tokens} tokens • run ${r.runId.slice(0, 8)}`);
    history.push({ role: 'user', text: message }, { role: 'model', text: r.answer });
  } catch (err) { addMsg('model', `Erro: ${err.message}`); }
  btn.disabled = false; btn.textContent = 'Enviar';
}
$('#form-chat').addEventListener('submit', (e) => { e.preventDefault(); const m = e.currentTarget.message.value.trim(); e.currentTarget.reset(); if (m) ask(m); });
$$('.chip').forEach((c) => c.addEventListener('click', () => ask(c.textContent)));
loaders.agente = async () => {};

// ---------------------------------------------------------------- auditoria
loaders.auditoria = async () => {
  const [acc, runs] = await Promise.all([api('/api/ai/accuracy'), api('/api/agent/runs')]);
  $('#ai-accuracy').innerHTML = table(acc, [
    { label: 'Método', key: 'classified_by' }, { label: 'Casos', key: 'cases', num: true },
    { label: 'Responsável %', key: 'responsibility_acc_pct', num: true }, { label: 'Estágio %', key: 'stage_acc_pct', num: true },
    { label: 'Dano %', key: 'damage_acc_pct', num: true }, { label: 'Tratativa %', key: 'resolution_acc_pct', num: true },
    { label: 'Conf. média', key: 'avg_confidence', num: true, d: 3 },
  ]);
  $('#agent-runs').innerHTML = table(runs, [
    { label: 'Início', key: 'started_at' }, { label: 'Gatilho', key: 'trigger' }, { label: 'Objetivo', key: 'goal' },
    { label: 'Status', key: 'status' }, { label: 'Passos', key: 'steps', num: true }, { label: 'Tokens', render: (r) => fmt((r.tokens_in || 0) + (r.tokens_out || 0), 0), num: true },
  ], { onClick: true });
  bindRows($('#agent-runs'), runs, async (r) => {
    const d = await api(`/api/agent/runs/${r.run_id}`);
    $('#run-steps').innerHTML = `<p><b>Resposta:</b> ${esc(d.run.final_answer ?? '')}</p>${table(d.steps, [
      { label: '#', key: 'step_no' }, { label: 'Tipo', key: 'kind' }, { label: 'Nome', key: 'name' },
      { label: 'Entrada', render: (s) => `<code>${esc((s.input ?? '').slice(0, 200))}</code>` },
      { label: 'Saída', render: (s) => `<code>${esc((s.output ?? '').slice(0, 300))}</code>` }, { label: 'ms', key: 'duration_ms', num: true },
    ])}`;
  });
};

// --------------------------------------------------------------------- boot
(async function boot() {
  try {
    const [h, ref] = await Promise.all([api('/api/health'), api('/api/reference')]);
    REF = ref;
    $('#shift-badge').textContent = `Turno ${ref.shift} · ${ref.shiftDate}`;
    $('#health').innerHTML = `LLM: ${esc(h.llm)}<br>Autonomia: ${esc(h.autonomy)}<br>Marts: ${esc(h.martsPublishedAt ?? 'não publicados')}`;
    $('#agent-mode').textContent = `modelo ${h.llm} • modo ${h.autonomy}`;
    await loaders.painel();
  } catch (e) { toast(e.message); }
})();
