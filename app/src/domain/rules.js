// Regras puras de negócio — espelho de generator/soc_generator/rules.py.
// A paridade é garantida por config/rules_test_cases.json (testado dos dois lados).
import { RULES } from '../config.js';

// Classes de tamanho da menor para a maior.
export const SIZE_ORDER = ['PP', 'P', 'M', 'G', 'BULK'];

// Menor classe cujos limites de peso, maior lado e soma dos lados o volume respeita.
export function classifySize({ weightKg, lengthCm, widthCm, heightCm }) {
  const dims = [weightKg, lengthCm, widthCm, heightCm].map(Number);
  if (dims.some((v) => !Number.isFinite(v) || v <= 0)) throw new Error('peso e dimensões devem ser positivos');
  const [w, l, wd, h] = dims;
  const maxSide = Math.max(l, wd, h);
  const sum = l + wd + h;
  for (const cls of RULES.size_classes) {
    if (cls.max_weight_kg === null) return cls.code;
    if (w <= cls.max_weight_kg && maxSide <= cls.max_side_cm && sum <= cls.max_sum_cm) return cls.code;
  }
  return 'BULK';
}

// Esteira de cada classe de tamanho.
export function conveyorFor(sizeClass) {
  const cls = RULES.size_classes.find((c) => c.code === sizeClass);
  if (!cls) throw new Error(`classe de tamanho desconhecida: ${sizeClass}`);
  return cls.conveyor;
}

// Turno de um horário: T1 06–14, T2 14–22, T3 22–06.
export function shiftOf(date) {
  const h = date.getHours();
  if (h >= 6 && h < 14) return 'T1';
  if (h >= 14 && h < 22) return 'T2';
  return 'T3';
}

/** Data operacional do turno: T3 que começa às 22h pertence ao dia em que começou. */
export function shiftDateOf(date) {
  const d = new Date(date.getTime() - 6 * 3600 * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function atTime(base, hhmm) {
  const [hh, mm] = hhmm.split(':').map(Number);
  const d = new Date(base);
  d.setHours(hh, mm, 0, 0);
  return d;
}

// CPT prometido: o corte da rota no mesmo dia se der tempo de processar, senão no dia seguinte.
export function promisedDispatch(receivedAt, cutoffHHMM) {
  const earliest = new Date(receivedAt.getTime() + RULES.sla.min_processing_hours * 3600 * 1000);
  let candidate = atTime(earliest, cutoffHHMM);
  if (candidate < earliest) candidate = new Date(candidate.getTime() + 24 * 3600 * 1000);
  return candidate;
}

// Próxima saída da rota que o pacote ainda alcança (precisa estar pronto 30 min antes do corte).
export function nextDeparture(readyAt, cutoffHHMM) {
  const dockCutMs = RULES.sla.dock_cutoff_minutes_before_departure * 60 * 1000;
  let candidate = atTime(readyAt, cutoffHHMM);
  while (candidate.getTime() - dockCutMs < readyAt.getTime()) candidate = new Date(candidate.getTime() + 24 * 3600 * 1000);
  return candidate;
}

/** 'YYYY-MM-DD HH:MM:SS' ou ISO -> Date local */
export function parseTs(value) {
  if (value instanceof Date) return value;
  return new Date(String(value).replace(' ', 'T'));
}
