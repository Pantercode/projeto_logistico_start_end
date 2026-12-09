// Cliente REST do Gemini, sem SDK. Suporta:
//  - function calling (ferramentas do agente)
//  - saída estruturada (responseSchema) para classificação
//  - imagem inline (foto da avaria)
//  - retry com backoff, respeito ao retryDelay do 429 e fallback para modelos alternativos
//  - injeção de `fetchImpl` para testes determinísticos (LLM simulado)
import { config } from '../config.js';

const API = 'https://generativelanguage.googleapis.com/v1beta/models';

// Falha do LLM depois de esgotar retries e modelos alternativos.
export class LLMError extends Error {
  constructor(message, { retryable = false, status } = {}) {
    super(message);
    this.retryable = retryable;
    this.status = status;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function retryDelaySeconds(body) {
  const details = body?.error?.details || [];
  const info = details.find((d) => String(d['@type'] || '').endsWith('RetryInfo'));
  return info ? parseFloat(String(info.retryDelay || '0').replace('s', '')) : null;
}

// Cliente REST do Gemini sem SDK: function calling, saída JSON com schema, imagem inline,
// retry com backoff, respeito ao retryDelay do 429 e troca de modelo sem cota.
export class GeminiClient {
  constructor({ apiKey = config.gemini.apiKey, model = config.gemini.model, fallbackModels = config.gemini.fallbackModels,
    timeoutMs = config.gemini.timeoutMs, maxRetries = 4, fetchImpl = globalThis.fetch } = {}) {
    this.apiKey = apiKey;
    this.models = [model, ...fallbackModels.filter((m) => m !== model)];
    this.timeoutMs = timeoutMs;
    this.maxRetries = maxRetries;
    this.fetch = fetchImpl;
    this.usage = { calls: 0, tokensIn: 0, tokensOut: 0, fallbacks: 0 };
  }

  get available() {
    return Boolean(this.apiKey) || this.fetch !== globalThis.fetch;
  }

  /**
   * Chamada genérica. Retorna { content, functionCalls, text, usage, model, finishReason }.
   * `content` é o objeto do modelo como veio (preserva thoughtSignature, exigido pelo Gemini 3 no histórico).
   */
  async generate({ contents, system, tools, responseSchema, temperature = 0.2, thinkingLevel }) {
    if (!this.available) throw new LLMError('GEMINI_API_KEY não configurada');
    const body = { contents, generationConfig: { temperature } };
    if (system) body.systemInstruction = { parts: [{ text: system }] };
    if (tools?.length) {
      body.tools = [{ functionDeclarations: tools }];
      body.toolConfig = { functionCallingConfig: { mode: 'AUTO' } };
    }
    if (responseSchema) {
      body.generationConfig.responseMimeType = 'application/json';
      body.generationConfig.responseSchema = responseSchema;
    }
    if (thinkingLevel) body.generationConfig.thinkingConfig = { thinkingLevel };

    let modelIdx = 0;
    let lastErr;
    for (let attempt = 0; attempt <= this.maxRetries + this.models.length; attempt++) {
      const model = this.models[modelIdx];
      let wait = Math.min(30000, 1000 * 2 ** Math.min(attempt, 5) + Math.random() * 500);
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), this.timeoutMs);
      try {
        const res = await this.fetch(`${API}/${model}:generateContent`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'x-goog-api-key': this.apiKey },
          body: JSON.stringify(body),
          signal: ctrl.signal,
        });
        const data = await res.json().catch(() => ({}));
        if (res.status === 429) {
          const delay = retryDelaySeconds(data);
          if ((delay === null || delay > 20) && modelIdx + 1 < this.models.length) {
            modelIdx += 1;
            this.usage.fallbacks += 1;
            wait = 500;
          } else if (delay !== null) wait = (delay + 1) * 1000;
          throw new LLMError(`429 em ${model}`, { retryable: true, status: 429 });
        }
        if (res.status >= 500) throw new LLMError(`HTTP ${res.status} em ${model}`, { retryable: true, status: res.status });
        if (!res.ok) throw new LLMError(`HTTP ${res.status}: ${JSON.stringify(data).slice(0, 300)}`, { status: res.status });

        const cand = data.candidates?.[0];
        if (!cand?.content) {
          const reason = cand?.finishReason || data.promptFeedback?.blockReason || 'SEM_CONTEUDO';
          throw new LLMError(`resposta vazia (${reason})`, { retryable: reason === 'SEM_CONTEUDO' });
        }
        const parts = cand.content.parts || [];
        const meta = data.usageMetadata || {};
        this.usage.calls += 1;
        this.usage.tokensIn += meta.promptTokenCount || 0;
        this.usage.tokensOut += (meta.candidatesTokenCount || 0) + (meta.thoughtsTokenCount || 0);
        return {
          model,
          content: cand.content,
          finishReason: cand.finishReason,
          functionCalls: parts.filter((p) => p.functionCall).map((p) => p.functionCall),
          text: parts.filter((p) => p.text && !p.thought).map((p) => p.text).join(''),
          usage: { in: meta.promptTokenCount || 0, out: (meta.candidatesTokenCount || 0) + (meta.thoughtsTokenCount || 0) },
        };
      } catch (err) {
        lastErr = err.name === 'AbortError' ? new LLMError(`timeout em ${model}`, { retryable: true }) : err;
        if (lastErr instanceof LLMError && !lastErr.retryable) throw lastErr;
        if (!(lastErr instanceof LLMError) && lastErr.name !== 'TypeError') throw lastErr; // TypeError = falha de rede do fetch
        if (attempt >= this.maxRetries + this.models.length) break;
        await sleep(wait);
      } finally {
        clearTimeout(timer);
      }
    }
    throw new LLMError(`Gemini indisponível após retries: ${lastErr?.message}`);
  }

  /** Saída JSON estruturada, já parseada. */
  async generateJson({ prompt, system, schema, temperature = 0.2, image }) {
    const parts = [{ text: prompt }];
    if (image) parts.push({ inlineData: { mimeType: image.mimeType, data: image.base64 } });
    const out = await this.generate({ contents: [{ role: 'user', parts }], system, responseSchema: schema, temperature });
    try {
      return { data: JSON.parse(out.text), usage: out.usage, model: out.model };
    } catch {
      throw new LLMError(`JSON inválido do modelo: ${out.text.slice(0, 200)}`, { retryable: true });
    }
  }
}
