// Acesso ao SQLite operacional com o módulo nativo node:sqlite (sem dependência nativa externa).
import { mkdirSync } from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { config, RULES, SCHEMA_SQL } from './config.js';

let db;

// Conexão única do processo com o SQLite (WAL ligado), criada e migrada na primeira chamada.
export function getDb(dbPath = config.dbPath) {
  if (db) return db;
  mkdirSync(path.dirname(dbPath), { recursive: true });
  db = new DatabaseSync(dbPath);
  db.exec('PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=10000;');
  db.exec(SCHEMA_SQL);
  migrate(db);
  return db;
}

/** Fecha a conexão (usado nos testes). */
export function closeDb() {
  if (db) db.close();
  db = undefined;
}

/** Abre um banco isolado (testes) sem afetar o singleton. */
export function openIsolated(dbPath) {
  const d = new DatabaseSync(dbPath);
  d.exec('PRAGMA foreign_keys=ON;');
  d.exec(SCHEMA_SQL);
  migrate(d);
  return d;
}

/** Migração aditiva: adiciona colunas que existem no schema.sql e faltam no banco. */
function migrate(d) {
  const ref = new DatabaseSync(':memory:');
  ref.exec(SCHEMA_SQL);
  const tables = ref.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").all();
  for (const { name } of tables) {
    const have = new Set(d.prepare(`PRAGMA table_info(${name})`).all().map((c) => c.name));
    for (const col of ref.prepare(`PRAGMA table_info(${name})`).all()) {
      if (!have.has(col.name)) {
        const type = (col.type || 'TEXT').toUpperCase().replace(/[^A-Z]/g, '') || 'TEXT';
        d.exec(`ALTER TABLE ${name} ADD COLUMN ${col.name} ${type}`);
      }
    }
  }
  ref.close();
  // cadastro de esteiras vem das regras de negócio (fonte única)
  const ins = d.prepare('INSERT OR IGNORE INTO conveyors (conveyor_id, conveyor_name, size_classes, capacity_per_hour) VALUES (?,?,?,?)');
  for (const c of RULES.conveyors) ins.run(c.conveyor_id, c.conveyor_name, c.size_classes, c.capacity_per_hour);
}

// Agora no formato que o banco usa: 'YYYY-MM-DD HH:MM:SS', horário local.
export function nowIso(date = new Date()) {
  // horário local do CD, formato 'YYYY-MM-DD HH:MM:SS' (igual ao gerador Python)
  const p = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())} ${p(date.getHours())}:${p(date.getMinutes())}:${p(date.getSeconds())}`;
}

// Roda `fn` numa transação; qualquer exceção desfaz tudo.
export function tx(d, fn) {
  d.exec('BEGIN');
  try {
    const out = fn();
    d.exec('COMMIT');
    return out;
  } catch (err) {
    d.exec('ROLLBACK');
    throw err;
  }
}

// Diz se a tabela existe (os marts só aparecem depois do primeiro dbt build).
export function tableExists(d, name) {
  return !!d.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?").get(name);
}
