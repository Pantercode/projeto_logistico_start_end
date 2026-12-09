// Harness do agente autônomo: loop de raciocínio + ferramentas com controles de confiabilidade.
//
// Controles:
//  1. Limite de passos e de tokens por execução (não entra em loop infinito nem estoura custo)
//  2. Validação zod dos argumentos de toda chamada de ferramenta; erro volta ao modelo para autocorreção
//  3. Permissões: ferramentas WRITE obedecem ao modo de autonomia (AUTONOMO executa, ASSISTIDO só propõe)
//  4. Orçamento de escrita por execução + idempotência (mesma chamada repetida devolve o resultado anterior)
//  5. Verificação final de grounding: todo número citado na resposta precisa existir nos dados das ferramentas;
//     se não existir, o modelo recebe uma rodada de correção
//  6. Trilha de auditoria completa em agent_runs / agent_steps
import { randomUUID } from 'node:crypto';
import { config } from '../config.js';
import { nowIso } from '../db.js';
import { declarations } from './tools.js';

// Regras do agente: só responder com números vindos de ferramenta, dizer quando não sabe e
// não escrever fora do orçamento de escrita.
export const AGENT_SYSTEM = `Você é o agente de operações de um centro de triagem (SOC) de e-commerce.
Fluxo do CD: pátio (check-in de carretas LH e vans FM/PUDO) -> inbound (bipe received) -> indução nas esteiras por tamanho
(PP/P sorter, M, G, Bulk manual) -> triagem/packed na TO da rota -> outbound (handover na doca, partida no CPT) -> LMH.
Exceções vão para a EHA (avaria, etiqueta, missort, peso, extravio) e são atribuídas à OPERACAO, SELLER ou TRANSPORTADORA.

A operação é avaliada por 26 KPIs em 7 pilares (Pessoas & Presença; Pulso & Produtividade; Pátio & Travessia;
Janelas, Fila & Backlog; Frota & Ocupação; Qualidade, Perdas & Desvios; Segurança).
Atenção: "% Absenteeism" aqui mede PRESENÇA ativa (95% = 95% do time trabalhando).

Regras:
- Use as ferramentas para obter dados. NUNCA invente números: todo número na resposta deve vir de uma ferramenta.
- Para diagnóstico, cruze pilares (ex.: CPT caiu -> veja backlog, presença, diaristas, missort, fila por turno).
- Você é autônomo para classificar casos de EHA e registrar alertas quando os dados justificarem.
- Responda em português do Brasil, direto, no formato: Diagnóstico -> Evidências (KPI, valor, meta, data) -> Ações recomendadas.`;

const MAX_RESULT_CHARS = 12000;
const MAX_WRITES = 25;

function compact(obj) {
  const s = JSON.stringify(obj, (k, v) => (typeof v === 'bigint' ? Number(v) : v));
  return s.length > MAX_RESULT_CHARS ? `${s.slice(0, MAX_RESULT_CHARS)}…(truncado)` : s;
}

/** Resultado de ferramenta no formato aceito pelo Gemini (objeto), truncado se for grande demais. */
function forModel(out) {
  const s = JSON.stringify(out ?? null, (k, v) => (typeof v === 'bigint' ? Number(v) : v));
  if (s.length <= MAX_RESULT_CHARS) return { result: JSON.parse(s) };
  return { result_truncated_json: s.slice(0, MAX_RESULT_CHARS), note: 'resultado truncado; refine a consulta (menos dias/linhas)' };
}

/** Extrai números "relevantes" de um texto (ignora anos, datas, horas e números pequenos de lista). */
export function extractNumbers(text) {
  const cleaned = String(text)
    .replace(/\b\d{4}-\d{2}-\d{2}\b/g, ' ')
    .replace(/\b\d{1,2}:\d{2}\b/g, ' ')
    .replace(/\b(T[123]|RT-\d+|D\d+|SL-\d+|OP-\d+|EHA-[\w-]+|PKG-\d+|SIM-\d+|W-1|D-1)\b/gi, ' ');
  const nums = [];
  for (const m of cleaned.matchAll(/-?\d+(?:[.,]\d+)?/g)) {
    const v = parseFloat(m[0].replace(',', '.'));
    if (!Number.isFinite(v) || (Number.isInteger(v) && Math.abs(v) <= 31) || (v >= 2020 && v <= 2030)) continue;
    nums.push(v);
  }
  return nums;
}

// Números da resposta final que não aparecem em nenhum resultado de ferramenta desta execução.
export function ungroundedNumbers(answer, toolOutputs) {
  const haystack = toolOutputs.join(' ');
  const available = new Set();
  for (const m of haystack.matchAll(/-?\d+(?:\.\d+)?/g)) available.add(parseFloat(m[0]));
  const avail = [...available];
  return extractNumbers(answer).filter((n) => !avail.some((a) => {
    const tol = Math.max(0.051, Math.abs(a) * 0.006); // aceita arredondamento
    return Math.abs(a - n) <= tol || Math.abs(a * 100 - n) <= 0.6; // fração -> percentual
  }));
}

// Loop do agente com limites: passos, tokens, validação de argumentos (zod), permissões de escrita,
// idempotência e uma rodada de correção quando a resposta traz número sem fonte.
export class AgentHarness {
  constructor({ db, llm, registry, maxSteps = config.agent.maxSteps, maxTokens = config.agent.maxTokensPerRun }) {
    this.db = db;
    this.llm = llm;
    this.registry = registry;
    this.maxSteps = maxSteps;
    this.maxTokens = maxTokens;
  }

  log(runId, stepNo, kind, name, input, output, durationMs) {
    this.db.prepare(`INSERT INTO agent_steps (run_id, step_no, kind, name, input, output, duration_ms, created_at)
                     VALUES (?,?,?,?,?,?,?,?)`)
      .run(runId, stepNo, kind, name ?? null, input == null ? null : compact(input), output == null ? null : compact(output), durationMs ?? null, nowIso());
  }

  async callTool(runId, step, call, state) {
    const tool = this.registry.byName.get(call.name);
    const t0 = Date.now();
    if (!tool) {
      const out = { error: `ferramenta inexistente: ${call.name}` };
      this.log(runId, step, 'GUARDRAIL', call.name, call.args, out);
      return out;
    }
    const parsed = tool.schema.safeParse(call.args ?? {});
    if (!parsed.success) {
      const out = { error: 'argumentos inválidos', detalhes: parsed.error.issues.map((i) => `${i.path.join('.')}: ${i.message}`) };
      this.log(runId, step, 'GUARDRAIL', call.name, call.args, out);
      return out;
    }
    const key = `${call.name}:${JSON.stringify(parsed.data)}`;
    if (state.cache.has(key)) return { ...state.cache.get(key), _nota: 'resultado reaproveitado (chamada idêntica)' };

    if (tool.level === 'WRITE') {
      if (this.registry.autonomy !== 'AUTONOMO') {
        const out = { proposta_registrada: true, mensagem: 'Modo ASSISTIDO: ação proposta, aguardando aprovação humana.', acao: call.name, args: parsed.data };
        this.log(runId, step, 'GUARDRAIL', call.name, parsed.data, out);
        return out;
      }
      if (state.writes >= MAX_WRITES) {
        const out = { error: `orçamento de escrita esgotado (${MAX_WRITES} ações por execução)` };
        this.log(runId, step, 'GUARDRAIL', call.name, parsed.data, out);
        return out;
      }
      state.writes += 1;
    }
    this.log(runId, step, 'TOOL_CALL', call.name, parsed.data, null);
    let out;
    try {
      out = await tool.run(parsed.data);
    } catch (err) {
      out = { error: err.message };
    }
    this.log(runId, step, out?.error ? 'ERROR' : 'TOOL_RESULT', call.name, null, out, Date.now() - t0);
    state.cache.set(key, out);
    return out;
  }

  /**
   * Executa um objetivo. `history` = turnos anteriores [{role:'user'|'model', text}] (chat).
   */
  async run({ goal, trigger = 'CHAT', history = [] }) {
    const runId = randomUUID();
    this.db.prepare(`INSERT INTO agent_runs (run_id, started_at, trigger, goal, status) VALUES (?,?,?,?, 'RODANDO')`)
      .run(runId, nowIso(), trigger, goal.slice(0, 2000));
    const contents = [
      ...history.slice(-8).map((h) => ({ role: h.role === 'model' ? 'model' : 'user', parts: [{ text: h.text }] })),
      { role: 'user', parts: [{ text: goal }] },
    ];
    const state = { cache: new Map(), writes: 0, toolOutputs: [], tokensIn: 0, tokensOut: 0 };
    const decls = declarations(this.registry);
    let step = 0;
    let answer = '';
    let verified = false;
    let status = 'OK';
    let error = null;

    try {
      while (step < this.maxSteps) {
        step += 1;
        if (state.tokensIn + state.tokensOut > this.maxTokens) {
          this.log(runId, step, 'GUARDRAIL', 'token_budget', null, { tokens: state.tokensIn + state.tokensOut });
          status = 'ABORTADO';
          answer = answer || 'Execução interrompida: orçamento de tokens atingido.';
          break;
        }
        const t0 = Date.now();
        const res = await this.llm.generate({ contents, system: AGENT_SYSTEM, tools: decls, temperature: 0.2 });
        state.tokensIn += res.usage.in;
        state.tokensOut += res.usage.out;
        this.log(runId, step, 'LLM', res.model, null, { text: res.text?.slice(0, 2000), calls: res.functionCalls }, Date.now() - t0);
        contents.push(res.content);

        if (res.functionCalls.length) {
          const parts = [];
          for (const call of res.functionCalls) {
            const out = await this.callTool(runId, step, call, state);
            state.toolOutputs.push(compact(out));
            parts.push({ functionResponse: { name: call.name, response: forModel(out) } });
          }
          contents.push({ role: 'user', parts });
          continue;
        }

        answer = res.text?.trim() || '';
        // verificação de grounding (uma rodada de correção no máximo)
        const bad = ungroundedNumbers(answer, state.toolOutputs);
        this.log(runId, step, 'VERIFY', 'grounding', { numeros_sem_fonte: bad }, { ok: bad.length === 0 });
        if (bad.length && !verified && state.toolOutputs.length) {
          verified = true;
          contents.push({
            role: 'user',
            parts: [{ text: `VERIFICAÇÃO AUTOMÁTICA: os números ${bad.join(', ')} não aparecem nos dados retornados pelas ferramentas. Reescreva a resposta usando apenas valores retornados (consulte mais ferramentas se precisar).` }],
          });
          continue;
        }
        break;
      }
      if (!answer) {
        status = 'ABORTADO';
        answer = 'Não concluí dentro do limite de passos. Veja a trilha de auditoria.';
      }
    } catch (err) {
      status = 'FALHOU';
      error = err.message;
      answer = `Falha do agente: ${err.message}`;
      this.log(runId, step, 'ERROR', 'exception', null, { error: err.message });
    }

    this.db.prepare(`UPDATE agent_runs SET finished_at=?, status=?, steps=?, tokens_in=?, tokens_out=?, final_answer=?, error=? WHERE run_id=?`)
      .run(nowIso(), status, step, state.tokensIn, state.tokensOut, answer, error, runId);
    return { runId, status, answer, steps: step, writes: state.writes, tokens: state.tokensIn + state.tokensOut };
  }
}
