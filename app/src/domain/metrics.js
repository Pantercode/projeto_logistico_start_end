// Métricas somente-leitura. Duas fontes:
//  1) "ao vivo": estado operacional atual (tabelas OLTP) — backlog, fila por esteira, SLA em risco, EHA aberto
//  2) "validadas": marts publicados pelo dbt (mart_*) — os 26 KPIs. Só passam aqui se os testes do dbt passaram.
// O agente de IA acessa SOMENTE as consultas nomeadas deste arquivo (whitelist), nunca SQL livre.
import { RULES } from '../config.js';
import { nowIso, tableExists } from '../db.js';
import { conveyorFor } from './rules.js';

const OPEN_STATUSES = "('RECEBIDO','INDUZIDO','EM_EHA')";

// Retrato ao vivo do banco operacional: fila por etapa, backlog por tamanho, viagens do dia e EHA aberta.
export function liveSnapshot(db, now = new Date()) {
  const n = nowIso(now);
  const riskLimit = nowIso(new Date(now.getTime() + RULES.sla.at_risk_window_hours * 3600 * 1000));
  const agedLimit = nowIso(new Date(now.getTime() - RULES.alerts.backlog_max_age_hours * 3600 * 1000));

  const backlog = db.prepare(`SELECT size_class, COUNT(*) AS n, SUM(received_at < ?) AS aged
                              FROM packages WHERE status IN ${OPEN_STATUSES} GROUP BY size_class`).all(agedLimit);
  const bySize = Object.fromEntries(['PP', 'P', 'M', 'G', 'BULK'].map((s) => [s, 0]));
  let total = 0;
  let aged = 0;
  for (const r of backlog) {
    bySize[r.size_class] = r.n;
    total += r.n;
    aged += r.aged ?? 0;
  }
  const queues = {};
  for (const c of RULES.conveyors) queues[c.conveyor_id] = { name: c.conveyor_name, waiting: 0, inducted: 0, capacityPerHour: c.capacity_per_hour };
  for (const r of db.prepare(`SELECT size_class, status, COUNT(*) AS n FROM packages WHERE status IN ('RECEBIDO','INDUZIDO') GROUP BY 1, 2`).all()) {
    const q = queues[conveyorFor(r.size_class)];
    if (r.status === 'RECEBIDO') q.waiting += r.n;
    else q.inducted += r.n;
  }
  const slaRisk = db.prepare(`SELECT COUNT(*) AS n, SUM(promised_dispatch_at < ?) AS overdue FROM packages
                              WHERE status IN ${OPEN_STATUSES} AND promised_dispatch_at <= ?`).get(n, riskLimit);
  const eha = db.prepare(`SELECT COUNT(*) AS open, SUM(classified_by IS NULL) AS unclassified,
                          SUM(status = 'AGUARDANDO_HUMANO') AS waiting_human, MIN(opened_at) AS oldest
                          FROM eha_cases WHERE status <> 'RESOLVIDO'`).get();
  const lastHour = nowIso(new Date(now.getTime() - 3600 * 1000));
  const throughput = db.prepare(`SELECT
      SUM(event_type = 'INBOUND_RECEBIDO') AS received,
      SUM(event_type IN ('TRIADO','RETRIADO')) AS packed,
      SUM(event_type = 'EXPEDIDO') AS dispatched,
      SUM(event_type = 'MISSORT_DETECTADO') AS missorts
      FROM package_events WHERE event_at >= ? AND event_at <= ?`).get(lastHour, n);
  const trips = db.prepare(`SELECT t.trip_id, t.route_id, r.route_name, t.dock, t.scheduled_departure, t.packages_loaded,
                            t.vehicles, t.vehicle_type, ROUND(100.0 * t.loaded_m3 / NULLIF(t.capacity_m3, 0), 1) AS opr_pct
                            FROM dock_trips t JOIN routes r USING (route_id) WHERE t.status <> 'EXPEDIDA'
                            ORDER BY t.scheduled_departure LIMIT 20`).all();
  return {
    at: n,
    backlog: { total, aged, bySize },
    queues,
    slaRisk: { atRisk: slaRisk.n ?? 0, overdue: slaRisk.overdue ?? 0, windowHours: RULES.sla.at_risk_window_hours },
    eha: { open: eha.open ?? 0, unclassified: eha.unclassified ?? 0, waitingHuman: eha.waiting_human ?? 0, oldestOpenedAt: eha.oldest },
    lastHour: throughput,
    trips,
  };
}

// ----------------------------------------------------------- marts validados
export function martsAvailable(db) {
  return tableExists(db, 'mart_kpi_long');
}

function requireMarts(db) {
  if (!martsAvailable(db)) {
    const err = new Error('Marts ainda não publicados. Rode o pipeline: python scripts/run_pipeline.py');
    err.status = 503;
    throw err;
  }
}

// Quando o dbt publicou os marts pela última vez (null se ainda não publicou).
export function lastPublish(db) {
  if (!tableExists(db, 'mart__publish_log')) return null;
  return db.prepare('SELECT published_at FROM mart__publish_log ORDER BY published_at DESC LIMIT 1').get()?.published_at ?? null;
}

// Catálogo dos 26 KPIs (nome, pilar, unidade, direção e meta).
export function kpiCatalog(db) {
  requireMarts(db);
  return db.prepare(`SELECT DISTINCT kpi_id, kpi_name, pillar, unit, direction, target FROM mart_kpi_long ORDER BY pillar, kpi_id`).all();
}

/** Último dia fechado (ontem, se hoje ainda está em andamento) com farol de cada KPI + média 7d. */
export function kpiScorecard(db, date) {
  requireMarts(db);
  const ref = date || db.prepare(`SELECT MAX(kpi_date) AS d FROM mart_kpi_long WHERE kpi_date < date('now','localtime')`).get().d;
  const rows = db.prepare(`
    SELECT k.kpi_id, k.kpi_name, k.pillar, k.unit, k.direction, k.target, k.value, k.status,
      (SELECT ROUND(AVG(value), 3) FROM mart_kpi_long w WHERE w.kpi_id = k.kpi_id
         AND w.kpi_date BETWEEN date(?, '-6 day') AND ?) AS avg_7d,
      (SELECT value FROM mart_kpi_long w WHERE w.kpi_id = k.kpi_id AND w.kpi_date = date(?, '-7 day')) AS value_w1
    FROM mart_kpi_long k WHERE k.kpi_date = ? ORDER BY k.pillar, k.kpi_id`).all(ref, ref, ref, ref);
  return { date: ref, kpis: rows };
}

// Série diária de um KPI nos últimos `days` dias fechados.
export function kpiSeries(db, kpiId, days = 14) {
  requireMarts(db);
  const exists = db.prepare('SELECT 1 FROM mart_kpi_long WHERE kpi_id = ? LIMIT 1').get(kpiId);
  if (!exists) throw Object.assign(new Error(`KPI desconhecido: ${kpiId}`), { status: 404 });
  return db.prepare(`SELECT kpi_date, value, target, status FROM mart_kpi_long WHERE kpi_id = ?
                     ORDER BY kpi_date DESC LIMIT ?`).all(kpiId, days).reverse();
}

// Médias por turno dos últimos `days` dias.
export function shiftComparison(db, days = 7) {
  requireMarts(db);
  return db.prepare(`SELECT shift,
      ROUND(AVG(packed_productivity), 1) AS packed_productivity,
      ROUND(AVG(packed_on_time_pct), 1) AS packed_on_time_pct,
      ROUND(AVG(cpt_on_time_pct), 1) AS cpt_on_time_pct,
      ROUND(AVG(missort_pct), 2) AS missort_pct,
      ROUND(AVG(absenteeism_pct), 1) AS absenteeism_pct,
      ROUND(AVG(avg_queue_wait_h), 2) AS avg_queue_wait_h,
      ROUND(AVG(spi_pct), 1) AS spi_pct,
      SUM(damages_operation) AS damages_operation,
      ROUND(AVG(daily_workers), 1) AS daily_workers
    FROM mart_kpi_shift_daily WHERE shift_date >= date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?)
    GROUP BY shift ORDER BY shift`).all(`-${days} day`);
}

// Casos de EHA por responsável, etapa e motivo nos últimos `days` dias.
export function ehaBreakdown(db, days = 7) {
  requireMarts(db);
  return db.prepare(`SELECT responsibility, process_stage, damage_type, SUM(cases) AS cases, ROUND(SUM(cost_brl), 2) AS cost_brl
                     FROM mart_eha_breakdown WHERE opened_date >= date('now','localtime', ?)
                     GROUP BY 1, 2, 3 ORDER BY cases DESC LIMIT 30`).all(`-${days} day`);
}

// OPR, SPR e pontualidade por rota nos últimos `days` dias.
export function routePerformance(db, days = 7) {
  requireMarts(db);
  return db.prepare(`SELECT route_id, route_name, vehicle_type, SUM(trips) AS trips, ROUND(AVG(spr), 1) AS spr,
                     ROUND(AVG(opr_pct), 1) AS opr_pct, ROUND(AVG(cpt_on_time_pct), 1) AS cpt_on_time_pct,
                     ROUND(AVG(avg_departure_delay_min), 1) AS avg_delay_min
                     FROM mart_route_daily WHERE kpi_date >= date('now','localtime', ?)
                     GROUP BY 1, 2, 3 ORDER BY opr_pct`).all(`-${days} day`);
}

// Sellers com mais exceções por 10 mil pacotes.
export function sellerOffenders(db, limit = 10) {
  requireMarts(db);
  return db.prepare(`SELECT seller_id, seller_name, tier, packages, seller_faults, faults_per_10k, size_divergence_pct, seller_cost_brl
                     FROM mart_seller_offenders WHERE packages >= 100 ORDER BY faults_per_10k DESC LIMIT ?`).all(limit);
}

// Backlog hora a hora das últimas `hours` horas.
export function backlogHourly(db, hours = 48) {
  requireMarts(db);
  return db.prepare(`SELECT hour_start, shift, backlog_total, backlog_aged FROM mart_backlog_hourly ORDER BY hour_start DESC LIMIT ?`)
    .all(hours).reverse();
}

// Acurácia da classificação de EHA (IA e regras) contra o gabarito.
export function aiAccuracy(db) {
  if (!tableExists(db, 'eha_ground_truth')) return [];
  // calculado ao vivo (não depende do pipeline) para o painel de auditoria da IA
  return db.prepare(`SELECT e.classified_by, COUNT(*) AS cases,
      ROUND(100.0 * AVG(e.responsibility = g.responsibility), 1) AS responsibility_acc_pct,
      ROUND(100.0 * AVG(e.process_stage = g.process_stage), 1) AS stage_acc_pct,
      ROUND(100.0 * AVG(e.damage_type = g.damage_type), 1) AS damage_acc_pct,
      ROUND(100.0 * AVG(e.resolution = g.resolution), 1) AS resolution_acc_pct,
      ROUND(AVG(e.ai_confidence), 3) AS avg_confidence
    FROM eha_cases e JOIN eha_ground_truth g USING (case_id)
    WHERE e.classified_by IN ('IA','IA_REVISADO','REGRAS') GROUP BY 1`).all();
}
