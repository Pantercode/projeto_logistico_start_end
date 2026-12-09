// Autopiloto: ciclo autônomo que roda sozinho a cada N minutos.
//  1. Classifica e trata os casos de EHA sem classificação (fecha os que passam nos guardrails)
//  2. Checa o estado ao vivo contra os limites e dispara alertas deduplicados (determinístico, sem LLM)
//  3. Checa o farol dos 26 KPIs do último dia fechado e alerta os CRÍTICOS
//  4. (com LLM) pede ao agente um briefing de turno com diagnóstico e ações
//  5. Entrega alertas pendentes por webhook
import { randomUUID } from 'node:crypto';
import { RULES } from '../config.js';
import { nowIso } from '../db.js';
import { kpiScorecard, liveSnapshot, martsAvailable } from '../domain/metrics.js';
import { applyEhaDecision, createAlert, getEhaCase } from '../domain/operations.js';
import { classifyCase } from './eha_classifier.js';
import { AgentHarness } from './harness.js';
import { deliverPendingAlerts } from './notifier.js';
import { buildTools } from './tools.js';

// Um ciclo do autopiloto: classifica os casos de EHA abertos, dispara os alertas determinísticos,
// pede um briefing curto ao modelo e entrega o que estiver pendente no webhook.
export async function runAutopilot(db, llm, { maxCases = 15, brief = true, log = () => {} } = {}) {
  const runId = randomUUID();
  const started = nowIso();
  db.prepare(`INSERT INTO agent_runs (run_id, started_at, trigger, goal, status) VALUES (?,?,?,?, 'RODANDO')`)
    .run(runId, started, 'AUTOPILOT', 'Ciclo autônomo: EHA + alertas + briefing');
  const step = (n, kind, name, input, output) => db.prepare(
    'INSERT INTO agent_steps (run_id, step_no, kind, name, input, output, created_at) VALUES (?,?,?,?,?,?,?)',
  ).run(runId, n, kind, name, input ? JSON.stringify(input) : null, output ? JSON.stringify(output).slice(0, 12000) : null, nowIso());

  const summary = { eha: { classified: 0, autoClosed: 0, escalated: 0, errors: 0 }, alerts: [], brief: null };
  let n = 0;

  // 1) EHA
  const pending = db.prepare(`SELECT case_id FROM eha_cases WHERE status = 'ABERTO' AND classified_by IS NULL ORDER BY opened_at LIMIT ?`).all(maxCases);
  for (const { case_id: caseId } of pending) {
    n += 1;
    try {
      const c = getEhaCase(db, caseId);
      const out = await classifyCase(c, { llm });
      applyEhaDecision(db, caseId, { ...out.final, needsHuman: out.needsHuman }, {
        by: out.method === 'IA' ? 'IA' : 'REGRAS', confidence: out.confidence,
        payload: { blockers: out.blockers, justification: out.justification, evidences: out.evidences, trace: out.trace },
        close: out.autoClose,
      });
      summary.eha.classified += 1;
      if (out.autoClose) summary.eha.autoClosed += 1;
      else summary.eha.escalated += 1;
      step(n, 'TOOL_RESULT', 'classify_eha_case', { caseId }, { method: out.method, final: out.final, confidence: out.confidence, autoClose: out.autoClose, blockers: out.blockers });
      log(`EHA ${caseId}: ${out.final.responsibility}/${out.final.resolution} conf=${out.confidence} ${out.autoClose ? 'FECHADO' : 'ESCALADO'}`);
    } catch (err) {
      summary.eha.errors += 1;
      step(n, 'ERROR', 'classify_eha_case', { caseId }, { error: err.message });
    }
  }

  // 2) estado ao vivo x limites
  const snap = liveSnapshot(db);
  const A = RULES.alerts;
  const checks = [
    [snap.backlog.total > A.backlog_max_packages, 'BACKLOG_ALTO', 'CRITICO', `Backlog em ${snap.backlog.total} pacotes`,
      `Backlog (recebido sem packed) acima do limite de ${A.backlog_max_packages}. Envelhecido > ${A.backlog_max_age_hours}h: ${snap.backlog.aged}.`],
    [snap.slaRisk.atRisk >= A.sla_at_risk_min_packages, 'SLA_EM_RISCO', snap.slaRisk.overdue > 0 ? 'CRITICO' : 'ATENCAO',
      `${snap.slaRisk.atRisk} pacotes com CPT em risco`, `${snap.slaRisk.atRisk} pacotes sem packed com CPT nas próximas ${snap.slaRisk.windowHours}h (${snap.slaRisk.overdue} já vencidos).`],
    [snap.eha.waitingHuman > 0, 'EHA_ENVELHECIDO', 'ATENCAO', `${snap.eha.waitingHuman} casos de EHA aguardando humano`,
      'A IA classificou, mas os guardrails exigem aprovação humana (baixa confiança, indenização alta, severidade crítica ou divergência).'],
  ];
  for (const [cond, type, severity, title, body] of checks) {
    if (!cond) continue;
    const r = createAlert(db, { source: 'AGENTE_IA', alertType: type, severity, title, body, payload: snap, dedupKey: `AUTO:${type}` });
    if (!r.deduplicated) summary.alerts.push(title);
  }

  // 3) farol dos 26 KPIs
  if (martsAvailable(db)) {
    const sc = kpiScorecard(db);
    const critical = sc.kpis.filter((k) => k.status === 'CRITICO');
    if (critical.length) {
      const body = critical.map((k) => `• ${k.kpi_name}: ${k.value} (meta ${k.target})`).join('\n');
      const r = createAlert(db, { source: 'AGENTE_IA', alertType: 'OUTRO', severity: 'ATENCAO', title: `${critical.length} KPIs críticos em ${sc.date}`, body, dedupKey: `AUTO:KPI:${sc.date}` });
      if (!r.deduplicated) summary.alerts.push(`${critical.length} KPIs críticos`);
    }
  }

  // 4) briefing pelo agente (opcional)
  if (brief && llm?.available) {
    try {
      const harness = new AgentHarness({ db, llm, registry: buildTools({ db, llm, autonomy: 'ASSISTIDO' }), maxSteps: 8 });
      const r = await harness.run({
        trigger: 'AUTOPILOT',
        goal: 'Faça o briefing do turno atual em até 10 linhas: estado ao vivo (backlog, CPT em risco, EHA), os KPIs críticos do último dia e as 3 ações mais importantes agora, com dono sugerido (líder de turno, EHA, outbound, RH, segurança).',
      });
      summary.brief = r.answer;
    } catch (err) {
      summary.brief = `briefing indisponível: ${err.message}`;
    }
  }

  // 5) entrega
  summary.delivery = await deliverPendingAlerts(db);
  db.prepare(`UPDATE agent_runs SET finished_at=?, status='OK', steps=?, final_answer=? WHERE run_id=?`)
    .run(nowIso(), n, JSON.stringify(summary), runId);
  return { runId, ...summary };
}
