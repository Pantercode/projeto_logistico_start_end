// Harness do agente e do classificador de EHA com um LLM falso (FakeLLM): voto por maioria,
// checagem de grounding, guardrails de auto-fechamento, orçamento de passos e números sem fonte.
// Nenhum teste chama a API do Gemini.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkInvariants } from '../src/agent/eha_policy.js';
import { classifyByRules } from '../src/agent/eha_rules.js';
import { classifyCase, groundingRate } from '../src/agent/eha_classifier.js';
import { AgentHarness, extractNumbers, ungroundedNumbers } from '../src/agent/harness.js';
import { buildTools } from '../src/agent/tools.js';
import * as O from '../src/domain/operations.js';
import { FakeLLM, tempDb } from './helpers.js';

const conveyorCase = {
  case_id: 'EHA-T-1', reason: 'AVARIA', size_class: 'M', declared_value: 300,
  description: 'Pacote (jogo de taças) travou na transferência da esteira M e caiu de cerca de 1 metro no piso. Resultado: peças quebradas, barulho de cacos. Câmera da linha confirma o momento da queda.',
};
const good = {
  evidencias: ['travou na transferência da esteira M', 'peças quebradas'], process_stage: 'ESTEIRA', damage_type: 'QUEBRA',
  responsibility: 'OPERACAO', resolution: 'INDENIZAR', severity: 'ALTA', confianca: 0.95, justificativa: 'Queda na esteira.',
};

test('regras: queda na esteira = OPERACAO/ESTEIRA/QUEBRA/INDENIZAR', () => {
  const r = classifyByRules(conveyorCase);
  assert.deepEqual(
    [r.classification.responsibility, r.classification.process_stage, r.classification.damage_type, r.classification.resolution],
    ['OPERACAO', 'ESTEIRA', 'QUEBRA', 'INDENIZAR'],
  );
});

test('regras: embalagem ruim do seller com vazamento = DEVOLVER_SELLER', () => {
  const r = classifyByRules({ reason: 'AVARIA', description: 'Volume de perfume recebido no inbound com frasco rompido, caixa úmida e com odor. Seller enviou caixa reaproveitada de outro produto, sem calço interno.' });
  assert.equal(r.classification.responsibility, 'SELLER');
  assert.equal(r.classification.resolution, 'DEVOLVER_SELLER');
});

test('regras: dano na doca mencionando staging continua DOCA', () => {
  const r = classifyByRules({ reason: 'AVARIA', description: 'Volume BULK (geladeira) caiu da paleteira durante o carregamento na doca D05. Quebra. Pacote já estava triado e conferido sem avarias no staging.' });
  assert.equal(r.classification.process_stage, 'DOCA');
});

test('invariantes pegam responsabilidade incompatível', () => {
  const v = checkInvariants({ ...good, responsibility: 'SELLER' });
  assert.ok(v.some((m) => m.includes('incompatível')));
  assert.deepEqual(checkInvariants(good), []);
});

test('grounding: evidência inventada não conta', () => {
  assert.equal(groundingRate(['caiu de cerca de 1 metro', 'motorista bêbado'], conveyorCase.description), 0.5);
});

test('classificador: 3 votos concordantes + regras concordam => fecha sozinho', async () => {
  const llm = new FakeLLM({ json: [good, good, good] });
  const out = await classifyCase(conveyorCase, { llm, samples: 3 });
  assert.equal(out.method, 'IA');
  assert.equal(out.final.responsibility, 'OPERACAO');
  assert.ok(out.confidence >= 0.85, `conf ${out.confidence}`);
  assert.equal(out.autoClose, true);
});

test('classificador: votos divididos => escala para humano', async () => {
  const seller = { ...good, responsibility: 'SELLER', process_stage: 'INBOUND', resolution: 'DEVOLVER_SELLER', confianca: 0.6 };
  const llm = new FakeLLM({ json: [good, seller, { ...seller, damage_type: 'AMASSADO', resolution: 'REEMBALAR_E_SEGUIR' }] });
  const out = await classifyCase(conveyorCase, { llm, samples: 3 });
  assert.equal(out.autoClose, false);
  assert.ok(out.blockers.length > 0);
});

test('classificador: tratativa incoerente é reparada pela política', async () => {
  const wrongRes = { ...good, resolution: 'REEMBALAR_E_SEGUIR' }; // quebra da operação deveria ser INDENIZAR
  const llm = new FakeLLM({ json: [wrongRes, wrongRes, wrongRes] });
  const out = await classifyCase(conveyorCase, { llm, samples: 3 });
  assert.equal(out.final.resolution, 'INDENIZAR');
  assert.equal(out.trace.repaired, true);
});

test('classificador: indenização alta exige aprovação mesmo com confiança alta', async () => {
  const llm = new FakeLLM({ json: [good, good, good] });
  const out = await classifyCase({ ...conveyorCase, declared_value: 6000 }, { llm, samples: 3 });
  assert.equal(out.autoClose, false);
  assert.ok(out.blockers.some((b) => b.includes('2.500')));
});

test('classificador: LLM fora do ar degrada para regras sem fechar', async () => {
  const llm = new FakeLLM({ json: [new Error('503'), new Error('503'), new Error('503')] });
  const out = await classifyCase(conveyorCase, { llm, samples: 3 });
  assert.equal(out.method, 'REGRAS');
  assert.equal(out.autoClose, false);
});

test('grounding numérico: detecta número inventado', () => {
  assert.deepEqual(extractNumbers('CPT 91,4% no T3 em 2026-12-08, 12 rotas'), [91.4]);
  assert.deepEqual(ungroundedNumbers('CPT on time foi 87,2% e o backlog 640', ['{"cpt":87.21,"backlog":640}']), []);
  assert.deepEqual(ungroundedNumbers('CPT on time foi 77,0%', ['{"cpt":87.21}']), [77]);
});

test('harness: valida args, executa ferramenta, verifica e corrige número sem fonte', async () => {
  const db = tempDb();
  O.receivePackage(db, { sellerId: 'SL-0001', routeId: 'RT-01', weightKg: 0.2, lengthCm: 18, widthCm: 12, heightCm: 3 });
  const llm = new FakeLLM({
    turns: [
      { calls: [{ name: 'get_kpi_series', args: { kpi_id: 'nao_existe' } }] }, // inválido -> guardrail
      { calls: [{ name: 'get_live_snapshot', args: {} }] },
      { text: 'Backlog está em 999 pacotes.' }, // número inventado -> rodada de correção
      { text: 'Diagnóstico: backlog de 1 pacote; sem CPT em risco.' },
    ],
  });
  const h = new AgentHarness({ db, llm, registry: buildTools({ db, llm, autonomy: 'AUTONOMO' }) });
  const r = await h.run({ goal: 'como está o backlog?' });
  assert.equal(r.status, 'OK');
  assert.match(r.answer, /1 pacote/);
  const kinds = db.prepare('SELECT kind FROM agent_steps WHERE run_id = ? ORDER BY step_id').all(r.runId).map((s) => s.kind);
  assert.ok(kinds.includes('GUARDRAIL'));
  assert.ok(kinds.filter((k) => k === 'VERIFY').length >= 2);
});

test('harness: modo ASSISTIDO não executa escrita', async () => {
  const db = tempDb();
  const llm = new FakeLLM({
    turns: [
      { calls: [{ name: 'create_alert', args: { alert_type: 'OUTRO', severity: 'INFO', title: 'Teste de alerta', body: 'corpo do alerta' } }] },
      { text: 'Proposta registrada.' },
    ],
  });
  const h = new AgentHarness({ db, llm, registry: buildTools({ db, llm, autonomy: 'ASSISTIDO' }) });
  await h.run({ goal: 'crie um alerta' });
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM alerts').get().n, 0);
});

test('harness: limite de passos impede loop infinito', async () => {
  const db = tempDb();
  const llm = new FakeLLM({ turns: Array.from({ length: 50 }, (_, i) => ({ calls: [{ name: 'get_live_snapshot', args: { i } }] })) });
  const h = new AgentHarness({ db, llm, registry: buildTools({ db, llm, autonomy: 'AUTONOMO' }), maxSteps: 4 });
  const r = await h.run({ goal: 'loop' });
  assert.equal(r.status, 'ABORTADO');
  assert.equal(r.steps, 4);
});
