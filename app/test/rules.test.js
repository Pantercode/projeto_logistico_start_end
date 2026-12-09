// Paridade com o Python: mesmos casos de config/rules_test_cases.json
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { ROOT } from '../src/config.js';
import { classifySize, nextDeparture, promisedDispatch, shiftDateOf, shiftOf } from '../src/domain/rules.js';
import { nowIso } from '../src/db.js';

const cases = JSON.parse(readFileSync(path.join(ROOT, 'config', 'rules_test_cases.json'), 'utf8'));
const d = (s) => new Date(s);

test('classifySize segue a tabela compartilhada', () => {
  for (const c of cases.classify_size) {
    const [weightKg, lengthCm, widthCm, heightCm] = c.dim;
    assert.equal(classifySize({ weightKg, lengthCm, widthCm, heightCm }), c.expected, c.why);
  }
});

test('classifySize rejeita medidas inválidas', () => {
  assert.throws(() => classifySize({ weightKg: 0, lengthCm: 10, widthCm: 10, heightCm: 10 }));
  assert.throws(() => classifySize({ weightKg: 1, lengthCm: -1, widthCm: 10, heightCm: 10 }));
});

test('shiftOf: T1 06-14, T2 14-22, T3 22-06', () => {
  for (const c of cases.shift_of) assert.equal(shiftOf(d(c.ts)), c.expected, c.ts);
});

test('shiftDateOf: madrugada do T3 pertence ao dia em que o turno começou', () => {
  assert.equal(shiftDateOf(d('2026-12-02T03:00:00')), '2026-12-01');
  assert.equal(shiftDateOf(d('2026-12-01T23:00:00')), '2026-12-01');
  assert.equal(shiftDateOf(d('2026-12-02T06:00:00')), '2026-12-02');
});

test('promisedDispatch respeita processamento mínimo', () => {
  for (const c of cases.promised_dispatch) {
    assert.equal(nowIso(promisedDispatch(d(c.received_at), c.cutoff)), c.expected.replace('T', ' '));
  }
});

test('nextDeparture respeita corte de doca de 30 min', () => {
  for (const c of cases.next_departure) {
    assert.equal(nowIso(nextDeparture(d(c.ready_at), c.cutoff)), c.expected.replace('T', ' '));
  }
});
