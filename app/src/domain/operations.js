// Operações do chão do CD: inbound, indução, triagem (packed), outbound, EHA, segurança e alertas.
// Toda função valida estado antes de agir e grava o bipe correspondente em package_events.
import { randomUUID } from 'node:crypto';
import { RULES } from '../config.js';
import { nowIso, tx } from '../db.js';
import { classifySize, conveyorFor, nextDeparture, parseTs, promisedDispatch, shiftDateOf, shiftOf } from './rules.js';

// Erro de regra de negócio (pacote no estado errado, dado inválido...). O servidor responde 400 com a mensagem, não 500.
export class DomainError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
  }
}

const BACK_TO_FLOW = new Set(['REEMBALAR_E_SEGUIR', 'REETIQUETAR', 'RETRIAR']);

function event(db, packageId, type, station, { conveyorId = null, operatorId = null, notes = null, at = new Date() } = {}) {
  db.prepare(
    `INSERT INTO package_events (package_id, event_type, station, conveyor_id, operator_id, shift, event_at, notes)
     VALUES (?,?,?,?,?,?,?,?)`,
  ).run(packageId, type, station, conveyorId, operatorId, shiftOf(at), nowIso(at), notes);
}

function setStatus(db, packageId, status, station, at = new Date()) {
  db.prepare('UPDATE packages SET status = ?, current_station = ?, updated_at = ? WHERE package_id = ?')
    .run(status, station, nowIso(at), packageId);
}

// Pacote por id ou código de rastreio.
export function getPackage(db, idOrTracking) {
  const pkg = db.prepare('SELECT * FROM packages WHERE package_id = ? OR tracking_code = ?').get(idOrTracking, idOrTracking);
  if (!pkg) throw new DomainError(`pacote não encontrado: ${idOrTracking}`, 404);
  return pkg;
}

// Eventos do pacote em ordem, para a tela de rastreio e para o agente explicar o que aconteceu.
export function packageTimeline(db, packageId) {
  return db.prepare('SELECT event_type, station, conveyor_id, operator_id, shift, event_at, notes FROM package_events WHERE package_id = ? ORDER BY event_at, event_id').all(packageId);
}

// ---------------------------------------------------------------- INBOUND
export function receivePackage(db, input) {
  const route = db.prepare('SELECT * FROM routes WHERE route_id = ?').get(input.routeId);
  if (!route) throw new DomainError(`rota inexistente: ${input.routeId}`);
  const seller = db.prepare('SELECT seller_id FROM sellers WHERE seller_id = ?').get(input.sellerId);
  if (!seller) throw new DomainError(`seller inexistente: ${input.sellerId}`);

  const sizeClass = classifySize(input);
  const at = new Date();
  const seq = db.prepare("SELECT COUNT(*) AS n FROM packages WHERE package_id LIKE 'PKG-%'").get().n + 1;
  const packageId = `PKG-${String(seq).padStart(7, '0')}`;
  const tracking = input.trackingCode || `BR${nowIso(at).slice(2, 10).replaceAll('-', '')}${randomUUID().slice(0, 8).toUpperCase()}`;
  if (db.prepare('SELECT 1 FROM packages WHERE tracking_code = ?').get(tracking)) {
    throw new DomainError(`código de rastreio já recebido: ${tracking}`, 409);
  }
  const promised = promisedDispatch(at, route.cutoff_time);

  tx(db, () => {
    db.prepare(
      `INSERT INTO packages (package_id, tracking_code, seller_id, route_id, size_class, weight_kg, length_cm, width_cm,
        height_cm, declared_value, category, product_name, seller_declared_size, inbound_truck_id, arrived_at, is_fragile,
        received_at, promised_dispatch_at, status, current_station, updated_at)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
    ).run(
      packageId, tracking, input.sellerId, input.routeId, sizeClass, input.weightKg, input.lengthCm, input.widthCm,
      input.heightCm, input.declaredValue ?? 0, input.category || 'Não informado', input.productName || 'Não informado',
      input.sellerDeclaredSize || sizeClass, input.truckId || null, nowIso(at), input.isFragile ? 1 : 0,
      nowIso(at), nowIso(promised), 'RECEBIDO', 'DOCA_INBOUND', nowIso(at),
    );
    event(db, packageId, 'INBOUND_RECEBIDO', 'DOCA_INBOUND', { operatorId: input.operatorId, notes: input.truckId, at });
  });

  const divergent = input.sellerDeclaredSize && input.sellerDeclaredSize !== sizeClass;
  return {
    packageId, trackingCode: tracking, sizeClass, conveyor: conveyorFor(sizeClass),
    promisedDispatchAt: nowIso(promised),
    warnings: divergent ? [`Seller declarou ${input.sellerDeclaredSize}, cubagem mediu ${sizeClass}`] : [],
  };
}

// ---------------------------------------------------------- ESTEIRAS
export function inductPackage(db, idOrTracking, operatorId) {
  const pkg = getPackage(db, idOrTracking);
  if (pkg.status !== 'RECEBIDO') throw new DomainError(`pacote em ${pkg.status}; só RECEBIDO pode ser induzido`);
  const conv = conveyorFor(pkg.size_class);
  tx(db, () => {
    event(db, pkg.package_id, 'INDUZIDO_ESTEIRA', `INDUCAO_${conv}`, { conveyorId: conv, operatorId });
    setStatus(db, pkg.package_id, 'INDUZIDO', `INDUCAO_${conv}`);
  });
  return { packageId: pkg.package_id, conveyor: conv };
}

// Triagem na esteira. Se a gaiola escolhida é de outra rota, grava MISSORT_DETECTADO junto do TRIADO
// (o pacote segue triado; o erro aparece no KPI de missort e, se escapar, no mis-routing do LMH).
export function sortPackage(db, idOrTracking, { chuteRouteId, operatorId } = {}) {
  const pkg = getPackage(db, idOrTracking);
  if (pkg.status !== 'INDUZIDO') throw new DomainError(`pacote em ${pkg.status}; só INDUZIDO pode ser triado`);
  const conv = conveyorFor(pkg.size_class);
  const target = chuteRouteId || pkg.route_id;
  return tx(db, () => {
    event(db, pkg.package_id, 'TRIADO', conv, { conveyorId: conv, operatorId, notes: 'packed' });
    if (target !== pkg.route_id) {
      event(db, pkg.package_id, 'MISSORT_DETECTADO', `GAIOLA_${target}`, { conveyorId: conv, operatorId, notes: `rota errada ${target}` });
    }
    setStatus(db, pkg.package_id, 'TRIADO', conv);
    return { packageId: pkg.package_id, missort: target !== pkg.route_id, routeId: pkg.route_id };
  });
}

// ---------------------------------------------------------- OUTBOUND
export function loadPackage(db, idOrTracking, operatorId) {
  const pkg = getPackage(db, idOrTracking);
  if (pkg.status !== 'TRIADO') throw new DomainError(`pacote em ${pkg.status}; só TRIADO pode ser carregado`);
  const route = db.prepare('SELECT * FROM routes WHERE route_id = ?').get(pkg.route_id);
  const departure = nextDeparture(new Date(), route.cutoff_time);
  const tripId = `TRP-${route.route_id}-${nowIso(departure).slice(2, 16).replace(/[- :]/g, '')}`;
  const vc = RULES.vehicles[route.vehicle_type];
  const m3 = (pkg.length_cm * pkg.width_cm * pkg.height_cm) / 1e6;
  return tx(db, () => {
    const trip = db.prepare('SELECT * FROM dock_trips WHERE trip_id = ?').get(tripId);
    if (!trip) {
      db.prepare(`INSERT INTO dock_trips (trip_id, route_id, dock, scheduled_departure, actual_departure, packages_loaded, status,
                  vehicle_type, vehicles, capacity_m3, loaded_m3, loaded_kg) VALUES (?,?,?,?,NULL,0,'CARREGANDO',?,1,?,0,0)`)
        .run(tripId, route.route_id, route.dock, nowIso(departure), route.vehicle_type, vc.capacity_m3);
    } else if (trip.status === 'EXPEDIDA') {
      throw new DomainError(`viagem ${tripId} já expedida`);
    }
    const t = db.prepare('SELECT * FROM dock_trips WHERE trip_id = ?').get(tripId);
    // se estoura a cubagem ou o peso, aloca mais um veículo (OPR cai, mas não se carrega acima do limite)
    let vehicles = t.vehicles;
    while (t.loaded_m3 + m3 > vehicles * vc.capacity_m3 || t.loaded_kg + pkg.weight_kg > vehicles * vc.max_kg) vehicles += 1;
    db.prepare(`UPDATE dock_trips SET packages_loaded = packages_loaded + 1, loaded_m3 = loaded_m3 + ?, loaded_kg = loaded_kg + ?,
                vehicles = ?, capacity_m3 = ? WHERE trip_id = ?`).run(m3, pkg.weight_kg, vehicles, vehicles * vc.capacity_m3, tripId);
    db.prepare('INSERT OR REPLACE INTO trip_packages (trip_id, package_id, loaded_at) VALUES (?,?,?)').run(tripId, pkg.package_id, nowIso());
    event(db, pkg.package_id, 'OUTBOUND_CARREGADO', route.dock, { operatorId });
    setStatus(db, pkg.package_id, 'TRIADO', route.dock);
    return { packageId: pkg.package_id, tripId, scheduledDeparture: nowIso(departure), cptOnTime: departure <= parseTs(pkg.promised_dispatch_at) };
  });
}

// Fecha a viagem e expede todos os pacotes carregados nela.
export function dispatchTrip(db, tripId, operatorId) {
  const trip = db.prepare('SELECT * FROM dock_trips WHERE trip_id = ?').get(tripId);
  if (!trip) throw new DomainError(`viagem não encontrada: ${tripId}`, 404);
  if (trip.status === 'EXPEDIDA') throw new DomainError('viagem já expedida');
  const pkgs = db.prepare('SELECT package_id FROM trip_packages WHERE trip_id = ?').all(tripId);
  const at = new Date();
  tx(db, () => {
    for (const { package_id: pid } of pkgs) {
      event(db, pid, 'EXPEDIDO', trip.dock, { operatorId, notes: 'lh_transporting', at });
      setStatus(db, pid, 'EXPEDIDO', trip.dock, at);
    }
    db.prepare("UPDATE dock_trips SET status = 'EXPEDIDA', actual_departure = ? WHERE trip_id = ?").run(nowIso(at), tripId);
  });
  const delayMin = Math.round((at - parseTs(trip.scheduled_departure)) / 60000);
  return { tripId, packages: pkgs.length, delayMin };
}

// ---------------------------------------------------------------- EHA
export function openEhaCase(db, { packageId, reason, description, photoPath = null, openedBy }) {
  const pkg = getPackage(db, packageId);
  if (['EXPEDIDO', 'DEVOLVIDO', 'DESCARTADO'].includes(pkg.status)) {
    throw new DomainError(`pacote já finalizado (${pkg.status}); não pode abrir EHA`);
  }
  const existing = db.prepare("SELECT case_id FROM eha_cases WHERE package_id = ? AND status <> 'RESOLVIDO'").get(pkg.package_id);
  if (existing) throw new DomainError(`pacote já tem caso aberto: ${existing.case_id}`, 409);
  const at = new Date();
  const caseId = `EHA-${nowIso(at).slice(2, 10).replaceAll('-', '')}-A${randomUUID().slice(0, 6).toUpperCase()}`;
  tx(db, () => {
    db.prepare(`INSERT INTO eha_cases (case_id, package_id, opened_at, opened_by, reason, description, photo_path, status, updated_at)
                VALUES (?,?,?,?,?,?,?,'ABERTO',?)`).run(caseId, pkg.package_id, nowIso(at), openedBy, reason, description, photoPath, nowIso(at));
    if (reason === 'AVARIA') event(db, pkg.package_id, 'AVARIA_REPORTADA', 'EHA', { operatorId: openedBy?.startsWith('OP-') ? openedBy : null, notes: reason });
    event(db, pkg.package_id, 'EHA_ENTRADA', 'EHA', { operatorId: openedBy?.startsWith('OP-') ? openedBy : null, notes: reason });
    setStatus(db, pkg.package_id, 'EM_EHA', 'EHA');
  });
  return { caseId, packageId: pkg.package_id };
}

// Caso de EHA com o pacote e o histórico de classificação.
export function getEhaCase(db, caseId) {
  const c = db.prepare(`SELECT e.*, p.size_class, p.category, p.product_name, p.is_fragile, p.declared_value, p.seller_id,
                        s.seller_name, s.packaging_score, p.route_id, p.status AS package_status
                        FROM eha_cases e JOIN packages p USING (package_id) LEFT JOIN sellers s USING (seller_id)
                        WHERE e.case_id = ?`).get(caseId);
  if (!c) throw new DomainError(`caso não encontrado: ${caseId}`, 404);
  return c;
}

/**
 * Grava a classificação. Se `close` = true, executa a tratativa: volta ao fluxo, devolve ao seller ou baixa (damaged/loss).
 */
export function applyEhaDecision(db, caseId, decision, { by, confidence = null, payload = null, close = false }) {
  const c = getEhaCase(db, caseId);
  if (c.status === 'RESOLVIDO') throw new DomainError('caso já resolvido');
  const at = new Date();
  const resolution = decision.resolution;
  const costTable = RULES.eha.cost_per_resolution;
  const cost = resolution === 'INDENIZAR' ? c.declared_value : (costTable[resolution] ?? 0);
  const status = close ? 'RESOLVIDO' : (decision.needsHuman ? 'AGUARDANDO_HUMANO' : 'EM_ANALISE');

  tx(db, () => {
    db.prepare(`UPDATE eha_cases SET process_stage=?, damage_type=?, responsibility=?, resolution=?, severity=?, status=?,
                classified_by=?, ai_confidence=?, ai_payload=?, cost_estimate=?, closed_at=?, updated_at=? WHERE case_id=?`)
      .run(decision.process_stage, decision.damage_type, decision.responsibility, resolution, decision.severity, status,
        by, confidence, payload ? JSON.stringify(payload) : null, cost, close ? nowIso(at) : null, nowIso(at), caseId);
    if (close) {
      event(db, c.package_id, 'EHA_SAIDA', 'EHA', { notes: resolution, at });
      if (BACK_TO_FLOW.has(resolution)) setStatus(db, c.package_id, 'RECEBIDO', 'EHA', at);
      else if (resolution === 'DEVOLVER_SELLER') {
        event(db, c.package_id, 'DEVOLVIDO_SELLER', 'EHA', { at });
        setStatus(db, c.package_id, 'DEVOLVIDO', 'EHA', at);
      } else if (resolution !== 'AGUARDANDO_ANALISE') {
        event(db, c.package_id, 'DESCARTADO', 'EHA', { notes: c.reason === 'EXTRAVIO' ? 'LOSS' : 'DAMAGED', at });
        setStatus(db, c.package_id, 'DESCARTADO', 'EHA', at);
      }
    }
  });
  return { caseId, status, resolution, cost };
}

// ------------------------------------------------------------ SEGURANÇA
export function recordSafetyRitual(db, { shiftDate, shift, ritual, done, participants, recordedBy, notes }) {
  if (!RULES.shifts.some((s) => s.code === shift)) throw new DomainError('turno inválido');
  db.prepare(`INSERT INTO safety_rituals (shift_date, shift, ritual, planned, done, participants, recorded_by, notes, source)
              VALUES (?,?,?,1,?,?,?,?,'APP') ON CONFLICT(shift_date, shift, ritual) DO UPDATE SET
              done=excluded.done, participants=excluded.participants, recorded_by=excluded.recorded_by, notes=excluded.notes,
              source='APP'`)
    .run(shiftDate, shift, ritual, done ? 1 : 0, participants ?? null, recordedBy, notes ?? null);
  return { ok: true };
}

// Registra uma ocorrência de segurança (entra no LTIR se tiver dias perdidos).
export function recordIncident(db, { incidentType, area, description, daysLost = 0 }) {
  const at = new Date();
  const id = `APP-INC-${randomUUID().slice(0, 8).toUpperCase()}`;
  db.prepare('INSERT INTO safety_incidents VALUES (?,?,?,?,?,?,?)').run(id, nowIso(at), shiftOf(at), area, incidentType, daysLost, description);
  return { incidentId: id };
}

// --------------------------------------------------------------- ALERTAS
export function createAlert(db, { source, alertType, severity, title, body, payload, dedupKey }) {
  const dedupMin = RULES.alerts.dedup_minutes;
  if (dedupKey) {
    const recent = db.prepare(`SELECT alert_id FROM alerts WHERE dedup_key = ? AND created_at >= ?`)
      .get(dedupKey, nowIso(new Date(Date.now() - dedupMin * 60000)));
    if (recent) return { alertId: recent.alert_id, deduplicated: true };
  }
  const r = db.prepare(`INSERT INTO alerts (created_at, source, alert_type, severity, title, body, payload, delivered, dedup_key)
                        VALUES (?,?,?,?,?,?,?,0,?)`)
    .run(nowIso(), source, alertType, severity, title, body, payload ? JSON.stringify(payload) : null, dedupKey ?? null);
  return { alertId: Number(r.lastInsertRowid), deduplicated: false };
}

export { shiftDateOf };
