// Classificador de casos da EHA com harness de confiabilidade.
//
//   descrição + contexto do pacote
//        │
//        ├─► Regras (determinístico)  ───────────────┐
//        │                                             │ cruzamento
//        └─► LLM × N amostras (self-consistency) ─► votação por campo
//                 │                                    │
//                 ├─ schema/enum garantidos pelo responseSchema
//                 ├─ grounding: evidências citadas precisam existir no texto
//                 └─ invariantes da política ─► reparo determinístico ─► guardrails ─► AUTO-FECHAR ou ESCALAR
//
import { RULES } from '../config.js';
import { CLASSIFICATION_SCHEMA, checkInvariants, FIELDS, POLICY_TEXT } from './eha_policy.js';
import { classifyByRules, resolutionFor } from './eha_rules.js';

const norm = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/\s+/g, ' ').trim();

// Instrução fixa do classificador: política de responsabilidade, enums válidos e a regra de
// citar trechos literais da descrição como evidência.
export const SYSTEM_PROMPT = `Você é o analista sênior da EHA (Exception Handling Area) de um centro de triagem de e-commerce.
Sua tarefa: classificar cada exceção (avaria, etiqueta, missort, peso, extravio) de forma auditável.
${POLICY_TEXT}`;

// Prompt de um caso: descrição do operador, dados do pacote e a sugestão das regras (como pista, não como resposta).
export function buildPrompt(c) {
  return `CASO ${c.case_id}
Motivo de abertura: ${c.reason}
Pacote: classe ${c.size_class ?? '?'} | categoria ${c.category ?? '?'} | produto "${c.product_name ?? '?'}" | frágil: ${c.is_fragile ? 'sim' : 'não'} | valor declarado R$ ${c.declared_value ?? '?'}
Seller: ${c.seller_name ?? c.seller_id ?? '?'} (score histórico de embalagem ${c.packaging_score ?? '?'})
Descrição do operador:
"""${c.description}"""

Classifique seguindo a política. Em "evidencias", copie trechos literais da descrição.`;
}

function majority(values) {
  const counts = new Map();
  for (const v of values) counts.set(v, (counts.get(v) || 0) + 1);
  let best;
  let bestN = -1;
  for (const [v, n] of counts) if (n > bestN) { best = v; bestN = n; }
  return { value: best, share: bestN / values.length };
}

/** Fração das evidências citadas que existem literalmente (normalizado) na descrição. */
export function groundingRate(evidences, description) {
  if (!evidences?.length) return 0;
  const d = norm(description);
  const ok = evidences.filter((e) => {
    const q = norm(e).replace(/^["'“”]+|["'“”.]+$/g, '');
    return q.length >= 4 && d.includes(q);
  }).length;
  return ok / evidences.length;
}

// Corrige de forma determinística o que viola a política (ex.: culpa SELLER com etapa ESTEIRA) e registra o que mudou.
export function repair(classification, reason, description) {
  const c = { ...classification };
  const before = checkInvariants(c);
  if (!before.length) return { classification: c, repaired: false, violations: [] };
  c.resolution = resolutionFor({ ...c, reason }, description);
  if (c.damage_type === 'VIOLACAO') c.resolution = 'AGUARDANDO_ANALISE';
  return { classification: c, repaired: true, violations: checkInvariants(c), original: before };
}

// Decide se o caso pode fechar sozinho: confiança >= 0,85, sem violação, evidência encontrada no texto,
// não crítico e indenização até R$ 2.500. Qualquer falha manda para AGUARDANDO_HUMANO.
export function guardrails(final, { confidence, violations, caseRow }) {
  const reasons = [];
  const threshold = RULES.eha.auto_close_min_confidence;
  if (confidence < threshold) reasons.push(`confiança ${confidence.toFixed(2)} < ${threshold}`);
  if (violations.length) reasons.push(`invariantes violados: ${violations.join('; ')}`);
  if (final.resolution === 'AGUARDANDO_ANALISE') reasons.push('política exige análise humana');
  if (final.severity === 'CRITICA') reasons.push('severidade CRÍTICA exige aprovação humana');
  if (final.resolution === 'INDENIZAR' && Number(caseRow.declared_value) > 2500) {
    reasons.push(`indenização acima de R$ 2.500 (R$ ${caseRow.declared_value}) exige aprovação`);
  }
  return reasons;
}

/**
 * @param {object} caseRow  linha de getEhaCase()
 * @param {object} opts { llm?: GeminiClient, samples?: number, image?: {mimeType, base64} }
 */
export async function classifyCase(caseRow, { llm, samples = RULES.eha.self_consistency_samples, image } = {}) {
  const rules = classifyByRules({ reason: caseRow.reason, description: caseRow.description, sizeClass: caseRow.size_class });
  const trace = { rules, samples: [], startedAt: new Date().toISOString() };

  if (!llm?.available) {
    const r = repair(rules.classification, caseRow.reason, caseRow.description);
    const confidence = rules.confidence;
    const blockers = guardrails(r.classification, { confidence, violations: r.violations, caseRow });
    return {
      method: 'REGRAS', final: r.classification, confidence, autoClose: blockers.length === 0,
      needsHuman: blockers.length > 0, blockers, trace,
    };
  }

  const temps = [0, 0.6, 0.9, 0.4, 0.8].slice(0, Math.max(1, samples));
  const prompt = buildPrompt(caseRow);
  const settled = await Promise.allSettled(temps.map((temperature) => llm.generateJson({
    prompt, system: SYSTEM_PROMPT, schema: CLASSIFICATION_SCHEMA, temperature, image,
  })));
  const votes = [];
  for (const s of settled) {
    if (s.status === 'fulfilled') {
      const g = groundingRate(s.value.data.evidencias, caseRow.description);
      votes.push({ ...s.value.data, grounding: g, model: s.value.model });
      trace.samples.push({ ok: true, model: s.value.model, grounding: g, ...s.value.data });
    } else {
      trace.samples.push({ ok: false, error: String(s.reason?.message || s.reason) });
    }
  }
  if (!votes.length) {
    // LLM indisponível: degrada com segurança para as regras, sem auto-fechar
    const r = repair(rules.classification, caseRow.reason, caseRow.description);
    return {
      method: 'REGRAS', final: r.classification, confidence: Math.min(rules.confidence, 0.6), autoClose: false,
      needsHuman: true, blockers: ['LLM indisponível; classificação por regras precisa de revisão'], trace,
    };
  }

  // votação por campo (amostras sem grounding mínimo contam menos: são descartadas se houver alternativa)
  const grounded = votes.filter((v) => v.grounding >= 0.5);
  const pool = grounded.length >= Math.ceil(votes.length / 2) ? grounded : votes;
  const voted = {};
  const agreement = {};
  for (const f of [...FIELDS, 'severity']) {
    const m = majority(pool.map((v) => v[f]));
    voted[f] = m.value;
    agreement[f] = m.share;
  }
  const minAgreement = Math.min(...FIELDS.map((f) => agreement[f]));
  const meanSelf = pool.reduce((a, v) => a + Number(v.confianca || 0), 0) / pool.length;
  const meanGrounding = votes.reduce((a, v) => a + v.grounding, 0) / votes.length;

  const r = repair(voted, caseRow.reason, caseRow.description);
  const final = r.classification;

  // cruzamento com as regras: quando as duas fontes independentes concordam, a confiança sobe
  const rulesAgree = ['responsibility', 'process_stage'].every((f) => rules.classification[f] === final[f]);
  const strongRulesDisagree = !rulesAgree && rules.confidence >= 0.85;
  let confidence = 0.45 * minAgreement + 0.25 * Math.min(1, Math.max(0, meanSelf)) + 0.15 * meanGrounding + 0.15 * (rulesAgree ? 1 : 0);
  if (r.repaired) confidence -= 0.05;
  if (strongRulesDisagree) confidence -= 0.15;
  confidence = Math.max(0, Math.min(1, Number(confidence.toFixed(3))));

  const blockers = guardrails(final, { confidence, violations: r.violations, caseRow });
  if (strongRulesDisagree) {
    blockers.push(`LLM e regras divergem: LLM=${final.responsibility}/${final.process_stage} regras=${rules.classification.responsibility}/${rules.classification.process_stage}`);
  }
  Object.assign(trace, { agreement, meanSelf, meanGrounding, rulesAgree, repaired: r.repaired, repairFrom: r.original });

  return {
    method: 'IA', final, confidence, autoClose: blockers.length === 0, needsHuman: blockers.length > 0, blockers,
    justification: pool[0]?.justificativa, evidences: pool[0]?.evidencias, trace,
  };
}
