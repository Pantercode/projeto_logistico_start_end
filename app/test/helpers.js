// Utilidades de teste: banco temporário com cadastros mínimos e LLM simulado (determinístico).
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { openIsolated } from '../src/db.js';

export function tempDb() {
  const dir = mkdtempSync(path.join(tmpdir(), 'socflow-'));
  const db = openIsolated(path.join(dir, 'test.db'));
  db.prepare("INSERT INTO sellers VALUES ('SL-0001','Ateliê Teste de Unidade','SP','PRATA',0.8)").run();
  db.prepare("INSERT INTO routes VALUES ('RT-01','SP Zona Sul','LM-SP-SUL','D01','05:00','VAN',300)").run();
  db.prepare("INSERT INTO routes VALUES ('RT-02','Campinas','HUB-CAMPINAS','D02','10:00','TOCO',300)").run();
  db.prepare("INSERT INTO operators VALUES ('OP-0001','Ana Clara Bezerra','T1','INBOUND','2025-01-01')").run();
  return db;
}

/** LLM falso: devolve respostas de uma fila (ou função) e registra as chamadas. */
export class FakeLLM {
  constructor({ json = [], turns = [] } = {}) {
    this.available = true;
    this.json = json;
    this.turns = turns;
    this.calls = [];
  }

  async generateJson(args) {
    this.calls.push({ type: 'json', args });
    const next = typeof this.json === 'function' ? this.json(args, this.calls.length) : this.json.shift();
    if (next instanceof Error) throw next;
    return { data: next, usage: { in: 10, out: 10 }, model: 'fake' };
  }

  async generate(args) {
    this.calls.push({ type: 'gen', args });
    const t = this.turns.shift() ?? { text: 'fim' };
    const parts = t.calls ? t.calls.map((c) => ({ functionCall: c })) : [{ text: t.text }];
    return { model: 'fake', content: { role: 'model', parts }, functionCalls: t.calls ?? [], text: t.text ?? '', usage: { in: 100, out: 20 } };
  }
}
