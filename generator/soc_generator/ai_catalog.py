"""Cadastros gerados por IA (Gemini) com harness de validação.

A IA cria nomes de sellers, operadores e produtos. Nada entra no banco sem
passar pelos validadores abaixo:

  * unicidade (normalizada: sem acento, caixa, espaço ou pontuação)
  * anti-placeholder: "AAA", "BBB", "Loja 1", "Teste", "Exemplo", "XXX", "Lorem"...
  * anti-marca real: não pode citar marketplaces/fabricantes existentes
  * forma: comprimento, capitalização, quantidade de palavras
  * diversidade: nenhum primeiro nome de operador repetido mais de 3 vezes

Itens rejeitados voltam para a IA como "proibidos" na rodada seguinte, até
completar a quantidade pedida (ou estourar o limite de rodadas). O resultado
fica em cache em data/ai_catalog.json — versionado — para que a simulação seja
reprodutível mesmo sem chave de API.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Callable

from .llm import GeminiClient, LLMError
from .rules import ROOT

CACHE_PATH = ROOT / "data" / "ai_catalog.json"
PARTIAL_PATH = ROOT / "data" / "ai_catalog.partial.json"


def audit_list(items: list[str], validator) -> list[str]:
    seen, problems = set(), []
    for i in items:
        k = normalize(i)
        if k in seen:
            problems.append(f"duplicado: {i}")
        seen.add(k)
        problems += validator(i)
    return problems

SYSTEM = (
    "Você gera cadastros FICTÍCIOS e realistas para um simulador de centro de distribuição de e-commerce no Brasil. "
    "Nunca use marcas, empresas ou pessoas reais/famosas. Nunca use placeholders (AAA, BBB, Teste, Exemplo, Loja 1). "
    "Cada item deve ser único e plausível. Responda apenas o JSON pedido."
)

REAL_BRANDS = {
    "shopee", "amazon", "mercado livre", "mercadolivre", "magalu", "magazine luiza", "americanas", "casas bahia",
    "aliexpress", "shein", "temu", "samsung", "apple", "iphone", "lg", "brastemp", "consul", "electrolux", "philco",
    "nike", "adidas", "natura", "boticario", "o boticario", "avon", "sony", "motorola", "xiaomi", "dell", "positivo",
    "multilaser", "mondial", "tramontina", "britania", "walita", "kabum", "netshoes", "renner", "riachuelo",
    "c&a", "zara", "carrefour", "ponto frio", "submarino", "dafiti", "olist", "kwai", "tiktok", "ikea",
    "tok&stok", "tokstok", "midea", "panasonic", "philips", "jbl", "lenovo", "asus", "acer", "nestle", "colgate",
}

PLACEHOLDER_PATTERNS = [
    re.compile(r"\b([a-z])\1{2,}\b", re.I),               # AAA, bbb
    re.compile(r"\b(teste?|test|exemplo|example|sample|placeholder|lorem|ipsum|dummy|fulano|ciclano|beltrano)\b", re.I),
    re.compile(r"\b(x{2,}|tbd|null|none|undefined)\b|\bn/a\b", re.I),
    re.compile(r"^(loja|seller|store|shop|operador|produto|item|nome)\s*\d+$", re.I),
    re.compile(r"\b(seller|operador|produto)\s*[a-z0-9]$", re.I),    # "Seller A", "Produto 3"
    re.compile(r"(.)\1{3,}"),                              # qualquer caractere 4x seguidas
]


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def contains_brand(text: str) -> str | None:
    low = " " + unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower() + " "
    for brand in REAL_BRANDS:
        if re.search(rf"(?<![a-z]){re.escape(brand)}(?![a-z])", low):
            return brand
    return None


def base_issues(value: str, min_len: int, max_len: int) -> list[str]:
    """Problemas comuns a qualquer nome: tamanho, cara de placeholder (AAA, Teste, Loja 1), marca real, só número."""
    issues = []
    v = value.strip()
    if not (min_len <= len(v) <= max_len):
        issues.append(f"comprimento {len(v)} fora de [{min_len},{max_len}]")
    for pat in PLACEHOLDER_PATTERNS:
        if pat.search(v):
            issues.append(f"placeholder ({pat.pattern[:25]}...)")
            break
    brand = contains_brand(v)
    if brand:
        issues.append(f"marca real: {brand}")
    if re.fullmatch(r"[\d\W_]+", v):
        issues.append("sem letras")
    return issues


def validate_seller(name: str) -> list[str]:
    issues = base_issues(name, 4, 40)
    if len(name.split()) > 6:
        issues.append("muitas palavras")
    return issues


def validate_operator(name: str) -> list[str]:
    """Nome de pessoa: 2 a 4 palavras, iniciais maiúsculas (exceto da/de/do), sem dígitos."""
    issues = base_issues(name, 6, 45)
    parts = name.split()
    if not 2 <= len(parts) <= 4:
        issues.append("deve ter nome e sobrenome (2 a 4 palavras)")
    connectors = {"da", "de", "do", "das", "dos", "e"}
    if any(not (p[0].isupper() or p in connectors) for p in parts):
        issues.append("capitalização inválida")
    if any(ch.isdigit() for ch in name):
        issues.append("contém dígitos")
    return issues


def validate_product(name: str) -> list[str]:
    return base_issues(name, 6, 70)


class ValidatedCollector:
    """Acumula itens válidos e únicos, registrando cada rejeição e o motivo."""

    def __init__(self, validator: Callable[[str], list[str]], existing: list[str] | None = None):
        self.validator = validator
        self.items: list[str] = []
        self.keys: set[str] = set()
        self.rejected: list[dict] = []
        for e in existing or []:
            self.keys.add(normalize(e))

    def offer(self, value: str) -> bool:
        """Aceita o nome se for válido e inédito (comparação sem acento e sem pontuação)."""
        value = re.sub(r"\s+", " ", str(value)).strip()
        issues = self.validator(value)
        key = normalize(value)
        if key in self.keys:
            issues.append("duplicado")
        if issues:
            self.rejected.append({"value": value, "issues": issues})
            return False
        self.items.append(value)
        self.keys.add(key)
        return True


def _ask_batch(client: GeminiClient, kind_prompt: str, n: int, avoid: list[str]) -> list[str]:
    avoid_txt = ", ".join(avoid[-150:]) if avoid else "nenhum"
    prompt = (
        f"{kind_prompt}\nGere exatamente {n} itens.\n"
        f"NÃO repita nem crie variações destes já existentes ou proibidos: {avoid_txt}"
    )
    schema = {"type": "ARRAY", "items": {"type": "STRING"}}
    out = client.generate_json(prompt, schema, system=SYSTEM, temperature=1.0)
    return [str(x) for x in out if isinstance(x, (str, int, float))]


def collect(client: GeminiClient, kind_prompt: str, total: int, validator, batch: int = 40, max_rounds: int = 8, extra_check=None):
    """Pede nomes ao modelo em lotes até completar `total`, descartando repetidos e inválidos.

    Cada lote recebe a lista do que já foi aceito para o modelo não repetir. Para depois de
    `max_rounds` mesmo incompleto; quem chama decide se completa com o fallback."""
    col = ValidatedCollector(validator)
    rounds = 0
    while len(col.items) < total and rounds < max_rounds:
        rounds += 1
        need = min(batch, total - len(col.items) + 5)  # pede uma folga para compensar rejeições
        avoid = col.items + [r["value"] for r in col.rejected]
        for value in _ask_batch(client, kind_prompt, need, avoid):
            if len(col.items) >= total:
                break
            if extra_check and (msg := extra_check(value, col.items)):
                col.rejected.append({"value": value, "issues": [msg]})
                continue
            col.offer(value)
    if len(col.items) < total:
        raise LLMError(f"só {len(col.items)}/{total} itens válidos após {rounds} rodadas")
    return col, rounds


def _first_name_limit(value: str, items: list[str]) -> str | None:
    first = value.split()[0].lower() if value.split() else ""
    if sum(1 for i in items if i.split()[0].lower() == first) >= 3:
        return f"primeiro nome '{first}' já usado 3 vezes (diversidade)"
    return None


def generate_catalog(n_sellers: int, n_operators: int, categories: list[str], products_per_category: int = 10,
                     client: GeminiClient | None = None, log=print) -> dict:
    """Monta sellers, operadores e produtos por categoria com o Gemini e salva um checkpoint
    a cada etapa, para uma queda de cota não jogar fora o que já foi gerado."""
    client = client or GeminiClient()
    report: dict = {"model": client.model, "generated_at": datetime.now().isoformat(timespec="seconds"), "stats": {}}
    # checkpoint: se a cota da API estourar no meio, a próxima execução retoma daqui
    part = json.loads(PARTIAL_PATH.read_text(encoding="utf-8")) if PARTIAL_PATH.exists() else {}

    def save_partial():
        PARTIAL_PATH.parent.mkdir(parents=True, exist_ok=True)
        PARTIAL_PATH.write_text(json.dumps(part, ensure_ascii=False, indent=2), encoding="utf-8")

    r1 = r2 = 0
    if len(part.get("sellers", [])) < n_sellers or audit_list(part.get("sellers", []), validate_seller):
        log(f"[ia] gerando {n_sellers} sellers...")
        sellers, r1 = collect(
            client,
            "Nomes de lojas fictícias que vendem em marketplace brasileiro (moda, eletro, casa, beleza, pet, "
            "papelaria, games, esporte, móveis). Misture estilos: nomes próprios ('Ateliê Dona Cida'), "
            "regionais ('Empório Serra Gaúcha'), modernos ('Nuvem Eletrônicos'). Sem números.",
            n_sellers, validate_seller,
        )
        part["sellers"], part["sellers_rejected"] = sellers.items, sellers.rejected
        save_partial()
    if len(part.get("operators", [])) < n_operators or audit_list(part.get("operators", []), validate_operator):
        log(f"[ia] gerando {n_operators} operadores...")
        operators, r2 = collect(
            client,
            "Nomes completos fictícios de pessoas brasileiras (nome + 1 ou 2 sobrenomes), com diversidade regional, "
            "de gênero e de origem (nordestinos, sulistas, ascendência italiana, japonesa, africana, indígena, árabe).",
            n_operators, validate_operator, extra_check=_first_name_limit,
        )
        part["operators"], part["operators_rejected"] = operators.items, operators.rejected
        save_partial()
    products: dict[str, list[str]] = part.setdefault("products", {})
    product_rejections = 0
    all_products: list[str] = [p for ps in products.values() for p in ps]
    for cat_name in categories:
        if len(products.get(cat_name, [])) >= products_per_category:
            continue
        log(f"[ia] gerando produtos de '{cat_name}'...")
        col, _ = collect(
            client,
            f"Títulos curtos de anúncios de produtos GENÉRICOS (sem marca) da categoria '{cat_name}', "
            "como aparecem num marketplace brasileiro, com atributo concreto (tamanho, capacidade, material, cor). "
            "Ex. de formato: 'Jogo de 6 taças de vidro 300 ml'.",
            products_per_category, validate_product, batch=products_per_category + 4,
            extra_check=lambda v, items: "duplicado entre categorias" if normalize(v) in {normalize(p) for p in all_products} else None,
        )
        products[cat_name] = col.items
        all_products.extend(col.items)
        product_rejections += len(col.rejected)
        save_partial()

    report["sellers"] = part["sellers"][:n_sellers]
    report["operators"] = part["operators"][:n_operators]
    report["products"] = {c: products[c] for c in categories}
    report["stats"] = {
        "sellers_rejected": part.get("sellers_rejected", []),
        "operators_rejected": part.get("operators_rejected", []),
        "product_rejections": product_rejections,
        "rounds": {"sellers": r1, "operators": r2},
        "usage": client.usage,
    }
    return report


def audit_catalog(cat: dict) -> list[str]:
    """Reaudita o cache inteiro (também roda nos testes/CI)."""
    problems = []
    for label, items, validator in (
        ("seller", cat["sellers"], validate_seller),
        ("operador", cat["operators"], validate_operator),
        ("produto", [p for ps in cat["products"].values() for p in ps], validate_product),
    ):
        counts = Counter(normalize(i) for i in items)
        problems += [f"{label} duplicado: {k}" for k, c in counts.items() if c > 1]
        for i in items:
            problems += [f"{label} '{i}': {msg}" for msg in validator(i)]
    firsts = Counter(o.split()[0].lower() for o in cat["operators"])
    problems += [f"primeiro nome '{k}' aparece {c}x" for k, c in firsts.items() if c > 3]
    return problems


def load_or_create(n_sellers: int, n_operators: int, categories: list[str], refresh: bool = False, log=print) -> dict | None:
    """Usa o catálogo em cache se passar na auditoria; senão tenta gerar. Sem chave ou sem cota,
    devolve None e o simulador cai no catálogo determinístico."""
    if CACHE_PATH.exists() and not refresh:
        cat = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        enough = (
            len(cat.get("sellers", [])) >= n_sellers
            and len(cat.get("operators", [])) >= n_operators
            and all(c in cat.get("products", {}) for c in categories)
        )
        if enough and not audit_catalog(cat):
            return cat
        log("[ia] cache incompleto ou reprovado na auditoria; regenerando")
    client = GeminiClient()
    if not client.available:
        log("[ia] sem GEMINI_API_KEY: usando cadastro determinístico local")
        return None
    cat = generate_catalog(n_sellers, n_operators, categories, client=client, log=log)
    problems = audit_catalog(cat)
    if problems:
        raise LLMError("catálogo da IA reprovado na auditoria final: " + "; ".join(problems[:10]))
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
    PARTIAL_PATH.unlink(missing_ok=True)
    log(f"[ia] catálogo salvo em {CACHE_PATH} (uso: {cat['stats']['usage']})")
    return cat
