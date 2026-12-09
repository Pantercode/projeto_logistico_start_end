// Registro de ferramentas do agente. Cada ferramenta tem:
//   - declaração para o Gemini (function calling)
//   - schema zod que VALIDA os argumentos antes de executar (o LLM pode errar tipos/valores)
//   - nível de permissão: READ (sempre liberada) ou WRITE (sujeita ao modo de autonomia e ao orçamento de escrita)
import { z } from 'zod';
import * as M from '../domain/metrics.js';
import * as O from '../domain/operations.js';
import { classifyCase } from './eha_classifier.js';

const KPI_IDS = ['fixed_hc', 'daily_workers_pct', 'absenteeism_pct', 'turnover_pct', 'processed_ado', 'packed_productivity',
  'avg_waiting_time_min', 'lt_received_to_packed_h', 'lt_arrived_to_packed_lh_h', 'lt_arrived_to_packed_fm_h',
  'lt_received_to_handover_h', 'packed_on_time_pct', 'cpt_on_time_pct', 'fifo_broken_pct', 'backlog_inbounded_pct',
  'backlog_outbounded_pct', 'spr', 'opr_pct', 'lmh_cap_fulfillment_pct', 'share_bulky_pct', 'loss_rate_pct',
  'damaged_rate_pct', 'misrouting_pct', 'misscanning_pct', 'ltir', 'spi_pct'];

const days = z.number().int().min(1).max(60).default(7);

// Ferramentas que o agente pode chamar. As de leitura usam só métricas; as de escrita passam pelas
// mesmas regras de domínio do app (nada de SQL direto).
export function buildTools({ db, llm, autonomy }) {
  const tools = [
    {
      name: 'get_live_snapshot',
      level: 'READ',
      description: 'Estado AO VIVO do CD agora: backlog (recebido sem packed) por tamanho, fila por esteira, pacotes com SLA/CPT em risco, casos EHA abertos, produção da última hora e viagens carregando.',
      parameters: { type: 'OBJECT', properties: {} },
      schema: z.object({}).passthrough(),
      run: () => M.liveSnapshot(db),
    },
    {
      name: 'get_kpi_scorecard',
      level: 'READ',
      description: 'Os 26 KPIs oficiais do SOC (validados pelo dbt) em um dia, com meta, farol (OK/ATENCAO/CRITICO), média 7 dias e valor da semana anterior (W-1). Sem data = último dia fechado.',
      parameters: { type: 'OBJECT', properties: { date: { type: 'STRING', description: 'YYYY-MM-DD (opcional)' } } },
      schema: z.object({ date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).optional() }),
      run: ({ date }) => M.kpiScorecard(db, date),
    },
    {
      name: 'get_kpi_series',
      level: 'READ',
      description: 'Série diária de um KPI (valor, meta e farol) para ver tendência.',
      parameters: {
        type: 'OBJECT',
        properties: { kpi_id: { type: 'STRING', enum: KPI_IDS }, days: { type: 'INTEGER', description: '1 a 60' } },
        required: ['kpi_id'],
      },
      schema: z.object({ kpi_id: z.enum(KPI_IDS), days }),
      run: ({ kpi_id, days: d }) => M.kpiSeries(db, kpi_id, d),
    },
    {
      name: 'compare_shifts',
      level: 'READ',
      description: 'Compara T1/T2/T3 nos últimos N dias: produtividade, packed on time, CPT on time, missort, presença, fila, SPI, avarias da operação, diaristas.',
      parameters: { type: 'OBJECT', properties: { days: { type: 'INTEGER' } } },
      schema: z.object({ days }),
      run: ({ days: d }) => M.shiftComparison(db, d),
    },
    {
      name: 'get_eha_breakdown',
      level: 'READ',
      description: 'Avarias/exceções por responsável (OPERACAO, SELLER, TRANSPORTADORA), estágio e tipo de dano, com custo em R$.',
      parameters: { type: 'OBJECT', properties: { days: { type: 'INTEGER' } } },
      schema: z.object({ days }),
      run: ({ days: d }) => M.ehaBreakdown(db, d),
    },
    {
      name: 'get_route_performance',
      level: 'READ',
      description: 'Por rota: viagens, SPR, OPR (ocupação), CPT on time e atraso médio de partida. Ordenado pela pior ocupação.',
      parameters: { type: 'OBJECT', properties: { days: { type: 'INTEGER' } } },
      schema: z.object({ days }),
      run: ({ days: d }) => M.routePerformance(db, d),
    },
    {
      name: 'get_seller_offenders',
      level: 'READ',
      description: 'Sellers com mais exceções de responsabilidade própria (embalagem, etiqueta, peso) por 10 mil pacotes.',
      parameters: { type: 'OBJECT', properties: { limit: { type: 'INTEGER' } } },
      schema: z.object({ limit: z.number().int().min(1).max(50).default(10) }),
      run: ({ limit }) => M.sellerOffenders(db, limit),
    },
    {
      name: 'get_backlog_hourly',
      level: 'READ',
      description: 'Backlog hora a hora (total e envelhecido > 6h) com o turno de cada hora.',
      parameters: { type: 'OBJECT', properties: { hours: { type: 'INTEGER' } } },
      schema: z.object({ hours: z.number().int().min(1).max(336).default(48) }),
      run: ({ hours }) => M.backlogHourly(db, hours),
    },
    {
      name: 'get_package',
      level: 'READ',
      description: 'Dados de um pacote (por package_id ou código de rastreio), linha do tempo de bipes e caso EHA, se houver.',
      parameters: { type: 'OBJECT', properties: { id: { type: 'STRING' } }, required: ['id'] },
      schema: z.object({ id: z.string().min(3).max(40) }),
      run: ({ id }) => {
        const pkg = O.getPackage(db, id);
        return {
          package: pkg,
          timeline: O.packageTimeline(db, pkg.package_id),
          eha: db.prepare('SELECT case_id, reason, status, responsibility, resolution FROM eha_cases WHERE package_id = ?').all(pkg.package_id),
        };
      },
    },
    {
      name: 'list_open_eha_cases',
      level: 'READ',
      description: 'Casos de EHA não resolvidos (mais antigos primeiro), com descrição e status de classificação.',
      parameters: { type: 'OBJECT', properties: { limit: { type: 'INTEGER' } } },
      schema: z.object({ limit: z.number().int().min(1).max(50).default(15) }),
      run: ({ limit }) => db.prepare(`SELECT case_id, package_id, opened_at, reason, status, classified_by, responsibility,
                                       resolution, ai_confidence, substr(description, 1, 240) AS description
                                       FROM eha_cases WHERE status <> 'RESOLVIDO' ORDER BY opened_at LIMIT ?`).all(limit),
    },
    {
      name: 'get_ai_accuracy',
      level: 'READ',
      description: 'Acurácia medida da classificação automática da EHA contra o gabarito (por método).',
      parameters: { type: 'OBJECT', properties: {} },
      schema: z.object({}).passthrough(),
      run: () => M.aiAccuracy(db),
    },
    // ------------------------------------------------------------------ WRITE
    {
      name: 'classify_eha_case',
      level: 'WRITE',
      description: 'Classifica um caso de EHA (estágio, dano, responsável, tratativa) com o classificador auditável. Com apply=true, grava; fecha automaticamente só se passar em todos os guardrails, senão marca AGUARDANDO_HUMANO.',
      parameters: {
        type: 'OBJECT',
        properties: { case_id: { type: 'STRING' }, apply: { type: 'BOOLEAN' } },
        required: ['case_id'],
      },
      schema: z.object({ case_id: z.string().regex(/^EHA-/), apply: z.boolean().default(true) }),
      run: async ({ case_id, apply }) => {
        const c = O.getEhaCase(db, case_id);
        if (c.status === 'RESOLVIDO') return { case_id, skipped: 'caso já resolvido' };
        const out = await classifyCase(c, { llm });
        let applied = null;
        if (apply) {
          applied = O.applyEhaDecision(db, case_id, { ...out.final, needsHuman: out.needsHuman }, {
            by: out.method === 'IA' ? 'IA' : 'REGRAS', confidence: out.confidence,
            payload: { blockers: out.blockers, justification: out.justification, evidences: out.evidences, trace: out.trace },
            close: out.autoClose,
          });
        }
        return { case_id, method: out.method, classification: out.final, confidence: out.confidence, autoClosed: !!applied && out.autoClose, needsHuman: out.needsHuman, blockers: out.blockers, applied };
      },
    },
    {
      name: 'open_eha_case',
      level: 'WRITE',
      description: 'Abre um caso de EHA para um pacote (ex.: avaria reportada em conversa).',
      parameters: {
        type: 'OBJECT',
        properties: {
          package_id: { type: 'STRING' },
          reason: { type: 'STRING', enum: ['AVARIA', 'ETIQUETA_ILEGIVEL', 'MISSORT', 'DIVERGENCIA_PESO', 'EMBALAGEM_INADEQUADA', 'EXTRAVIO', 'SEM_ROTA'] },
          description: { type: 'STRING' },
        },
        required: ['package_id', 'reason', 'description'],
      },
      schema: z.object({
        package_id: z.string().min(3), description: z.string().min(15).max(2000),
        reason: z.enum(['AVARIA', 'ETIQUETA_ILEGIVEL', 'MISSORT', 'DIVERGENCIA_PESO', 'EMBALAGEM_INADEQUADA', 'EXTRAVIO', 'SEM_ROTA']),
      }),
      run: (a) => O.openEhaCase(db, { packageId: a.package_id, reason: a.reason, description: a.description, openedBy: 'AGENTE_IA' }),
    },
    {
      name: 'create_alert',
      level: 'WRITE',
      description: 'Registra e dispara um alerta operacional (deduplicado por 60 min).',
      parameters: {
        type: 'OBJECT',
        properties: {
          alert_type: { type: 'STRING', enum: ['BACKLOG_ALTO', 'SLA_EM_RISCO', 'TAXA_AVARIA', 'MISSORT_ALTO', 'EHA_ENVELHECIDO', 'OUTRO'] },
          severity: { type: 'STRING', enum: ['INFO', 'ATENCAO', 'CRITICO'] },
          title: { type: 'STRING' },
          body: { type: 'STRING' },
        },
        required: ['alert_type', 'severity', 'title', 'body'],
      },
      schema: z.object({
        alert_type: z.enum(['BACKLOG_ALTO', 'SLA_EM_RISCO', 'TAXA_AVARIA', 'MISSORT_ALTO', 'EHA_ENVELHECIDO', 'OUTRO']),
        severity: z.enum(['INFO', 'ATENCAO', 'CRITICO']),
        title: z.string().min(5).max(120),
        body: z.string().min(10).max(2000),
      }),
      run: (a) => O.createAlert(db, { source: 'AGENTE_IA', alertType: a.alert_type, severity: a.severity, title: a.title, body: a.body, dedupKey: `AGENTE:${a.alert_type}:${a.title}` }),
    },
  ];
  return { tools, byName: new Map(tools.map((t) => [t.name, t])), autonomy };
}

// Declarações no formato de function calling do Gemini, geradas a partir das ferramentas.
export function declarations(registry) {
  return registry.tools.map(({ name, description, parameters }) => ({ name, description, parameters }));
}
