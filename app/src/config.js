// Configuração central: carrega .env da raiz do projeto e as regras de negócio compartilhadas.
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// Raiz do repositório (o app lê config/, db/ e data/ de lá).
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');

const envPath = path.join(ROOT, '.env');
if (existsSync(envPath)) {
  // process.loadEnvFile existe no Node >= 21.7; não sobrescreve variáveis já definidas
  for (const line of readFileSync(envPath, 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/i);
    if (m && process.env[m[1]] === undefined) process.env[m[1]] = m[2].replace(/^['"]|['"]$/g, '');
  }
}

// Regras de negócio compartilhadas com o gerador Python (config/business_rules.json).
export const RULES = JSON.parse(readFileSync(path.join(ROOT, 'config', 'business_rules.json'), 'utf8'));
// Schema do banco operacional, o mesmo usado pelo gerador.
export const SCHEMA_SQL = readFileSync(path.join(ROOT, 'db', 'schema.sql'), 'utf8');

// Configuração do app lida do ambiente (.env), com valores padrão para rodar local.
export const config = {
  port: Number(process.env.PORT || 3000),
  dbPath: process.env.SOC_DB_PATH ? path.resolve(process.env.SOC_DB_PATH) : path.join(ROOT, 'data', 'soc.db'),
  uploadsDir: path.join(ROOT, 'data', 'uploads'),
  gemini: {
    apiKey: process.env.GEMINI_API_KEY || '',
    model: process.env.GEMINI_MODEL || 'gemini-3.5-flash',
    fallbackModels: (process.env.GEMINI_FALLBACK_MODELS || 'gemini-3.1-flash-lite,gemini-2.5-flash')
      .split(',').map((s) => s.trim()).filter(Boolean),
    timeoutMs: Number(process.env.GEMINI_TIMEOUT_MS || 60000),
  },
  agent: {
    maxSteps: Number(process.env.AGENT_MAX_STEPS || 12),
    maxTokensPerRun: Number(process.env.AGENT_MAX_TOKENS || 200000),
    // AUTONOMO: executa ações de escrita sozinho (dentro dos guardrails)
    // ASSISTIDO: ações de escrita viram propostas que um humano aprova
    autonomy: (process.env.AGENT_AUTONOMY || 'AUTONOMO').toUpperCase(),
    autopilotMinutes: Number(process.env.AUTOPILOT_MINUTES || 15),
  },
  webhookUrl: process.env.ALERT_WEBHOOK_URL || '',
};
