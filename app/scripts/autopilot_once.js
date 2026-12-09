// Executa um ciclo do autopiloto (usado pelo pipeline / cron).
import { getDb } from '../src/db.js';
import { runAutopilot } from '../src/agent/autopilot.js';
import { GeminiClient } from '../src/llm/gemini.js';

const maxCases = Number(process.argv[2] || 15);
const r = await runAutopilot(getDb(), new GeminiClient(), { maxCases, log: (m) => console.log(m) });
console.log(JSON.stringify({ eha: r.eha, alerts: r.alerts, delivery: r.delivery }, null, 2));
if (r.brief) console.log(`\nBRIEFING:\n${r.brief}`);
