// Avaliação de acurácia da classificação da EHA.
//   node scripts/run_evals.js            -> regras + IA (Gemini) no gabarito escrito à mão
//   node scripts/run_evals.js --offline  -> só regras (roda no CI sem chave)
//   --sim N                              -> também avalia N casos simulados contra eha_ground_truth
//   --min-acc 0.9                        -> falha (exit 1) se a acurácia de responsabilidade ficar abaixo
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { ROOT } from '../src/config.js';
import { getDb } from '../src/db.js';
import { classifyCase } from '../src/agent/eha_classifier.js';
import { classifyByRules } from '../src/agent/eha_rules.js';
import { FIELDS } from '../src/agent/eha_policy.js';
import { GeminiClient } from '../src/llm/gemini.js';

const args = process.argv.slice(2);
const offline = args.includes('--offline');
const simN = Number(args[args.indexOf('--sim') + 1]) || (args.includes('--sim') ? 30 : 0);
const minAcc = args.includes('--min-acc') ? Number(args[args.indexOf('--min-acc') + 1]) : null;

const golden = JSON.parse(readFileSync(path.join(ROOT, 'evals', 'eha_golden.json'), 'utf8')).cases;
const llm = offline ? null : new GeminiClient();
if (!offline && !llm.available) {
  console.error('Sem GEMINI_API_KEY: rodando só regras (use --offline para silenciar).');
}

function score(results) {
  const acc = {};
  for (const f of [...FIELDS, 'exact']) acc[f] = 0;
  const confusion = {};
  for (const r of results) {
    let all = true;
    for (const f of FIELDS) {
      const ok = r.pred[f] === r.expected[f];
      acc[f] += ok ? 1 : 0;
      all &&= ok;
    }
    acc.exact += all ? 1 : 0;
    const key = `${r.expected.responsibility} -> ${r.pred.responsibility}`;
    confusion[key] = (confusion[key] || 0) + 1;
  }
  for (const k of Object.keys(acc)) acc[k] = Number((acc[k] / Math.max(1, results.length)).toFixed(3));
  const auto = results.filter((r) => r.autoClose);
  const autoPrecision = auto.length ? auto.filter((r) => FIELDS.every((f) => r.pred[f] === r.expected[f])).length / auto.length : null;
  return { n: results.length, accuracy: acc, autoCloseRate: Number((auto.length / Math.max(1, results.length)).toFixed(3)), autoClosePrecision: autoPrecision === null ? null : Number(autoPrecision.toFixed(3)), confusion };
}

async function evaluate(cases, label) {
  const rules = [];
  const ai = [];
  for (const c of cases) {
    const caseRow = { case_id: c.id, reason: c.reason, description: c.description, size_class: c.size_class, declared_value: c.declared_value };
    const r = classifyByRules(caseRow);
    rules.push({ id: c.id, expected: c.expected, pred: r.classification, autoClose: r.confidence >= 0.85 });
    if (llm?.available) {
      try {
        const out = await classifyCase(caseRow, { llm });
        ai.push({ id: c.id, expected: c.expected, pred: out.final, autoClose: out.autoClose, confidence: out.confidence, blockers: out.blockers });
        process.stdout.write(FIELDS.every((f) => out.final[f] === c.expected[f]) ? '.' : 'x');
      } catch (err) {
        ai.push({ id: c.id, expected: c.expected, pred: {}, autoClose: false, error: err.message });
        process.stdout.write('E');
      }
    }
  }
  if (ai.length) process.stdout.write('\n');
  return {
    label,
    rules: score(rules),
    ai: ai.length ? score(ai) : null,
    errors: { rules: rules.filter((r) => FIELDS.some((f) => r.pred[f] !== r.expected[f])).map((r) => ({ id: r.id, expected: r.expected, pred: r.pred })),
      ai: ai.filter((r) => FIELDS.some((f) => r.pred[f] !== r.expected[f])).map((r) => ({ id: r.id, expected: r.expected, pred: r.pred, blockers: r.blockers, error: r.error })) },
  };
}

const report = { at: new Date().toISOString(), model: llm?.available ? llm.models[0] : null, suites: [] };
report.suites.push(await evaluate(golden, 'golden (texto livre, escrito à mão)'));

if (simN) {
  const db = getDb();
  const sims = db.prepare(`SELECT e.case_id AS id, e.reason, e.description, p.size_class, p.declared_value,
      g.process_stage, g.damage_type, g.responsibility, g.resolution
      FROM eha_cases e JOIN eha_ground_truth g USING (case_id) JOIN packages p USING (package_id)
      ORDER BY e.case_id LIMIT ?`).all(simN);
  report.suites.push(await evaluate(sims.map((s) => ({ ...s, expected: { process_stage: s.process_stage, damage_type: s.damage_type, responsibility: s.responsibility, resolution: s.resolution } })), `simulados (${sims.length})`));
}
if (llm) report.usage = llm.usage;

const dir = path.join(ROOT, 'data', 'eval_reports');
mkdirSync(dir, { recursive: true });
const file = path.join(dir, `eval_${report.at.replace(/[:.]/g, '-')}.json`);
writeFileSync(file, JSON.stringify(report, null, 2));

for (const s of report.suites) {
  console.log(`\n== ${s.label}`);
  console.log('  regras:', JSON.stringify(s.rules.accuracy), `auto-close ${s.rules.autoCloseRate} precisão ${s.rules.autoClosePrecision}`);
  if (s.ai) console.log('  IA    :', JSON.stringify(s.ai.accuracy), `auto-close ${s.ai.autoCloseRate} precisão ${s.ai.autoClosePrecision}`);
}
console.log(`\nrelatório: ${file}`);

if (minAcc !== null) {
  const main = report.suites[0];
  const acc = (main.ai ?? main.rules).accuracy.responsibility;
  if (acc < minAcc) {
    console.error(`FALHOU: acurácia de responsabilidade ${acc} < ${minAcc}`);
    process.exit(1);
  }
}
