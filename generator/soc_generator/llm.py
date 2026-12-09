"""Cliente mínimo e robusto da API REST do Gemini (sem SDK, só `requests`).

- Saída estruturada via responseSchema (JSON garantido pelo modelo)
- Retry com backoff exponencial + jitter em 429/5xx/timeouts
- Contabiliza tokens para auditoria
"""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .rules import ROOT

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def load_env(path: Path = ROOT / ".env") -> None:
    """Carrega .env sem dependência externa (não sobrescreve variáveis já definidas)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


class LLMError(RuntimeError):
    pass


@dataclass
class GeminiClient:
    """Cliente REST mínimo do Gemini: retry com backoff, respeita o retryDelay do 429 e troca de modelo
    quando o principal está sem cota."""
    api_key: str | None = None
    model: str | None = None
    timeout_s: float = 90
    max_retries: int = 5
    fallback_models: tuple = ("gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite")
    usage: dict = field(default_factory=lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0})

    def __post_init__(self):
        load_env()
        self.api_key = self.api_key or os.environ.get("GEMINI_API_KEY")
        self.model = self.model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def generate_json(self, prompt: str, schema: dict, system: str | None = None, temperature: float = 0.9):
        """Gera e faz o parse de JSON. Erro de parse conta como falha e entra no retry."""
        if not self.available:
            raise LLMError("GEMINI_API_KEY não configurada")
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}

        last_err: Exception | None = None
        models = [self.model] + [m for m in self.fallback_models if m != self.model]
        model_idx = 0
        for attempt in range(self.max_retries + len(models)):
            wait = min(30, (2**min(attempt, 5)) + random.random())
            try:
                model = models[model_idx]
                resp = requests.post(
                    API_URL.format(model=model),
                    headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                    json=body,
                    timeout=self.timeout_s,
                )
                if resp.status_code == 429:
                    # cota estourada: usa o retryDelay da API; se for longo, cai para o próximo modelo
                    delay = _retry_delay(resp)
                    if (delay is None or delay > 20) and model_idx + 1 < len(models):
                        model_idx += 1
                        self.usage.setdefault("fallbacks", []).append(models[model_idx])
                        wait = 1
                    elif delay is not None:
                        wait = min(65, delay + 1)
                    raise LLMError(f"HTTP 429 em {model}: {resp.text[:160]}")
                if resp.status_code in (500, 502, 503, 504):
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                if resp.status_code != 200:
                    # erro de requisição: não adianta repetir
                    raise LLMError(f"HTTP {resp.status_code} (não recuperável): {resp.text[:300]}")
                data = resp.json()
                meta = data.get("usageMetadata", {})
                self.usage["calls"] += 1
                self.usage["tokens_in"] += meta.get("promptTokenCount", 0)
                self.usage["tokens_out"] += meta.get("candidatesTokenCount", 0)
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                return json.loads(text)
            except (requests.RequestException, LLMError, KeyError, json.JSONDecodeError) as err:
                last_err = err
                if isinstance(err, LLMError) and "não recuperável" in str(err):
                    break
                time.sleep(wait)
        raise LLMError(f"Gemini falhou após várias tentativas (modelos {models}): {last_err}")


def _retry_delay(resp) -> float | None:
    """Extrai o RetryInfo.retryDelay ('37s') da resposta 429 do Gemini."""
    try:
        for d in resp.json()["error"].get("details", []):
            if d.get("@type", "").endswith("RetryInfo"):
                return float(str(d.get("retryDelay", "0s")).rstrip("s"))
    except Exception:  # noqa: BLE001
        return None
    return None
