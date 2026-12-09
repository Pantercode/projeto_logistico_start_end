// Regras operacionais do app: recebimento classifica o tamanho, indução respeita a esteira certa,
// carregamento abre veículo extra quando estoura a cubagem, EHA fecha o ciclo do pacote.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as O from '../src/domain/operations.js';
import { liveSnapshot } from '../src/domain/metrics.js';
import { tempDb } from './helpers.js';

const fridge = { sellerId: 'SL-0001', routeId: 'RT-02', weightKg: 72, lengthCm: 180, widthCm: 70, heightCm: 70, productName: 'Geladeira duplex 300 L', sellerDeclaredSize: 'G' };
const pouch = { sellerId: 'SL-0001', routeId: 'RT-01', weightKg: 0.2, lengthCm: 18, widthCm: 12, heightCm: 3 };

test('fluxo completo: inbound -> indução -> packed -> handover -> expedição', () => {
  const db = tempDb();
  const r = O.receivePackage(db, fridge);
  assert.equal(r.sizeClass, 'BULK');
  assert.equal(r.conveyor, 'LINHA_BULK');
  assert.match(r.warnings[0], /declarou G/);

  assert.throws(() => O.sortPackage(db, r.packageId), /só INDUZIDO/);
  O.inductPackage(db, r.packageId, 'OP-0001');
  const s = O.sortPackage(db, r.packageId);
  assert.equal(s.missort, false);
  const l = O.loadPackage(db, r.packageId);
  assert.match(l.tripId, /^TRP-RT-02-/);
  const d = O.dispatchTrip(db, l.tripId);
  assert.equal(d.packages, 1);
  assert.equal(O.getPackage(db, r.packageId).status, 'EXPEDIDO');
  const types = O.packageTimeline(db, r.packageId).map((e) => e.event_type);
  assert.deepEqual(types, ['INBOUND_RECEBIDO', 'INDUZIDO_ESTEIRA', 'TRIADO', 'OUTBOUND_CARREGADO', 'EXPEDIDO']);
});

test('carregamento aloca veículo extra em vez de estourar a cubagem', () => {
  const db = tempDb();
  const ids = [];
  for (let i = 0; i < 3; i++) {
    const r = O.receivePackage(db, { ...fridge, routeId: 'RT-01' }); // VAN = 10 m3; geladeira ~0,88 m3
    O.inductPackage(db, r.packageId);
    O.sortPackage(db, r.packageId);
    ids.push(O.loadPackage(db, r.packageId).tripId);
  }
  const trip = db.prepare('SELECT * FROM dock_trips WHERE trip_id = ?').get(ids[0]);
  assert.ok(trip.loaded_m3 <= trip.capacity_m3);
  assert.ok(trip.loaded_kg <= trip.vehicles * 1500);
});

test('missort na triagem gera bipe de missort', () => {
  const db = tempDb();
  const r = O.receivePackage(db, pouch);
  O.inductPackage(db, r.packageId);
  const s = O.sortPackage(db, r.packageId, { chuteRouteId: 'RT-02' });
  assert.equal(s.missort, true);
});

test('EHA: abrir, impedir duplicidade, fechar com devolução ao seller', () => {
  const db = tempDb();
  const r = O.receivePackage(db, pouch);
  const c = O.openEhaCase(db, { packageId: r.packageId, reason: 'AVARIA', description: 'Frasco chegou vazando no recebimento inbound', openedBy: 'OP-0001' });
  assert.equal(O.getPackage(db, r.packageId).status, 'EM_EHA');
  assert.throws(() => O.openEhaCase(db, { packageId: r.packageId, reason: 'AVARIA', description: 'duplicado duplicado', openedBy: 'X' }), /já tem caso aberto/);
  const out = O.applyEhaDecision(db, c.caseId, { process_stage: 'INBOUND', damage_type: 'VAZAMENTO', responsibility: 'SELLER', resolution: 'DEVOLVER_SELLER', severity: 'ALTA' }, { by: 'HUMANO', close: true });
  assert.equal(out.status, 'RESOLVIDO');
  assert.equal(O.getPackage(db, r.packageId).status, 'DEVOLVIDO');
});

test('EHA: reembalar devolve o pacote ao fluxo', () => {
  const db = tempDb();
  const r = O.receivePackage(db, pouch);
  const c = O.openEhaCase(db, { packageId: r.packageId, reason: 'AVARIA', description: 'Caixa rasgada pelo rolete da esteira', openedBy: 'OP-0001' });
  O.applyEhaDecision(db, c.caseId, { process_stage: 'ESTEIRA', damage_type: 'RASGADO', responsibility: 'OPERACAO', resolution: 'REEMBALAR_E_SEGUIR', severity: 'MEDIA' }, { by: 'IA', close: true });
  assert.equal(O.getPackage(db, r.packageId).status, 'RECEBIDO');
});

test('alertas são deduplicados', () => {
  const db = tempDb();
  const a = O.createAlert(db, { source: 'APP', alertType: 'BACKLOG_ALTO', severity: 'CRITICO', title: 'x', body: 'y', dedupKey: 'K' });
  const b = O.createAlert(db, { source: 'APP', alertType: 'BACKLOG_ALTO', severity: 'CRITICO', title: 'x', body: 'y', dedupKey: 'K' });
  assert.equal(b.deduplicated, true);
  assert.equal(a.alertId, b.alertId);
});

test('snapshot ao vivo conta backlog e fila por esteira', () => {
  const db = tempDb();
  O.receivePackage(db, pouch);
  O.receivePackage(db, fridge);
  const s = liveSnapshot(db);
  assert.equal(s.backlog.total, 2);
  assert.equal(s.queues.ESTEIRA_SORTER.waiting, 1);
  assert.equal(s.queues.LINHA_BULK.waiting, 1);
});
