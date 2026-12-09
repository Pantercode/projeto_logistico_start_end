"""Catálogos fictícios: sellers, rotas, operadores, categorias e perfis de volume."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta

# ---------------------------------------------------------------------------
# Perfil de chegada (first mile chega concentrado à noite: coletas do dia)
# Peso relativo por hora do dia 0..23
# ---------------------------------------------------------------------------
HOURLY_ARRIVAL_WEIGHTS = [
    9, 8, 6, 4, 3, 2,      # 00-05  (T3: carretas da coleta ainda descarregando)
    2, 3, 4, 5, 5, 5,      # 06-11  (T1)
    5, 5, 5, 5, 6, 7,      # 12-17  (T1/T2)
    9, 11, 12, 12, 11, 10, # 18-23  (T2/T3: pico do first mile)
]

# Multiplicadores de campanha (datas promocionais genéricas do e-commerce)
CAMPAIGN_MULTIPLIERS = {
    (11, 11): 1.9,
    (11, 27): 1.8,  # Black Friday 2026
    (11, 28): 1.6,
    (11, 29): 1.4,
    (11, 30): 1.5,  # Cyber Monday
    (12, 12): 2.0,
}

WEEKDAY_MULTIPLIERS = [1.15, 1.05, 1.0, 1.0, 0.95, 0.8, 0.7]  # seg..dom

SIZE_MIX = {"PP": 0.34, "P": 0.30, "M": 0.20, "G": 0.11, "BULK": 0.05}

# faixas (peso_kg, lado_max_cm) usadas para sortear dimensões coerentes com a classe
SIZE_PROFILES = {
    "PP": {"weight": (0.05, 0.5), "sides": [(12, 25), (8, 18), (1, 8)]},
    "P": {"weight": (0.3, 2.0), "sides": [(20, 38), (12, 30), (5, 22)]},
    "M": {"weight": (1.5, 9.5), "sides": [(35, 68), (25, 50), (15, 40)]},
    "G": {"weight": (6.0, 29.0), "sides": [(60, 115), (40, 80), (30, 55)]},
    "BULK": {"weight": (28.0, 95.0), "sides": [(110, 190), (55, 90), (50, 80)]},
}

CATEGORIES = {
    "PP": [("Acessórios de celular", 0.10), ("Cosméticos", 0.35), ("Bijuterias", 0.05), ("Papelaria", 0.0)],
    "P": [("Roupas", 0.0), ("Perfumes", 0.6), ("Fones de ouvido", 0.2), ("Livros", 0.0), ("Suplementos", 0.15)],
    "M": [("Eletroportáteis", 0.4), ("Calçados", 0.0), ("Utensílios de cozinha (vidro)", 0.9), ("Brinquedos", 0.1)],
    "G": [("Micro-ondas", 0.7), ("Cadeira gamer", 0.15), ("Monitores", 0.95), ("Ventiladores", 0.3)],
    "BULK": [("Geladeira", 0.6), ("Smart TV 65\"", 0.95), ("Máquina de lavar", 0.5), ("Guarda-roupa (MDF)", 0.3), ("Sofá", 0.1)],
}
FRAGILE_THRESHOLD = 0.5  # categorias com peso de fragilidade >= 0.5 marcam is_fragile

DECLARED_VALUE = {"PP": (15, 120), "P": (30, 400), "M": (60, 900), "G": (150, 2500), "BULK": (900, 7500)}

STATES = ["SP", "SP", "SP", "MG", "PR", "SC", "RJ", "GO", "BA", "PE", "RS"]
# usados só no modo sem IA (fallback determinístico, sempre sem repetição)
SELLER_PREFIX = ["Empório", "Ateliê", "Casa", "Armazém", "Bazar", "Vila", "Recanto", "Oficina", "Estação", "Cantinho", "Galeria", "Ponto"]
SELLER_SUFFIX = ["Serra Azul", "Ipê Amarelo", "Rio Claro", "Bem-te-vi", "Aroeira", "Mandacaru", "Jatobá", "Maré Alta",
                 "Sol Nascente", "Pé de Serra", "Lua Cheia", "Vale Verde", "Cerrado", "Jabuticaba", "Pitanga"]

ROUTES = [
    # route_id, nome, hub destino, doca, horário de saída, veículo
    ("RT-01", "SP Capital Zona Sul", "LM-SP-SUL", "D01", "05:00", "TRUCK_3_4"),
    ("RT-02", "SP Capital Zona Leste", "LM-SP-LESTE", "D02", "05:30", "TRUCK_3_4"),
    ("RT-03", "SP Capital Zona Norte", "LM-SP-NORTE", "D03", "06:00", "TRUCK_3_4"),
    ("RT-04", "Grande SP Oeste", "LM-OSASCO", "D04", "06:30", "VAN"),
    ("RT-05", "ABC Paulista", "LM-SANTO-ANDRE", "D05", "07:00", "VAN"),
    ("RT-06", "Campinas", "HUB-CAMPINAS", "D06", "10:00", "TOCO"),
    ("RT-07", "Vale do Paraíba", "HUB-SJC", "D07", "12:00", "TRUCK_3_4"),
    ("RT-08", "Baixada Santista", "LM-SANTOS", "D08", "14:00", "VAN"),
    ("RT-09", "Interior SP Ribeirão", "HUB-RIBEIRAO", "D09", "18:00", "TRUCK_3_4"),
    ("RT-10", "Minas Gerais", "HUB-BH", "D10", "20:00", "TOCO"),
    ("RT-11", "Paraná / SC", "HUB-CURITIBA", "D11", "21:00", "TRUCK_3_4"),
    ("RT-12", "Rio de Janeiro", "HUB-RJ", "D12", "22:00", "TOCO"),
    ("RT-13", "Nordeste (transferência)", "HUB-RECIFE", "D13", "23:00", "CARRETA"),
    ("RT-14", "Centro-Oeste", "HUB-GOIANIA", "D14", "16:00", "TOCO"),
]
ROUTE_WEIGHTS = [11, 10, 9, 7, 7, 9, 6, 5, 7, 8, 7, 8, 3, 3]

FIRST_NAMES = [
    "Ana", "Bruno", "Carla", "Diego", "Eduarda", "Felipe", "Gabriela", "Henrique", "Isabela", "João",
    "Karina", "Lucas", "Mariana", "Nicolas", "Olívia", "Paulo", "Queila", "Rafael", "Sabrina", "Thiago",
    "Ursula", "Vinícius", "Wesley", "Ximena", "Yasmin", "Zeca", "Aline", "Caio", "Débora", "Enzo",
    "Francisca", "Raimundo", "Jussara", "Tainá", "Kenji", "Akemi", "Samir", "Layla", "Benedito", "Conceição",
    "Iara", "Moacir", "Giovana", "Lorenzo", "Adaeze", "Jurema", "Severino", "Marisa", "Otávio", "Rosângela",
]
LAST_NAMES = ["Silva", "Souza", "Oliveira", "Santos", "Lima", "Pereira", "Costa", "Rocha", "Alves", "Gomes", "Ribeiro",
              "Martins", "Nakamura", "Haddad", "Bianchi", "Nascimento", "Cavalcanti", "Guarani", "Moraes", "Tavares"]

# Headcount por turno e papel. T3 roda mais enxuto e com mais novatos.
HEADCOUNT = {
    "T1": {"INBOUND": 8, "INDUCAO": 10, "TRIAGEM": 12, "OUTBOUND": 10, "EHA": 3, "LIDER": 2},
    "T2": {"INBOUND": 8, "INDUCAO": 9, "TRIAGEM": 11, "OUTBOUND": 9, "EHA": 3, "LIDER": 2},
    "T3": {"INBOUND": 7, "INDUCAO": 6, "TRIAGEM": 7, "OUTBOUND": 6, "EHA": 1, "LIDER": 1},
}

# Capacidade efetiva de indução (pacotes/hora) por turno — gargalo do processo
INDUCTION_CAPACITY = {"T1": 420, "T2": 445, "T3": 255}
BULK_CAPACITY = {"T1": 22, "T2": 20, "T3": 11}   # ~424/dia para ~235 BULK/dia (pico de campanha ~2x)

# Taxas de erro / avaria por turno (o turno da noite é mais arriscado)
MISSORT_RATE = {"T1": 0.007, "T2": 0.009, "T3": 0.024}
CONVEYOR_DAMAGE_RATE = {"PP": 0.0004, "P": 0.0012, "M": 0.0024, "G": 0.005, "BULK": 0.0}
SHIFT_DAMAGE_FACTOR = {"T1": 0.9, "T2": 1.0, "T3": 1.5}
DOCK_DAMAGE_RATE = {"PP": 0.0002, "P": 0.0004, "M": 0.0012, "G": 0.0025, "BULK": 0.012}
FIRST_MILE_DAMAGE_RATE = 0.0018
LABEL_ISSUE_RATE = 0.003
WEIGHT_DIVERGENCE_RATE = 0.0025
LOST_RATE = 0.0003
SELLER_PACKAGING_BASE = 0.07  # multiplicado por (1 - packaging_score) * fragilidade


# ---------------------------------------------------------------------------
# Pátio / inbound
# ---------------------------------------------------------------------------
LH_ORIGINS = [("LH_FMH", "FMH Cajamar"), ("LH_FMH", "FMH Guarulhos"), ("LH_FMH", "FMH Barueri"),
              ("LH_INTERSOC", "SOC Contagem (MG)"), ("LH_INTERSOC", "SOC São José dos Pinhais (PR)")]
FM_ORIGINS = [f"PUDO {b}" for b in ("Mooca", "Pinheiros", "Santana", "Tatuapé", "Vila Mariana", "Lapa", "Santo Amaro",
                                    "Osasco Centro", "São Bernardo", "Guarulhos Centro", "Jundiaí", "Campinas Taquaral")]
LH_SHARE = 0.55                 # fração do volume que chega em carretas LH
LH_TRUCK_SIZE = (350, 1100)     # pacotes por carreta
FM_TRUCK_SIZE = (40, 160)       # pacotes por van
LH_WAIT_MIN = (10, 85)         # espera no pátio (min) em hora normal
FM_WAIT_MIN = (5, 35)
LH_UNLOAD_MIN = (60, 150)
FM_UNLOAD_MIN = (10, 30)
PEAK_YARD_HOURS = set(range(18, 24)) | {0, 1, 2}

# seller declara o tamanho: acerta na maioria, mas tende a subdeclarar
SELLER_DECLARED_ACCURACY = 0.86

# ---------------------------------------------------------------------------
# Pessoas
# ---------------------------------------------------------------------------
PRESENCE_MEAN = {"T1": 0.955, "T2": 0.945, "T3": 0.915}
DAILY_WORKER_SHARE = {"normal": (0.04, 0.10), "campaign": (0.30, 0.55)}
TERMINATION_RATE = {"T1": 0.0012, "T2": 0.0015, "T3": 0.0035}   # por HC por dia
DAILY_WORKER_EFFICIENCY = 0.7   # diarista produz ~70% de um fixo treinado
DAILY_WORKER_DAMAGE_FACTOR = 1.5

# ---------------------------------------------------------------------------
# Expedição / destino
# ---------------------------------------------------------------------------
CHERRY_PICK_RATE = {"T1": 0.008, "T2": 0.011, "T3": 0.035}   # quebra de FIFO (pega o volume "fácil" e novo)
MISSCAN_RATE = {"T1": 0.0018, "T2": 0.0022, "T3": 0.0055}     # sai sem bipe lh_transporting
UNDETECTED_MISSORT_SHARE = 0.13                              # missort que escapa e vira misroute
LMH_TRANSIT_HOURS = (1.0, 9.0)
VEHICLE_SLACK = (1.0, 1.06)                                  # folga de planejamento de frota

# ---------------------------------------------------------------------------
# Segurança
# ---------------------------------------------------------------------------
RITUALS = ["DSSMA", "GINASTICA_LABORAL", "OPA", "SAFETY_WALK"]
RITUAL_DONE_PROB = {"T1": 0.98, "T2": 0.965, "T3": 0.9}
RITUAL_CAMPAIGN_PENALTY = 0.12
INCIDENT_BASE_RATE = 0.12       # ocorrências por turno com SPI 100%
INCIDENT_AREAS = ["Doca inbound", "Indução", "Sorter", "Esteira G", "Linha Bulk", "Staging", "Doca outbound", "Pátio"]
INCIDENT_TEXTS = {
    "QUASE_ACIDENTE": ["Empilhadeira passou próxima a pedestre fora da faixa", "Volume G caiu da gaiola sem atingir ninguém",
                       "Piso molhado próximo à doca sem sinalização"],
    "SEM_AFASTAMENTO": ["Corte superficial na mão ao manusear fita de arquear", "Torção leve no punho ao levantar volume G",
                        "Batida do joelho em palete no staging"],
    "COM_AFASTAMENTO": ["Pé prensado por paleteira na movimentação de Bulk", "Queda de mesma altura na rampa do sorter",
                        "Lesão lombar ao descarregar geladeira sem ajuda mecânica"],
}

N_SELLERS = 120


def is_campaign(d: date) -> bool:
    return CAMPAIGN_MULTIPLIERS.get((d.month, d.day), 1.0) > 1.0


def operator_count() -> int:
    return sum(sum(r.values()) for r in HEADCOUNT.values())


def all_categories() -> list[str]:
    return [c for cats in CATEGORIES.values() for c, _ in cats]


def fallback_seller_names(rng: random.Random, n: int) -> list[str]:
    combos = [f"{p} {s}" for p in SELLER_PREFIX for s in SELLER_SUFFIX]
    if n > len(combos):
        raise ValueError("fallback não tem combinações suficientes para sellers únicos")
    return rng.sample(combos, n)


def fallback_operator_names(rng: random.Random, n: int) -> list[str]:
    """Nomes de operadores sem IA, limitando cada primeiro nome a 3 repetições."""
    combos = [f"{f} {l}" for f in FIRST_NAMES for l in LAST_NAMES]
    rng.shuffle(combos)
    out, firsts = [], {}
    for c in combos:
        f = c.split()[0]
        if firsts.get(f, 0) >= 3:
            continue
        firsts[f] = firsts.get(f, 0) + 1
        out.append(c)
        if len(out) == n:
            return out
    raise ValueError("fallback não tem combinações suficientes para operadores únicos")


def build_sellers(rng: random.Random, n: int = N_SELLERS, names: list[str] | None = None) -> list[tuple]:
    """Sellers com UF, porte e score de embalagem. O score define a chance de avaria por embalagem."""
    names = list(names[:n]) if names else fallback_seller_names(rng, n)
    sellers = []
    for i, name in enumerate(names, start=1):
        tier = rng.choices(["BRONZE", "PRATA", "OURO", "OFICIAL"], weights=[45, 30, 18, 7])[0]
        base = {"BRONZE": 0.78, "PRATA": 0.86, "OURO": 0.93, "OFICIAL": 0.97}[tier]
        score = round(min(0.995, max(0.4, rng.gauss(base, 0.06))), 3)
        sellers.append((f"SL-{i:04d}", name, rng.choice(STATES), tier, score))
    return sellers


def build_operators(rng: random.Random, today: date, names: list[str] | None = None) -> list[tuple]:
    """Operadores por turno e função conforme HEADCOUNT, com data de admissão (T3 tem mais novatos)."""
    total = operator_count()
    pool = list(names[:total]) if names else fallback_operator_names(rng, total)
    operators = []
    idx = 1
    for shift, roles in HEADCOUNT.items():
        for role, count in roles.items():
            for _ in range(count):
                # T3 tem mais contratações recentes (rotatividade maior)
                max_days = 240 if shift == "T3" else 900
                hired = today - timedelta(days=rng.randint(15, max_days))
                name = pool[idx - 1]
                operators.append((f"OP-{idx:04d}", name, shift, role, hired.isoformat()))
                idx += 1
    return operators


def day_volume(base_per_day: int, d: date) -> int:
    mult = CAMPAIGN_MULTIPLIERS.get((d.month, d.day), 1.0) * WEEKDAY_MULTIPLIERS[d.weekday()]
    return int(base_per_day * mult)


FALLBACK_ATTRS = ["preto", "branco", "cinza", "azul-marinho", "inox", "bivolt", "tamanho médio", "kit com 2", "edição compacta", "linha premium"]


def fallback_products(category: str) -> list[str]:
    return [f"{category} {a}" for a in FALLBACK_ATTRS]


def hour_start(d: date, h: int) -> datetime:
    return datetime(d.year, d.month, d.day, h)
