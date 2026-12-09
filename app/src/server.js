// Servidor do app operacional (substitui o AppSheet): API REST + front-end estático.
import express from 'express';
import { mkdirSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { z } from 'zod';
import { config, RULES } from './config.js';
import { getDb, nowIso } from './db.js';
import * as M from './domain/metrics.js';
import * as O from './domain/operations.js';
import { classifySize, conveyorFor, shiftDateOf, shiftOf } from './domain/rules.js';
import { runAutopilot } from './agent/autopilot.js';
import { classifyCase } from './agent/eha_classifier.js';
import { AgentHarness } from './agent/harness.js';
import { buildTools } from './agent/tools.js';
import { GeminiClient } from './llm/gemini.js';

const db = getDb();
const llm = new GeminiClient();
const app = express();
app.use(express.json({ limit: '8mb' }));
app.use(express.static(path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'public')));

const wrap = (fn) => (req, res, next) => Promise.resolve(fn(req, res, next)).catch(next);
const parse = (schema, data) => {
  const r = schema.safeParse(data);
  if (!r.success) throw new O.DomainError(r.error.issues.map((i) => `${i.path.join('.') || 'body'}: ${i.message}`).join('; '));
  return r.data;
};
const SIZE = z.enum(['PP', 'P', 'M', 'G', 'BULK']);

// ------------------------------------------------------------------ geral
app.get('/api/health', (req, res) => res.json({
  ok: true, at: nowIso(), shift: shiftOf(new Date()), llm: llm.available ? config.gemini.model : 'desligado (sem GEMINI_API_KEY)',
  autonomy: config.agent.autonomy, martsPublishedAt: M.lastPublish(db),
}));

app.get('/api/reference', (req, res) => res.json({
  routes: db.prepare('SELECT route_id, route_name, destination_hub, dock, cutoff_time, vehicle_type FROM routes ORDER BY route_id').all(),
  sellers: db.prepare('SELECT seller_id, seller_name, tier FROM sellers ORDER BY seller_name').all(),
  operators: db.prepare('SELECT operator_id, operator_name, shift, role FROM operators ORDER BY shift, role, operator_name').all(),
  conveyors: RULES.conveyors,
  sizeClasses: RULES.size_classes,
  categories: db.prepare('SELECT DISTINCT category FROM packages ORDER BY 1').all().map((r) => r.category),
  shift: shiftOf(new Date()), shiftDate: shiftDateOf(new Date()),
}));

app.get('/api/live', (req, res) => res.json(M.liveSnapshot(db)));

// ------------------------------------------------------------------- KPIs
app.get('/api/kpis/scorecard', (req, res) => res.json(M.kpiScorecard(db, req.query.date)));
app.get('/api/kpis/series/:id', (req, res) => res.json(M.kpiSeries(db, req.params.id, Number(req.query.days || 14))));
app.get('/api/kpis/shifts', (req, res) => res.json(M.shiftComparison(db, Number(req.query.days || 7))));
app.get('/api/kpis/routes', (req, res) => res.json(M.routePerformance(db, Number(req.query.days || 7))));
app.get('/api/kpis/sellers', (req, res) => res.json(M.sellerOffenders(db, Number(req.query.limit || 10))));
app.get('/api/kpis/backlog', (req, res) => res.json(M.backlogHourly(db, Number(req.query.hours || 48))));
app.get('/api/kpis/eha', (req, res) => res.json(M.ehaBreakdown(db, Number(req.query.days || 7))));
app.get('/api/ai/accuracy', (req, res) => res.json(M.aiAccuracy(db)));

// ---------------------------------------------------------------- INBOUND
const receiveSchema = z.object({
  sellerId: z.string(), routeId: z.string(), operatorId: z.string().optional(),
  weightKg: z.coerce.number().positive().max(500), lengthCm: z.coerce.number().positive().max(400),
  widthCm: z.coerce.number().positive().max(400), heightCm: z.coerce.number().positive().max(400),
  declaredValue: z.coerce.number().min(0).max(100000).optional(), category: z.string().max(80).optional(),
  productName: z.string().max(120).optional(), sellerDeclaredSize: SIZE.optional(), isFragile: z.boolean().optional(),
  trackingCode: z.string().max(40).optional(), truckId: z.string().max(40).optional(),
});
app.post('/api/inbound/preview', (req, res) => {
  const b = parse(receiveSchema.pick({ weightKg: true, lengthCm: true, widthCm: true, heightCm: true }), req.body);
  const sizeClass = classifySize(b);
  res.json({ sizeClass, conveyor: conveyorFor(sizeClass) });
});
app.post('/api/inbound/receive', (req, res) => res.status(201).json(O.receivePackage(db, parse(receiveSchema, req.body))));
app.get('/api/inbound/recent', (req, res) => res.json(db.prepare(`SELECT package_id, tracking_code, size_class, seller_declared_size,
  route_id, product_name, received_at, status FROM packages ORDER BY received_at DESC LIMIT 25`).all()));

// --------------------------------------------------------------- ESTEIRAS
app.get('/api/conveyors/queue', (req, res) => {
  const conv = RULES.conveyors.find((c) => c.conveyor_id === req.query.conveyor) || RULES.conveyors[0];
  const sizes = conv.size_classes.split(',');
  const rows = db.prepare(`SELECT package_id, tracking_code, size_class, route_id, status, received_at, promised_dispatch_at, product_name
    FROM packages WHERE status IN ('RECEBIDO','INDUZIDO') AND size_class IN (${sizes.map(() => '?').join(',')})
    ORDER BY received_at LIMIT 60`).all(...sizes);
  res.json({ conveyor: conv, packages: rows });
});
app.post('/api/conveyors/induct', (req, res) => {
  const b = parse(z.object({ id: z.string(), operatorId: z.string().optional() }), req.body);
  res.json(O.inductPackage(db, b.id, b.operatorId));
});
app.post('/api/conveyors/sort', (req, res) => {
  const b = parse(z.object({ id: z.string(), chuteRouteId: z.string().optional(), operatorId: z.string().optional() }), req.body);
  res.json(O.sortPackage(db, b.id, b));
});

// --------------------------------------------------------------- OUTBOUND
app.get('/api/outbound/trips', (req, res) => res.json(M.liveSnapshot(db).trips));
app.get('/api/outbound/ready', (req, res) => res.json(db.prepare(`SELECT p.package_id, p.tracking_code, p.size_class, p.route_id,
  p.promised_dispatch_at, p.product_name FROM packages p WHERE p.status = 'TRIADO'
  AND NOT EXISTS (SELECT 1 FROM trip_packages tp JOIN dock_trips t USING (trip_id) WHERE tp.package_id = p.package_id AND t.status <> 'EXPEDIDA')
  AND (? IS NULL OR p.route_id = ?) ORDER BY p.promised_dispatch_at LIMIT 60`).all(req.query.routeId ?? null, req.query.routeId ?? null)));
app.post('/api/outbound/load', (req, res) => {
  const b = parse(z.object({ id: z.string(), operatorId: z.string().optional() }), req.body);
  res.json(O.loadPackage(db, b.id, b.operatorId));
});
app.post('/api/outbound/dispatch', (req, res) => {
  const b = parse(z.object({ tripId: z.string(), operatorId: z.string().optional() }), req.body);
  res.json(O.dispatchTrip(db, b.tripId, b.operatorId));
});

app.get('/api/packages/:id', (req, res) => {
  const pkg = O.getPackage(db, req.params.id);
  res.json({ package: pkg, timeline: O.packageTimeline(db, pkg.package_id),
    eha: db.prepare('SELECT * FROM eha_cases WHERE package_id = ?').all(pkg.package_id) });
});

// -------------------------------------------------------------------- EHA
app.get('/api/eha/cases', (req, res) => {
  const status = req.query.status || 'ABERTOS';
  const where = status === 'ABERTOS' ? "status <> 'RESOLVIDO'" : 'status = ?';
  const args = status === 'ABERTOS' ? [] : [status];
  res.json(db.prepare(`SELECT case_id, package_id, opened_at, reason, status, classified_by, process_stage, damage_type,
    responsibility, resolution, severity, ai_confidence, description, photo_path FROM eha_cases WHERE ${where}
    ORDER BY opened_at DESC LIMIT 100`).all(...args));
});
app.get('/api/eha/cases/:id', (req, res) => {
  const c = O.getEhaCase(db, req.params.id);
  res.json({ ...c, ai_payload: c.ai_payload ? JSON.parse(c.ai_payload) : null });
});
app.post('/api/eha/cases', (req, res) => {
  const b = parse(z.object({
    packageId: z.string(), description: z.string().min(15).max(2000), openedBy: z.string().default('APP'),
    reason: z.enum(['AVARIA', 'ETIQUETA_ILEGIVEL', 'MISSORT', 'DIVERGENCIA_PESO', 'EMBALAGEM_INADEQUADA', 'EXTRAVIO', 'SEM_ROTA']),
    photo: z.object({ mimeType: z.enum(['image/jpeg', 'image/png', 'image/webp']), base64: z.string().max(7_000_000) }).optional(),
  }), req.body);
  let photoPath = null;
  if (b.photo) {
    mkdirSync(config.uploadsDir, { recursive: true });
    photoPath = path.join(config.uploadsDir, `${b.packageId}-${Date.now()}.${b.photo.mimeType.split('/')[1]}`);
    writeFileSync(photoPath, Buffer.from(b.photo.base64, 'base64'));
  }
  res.status(201).json(O.openEhaCase(db, { packageId: b.packageId, reason: b.reason, description: b.description, photoPath, openedBy: b.openedBy }));
});
app.post('/api/eha/cases/:id/classify', wrap(async (req, res) => {
  const { apply } = parse(z.object({ apply: z.boolean().default(false) }), req.body || {});
  const c = O.getEhaCase(db, req.params.id);
  let image;
  if (c.photo_path && existsSync(c.photo_path)) {
    const ext = path.extname(c.photo_path).slice(1).replace('jpg', 'jpeg');
    image = { mimeType: `image/${ext}`, base64: readFileSync(c.photo_path).toString('base64') };
  }
  const out = await classifyCase(c, { llm, image });
  let applied = null;
  if (apply) {
    applied = O.applyEhaDecision(db, c.case_id, { ...out.final, needsHuman: out.needsHuman }, {
      by: out.method === 'IA' ? 'IA' : 'REGRAS', confidence: out.confidence,
      payload: { blockers: out.blockers, justification: out.justification, evidences: out.evidences, trace: out.trace },
      close: out.autoClose,
    });
  }
  res.json({ ...out, applied });
}));
app.post('/api/eha/cases/:id/decide', (req, res) => {
  const b = parse(z.object({
    process_stage: z.string(), damage_type: z.string(), responsibility: z.string(), resolution: z.string(), severity: z.string(),
    close: z.boolean().default(true), reviewedAi: z.boolean().default(false),
  }), req.body);
  res.json(O.applyEhaDecision(db, req.params.id, b, { by: b.reviewedAi ? 'IA_REVISADO' : 'HUMANO', close: b.close }));
});

// -------------------------------------------------------------- SEGURANÇA
app.get('/api/safety/today', (req, res) => {
  const shiftDate = req.query.shiftDate || shiftDateOf(new Date());
  res.json({
    shiftDate, shift: shiftOf(new Date()),
    rituals: db.prepare('SELECT * FROM safety_rituals WHERE shift_date = ? ORDER BY shift, ritual').all(shiftDate),
    incidents: db.prepare('SELECT * FROM safety_incidents ORDER BY occurred_at DESC LIMIT 15').all(),
  });
});
app.post('/api/safety/ritual', (req, res) => {
  const b = parse(z.object({
    shiftDate: z.string().regex(/^\d{4}-\d{2}-\d{2}$/), shift: z.enum(['T1', 'T2', 'T3']),
    ritual: z.enum(['DSSMA', 'GINASTICA_LABORAL', 'OPA', 'SAFETY_WALK']), done: z.boolean(),
    participants: z.coerce.number().int().min(0).max(500).optional(), recordedBy: z.string().default('APP'), notes: z.string().max(500).optional(),
  }), req.body);
  res.json(O.recordSafetyRitual(db, b));
});
app.post('/api/safety/incident', (req, res) => {
  const b = parse(z.object({
    incidentType: z.enum(['QUASE_ACIDENTE', 'SEM_AFASTAMENTO', 'COM_AFASTAMENTO']), area: z.string().min(2).max(60),
    description: z.string().min(10).max(1000), daysLost: z.coerce.number().int().min(0).max(365).default(0),
  }), req.body);
  res.status(201).json(O.recordIncident(db, b));
});

// ------------------------------------------------------------------ AGENTE
app.post('/api/agent/chat', wrap(async (req, res) => {
  const b = parse(z.object({ message: z.string().min(2).max(4000), history: z.array(z.object({ role: z.string(), text: z.string() })).default([]) }), req.body);
  if (!llm.available) return res.status(503).json({ error: 'Agente desligado: configure GEMINI_API_KEY no .env' });
  const harness = new AgentHarness({ db, llm, registry: buildTools({ db, llm, autonomy: config.agent.autonomy }) });
  res.json(await harness.run({ goal: b.message, history: b.history }));
}));
app.post('/api/agent/autopilot', wrap(async (req, res) => res.json(await runAutopilot(db, llm, { maxCases: Number(req.body?.maxCases || 15) }))));
app.get('/api/agent/runs', (req, res) => res.json(db.prepare(`SELECT run_id, started_at, finished_at, trigger, substr(goal,1,160) AS goal,
  status, steps, tokens_in, tokens_out FROM agent_runs ORDER BY started_at DESC LIMIT 50`).all()));
app.get('/api/agent/runs/:id', (req, res) => res.json({
  run: db.prepare('SELECT * FROM agent_runs WHERE run_id = ?').get(req.params.id),
  steps: db.prepare('SELECT * FROM agent_steps WHERE run_id = ? ORDER BY step_id').all(req.params.id),
}));
app.get('/api/alerts', (req, res) => res.json(db.prepare('SELECT * FROM alerts ORDER BY created_at DESC LIMIT 50').all()));

// --------------------------------------------------------------- erros
app.use((err, req, res, next) => { // eslint-disable-line no-unused-vars
  const status = err.status || (err instanceof O.DomainError ? 400 : 500);
  if (status >= 500) console.error(err);
  res.status(status).json({ error: err.message });
});

// autopiloto periódico
if (config.agent.autopilotMinutes > 0 && process.env.NODE_ENV !== 'test') {
  setInterval(() => {
    runAutopilot(db, llm, { log: (m) => console.log(`[autopilot] ${m}`) })
      .then((r) => console.log(`[autopilot] ${JSON.stringify({ eha: r.eha, alerts: r.alerts })}`))
      .catch((e) => console.error('[autopilot] falhou:', e.message));
  }, config.agent.autopilotMinutes * 60 * 1000).unref();
}

app.listen(config.port, () => {
  console.log(`SOC Flow rodando em http://localhost:${config.port}  | LLM: ${llm.available ? config.gemini.model : 'desligado'} | autonomia: ${config.agent.autonomy}`);
});
