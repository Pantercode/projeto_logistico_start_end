// Entrega de alertas por webhook (compatível com Slack: {text} e Discord: {content}).
import { config } from '../config.js';

const ICON = { INFO: 'ℹ️', ATENCAO: '⚠️', CRITICO: '🚨' };

// Envia ao webhook os alertas com delivered = 0 e marca os que o destino aceitou.
export async function deliverPendingAlerts(db, { webhookUrl = config.webhookUrl, fetchImpl = globalThis.fetch } = {}) {
  const pending = db.prepare('SELECT * FROM alerts WHERE delivered = 0 ORDER BY created_at LIMIT 20').all();
  if (!webhookUrl) return { delivered: 0, pending: pending.length, note: 'ALERT_WEBHOOK_URL não configurada' };
  let delivered = 0;
  for (const a of pending) {
    const text = `${ICON[a.severity] || ''} *[${a.severity}] ${a.title}*\n${a.body}\n_origem: ${a.source} • ${a.created_at}_`;
    try {
      const res = await fetchImpl(webhookUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, content: text.slice(0, 1900) }),
      });
      if (res.ok) {
        db.prepare('UPDATE alerts SET delivered = 1 WHERE alert_id = ?').run(a.alert_id);
        delivered += 1;
      }
    } catch {
      // mantém pendente para a próxima rodada
    }
  }
  return { delivered, pending: pending.length - delivered };
}
