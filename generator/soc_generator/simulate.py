"""Simulação de um centro de triagem (SOC) com filas por hora.

Fluxo simulado por pacote:
    PÁTIO: veículo faz check-in na portaria (carreta LH ou van FM/PUDO), espera doca, descarrega
    INBOUND (bipe received + conferência)
      -> exceções de first mile / embalagem do seller / divergência de peso -> EHA
    FILA DE INDUÇÃO (capacidade = HC presente + diaristas; BULK tem fila manual própria)
      -> quebra de FIFO: no aperto, o operador pega o volume novo/fácil
    INDUÇÃO na esteira da classe (Sorter PP/P, Esteira M, Esteira G, Linha Bulk)
      -> etiqueta ilegível / avaria de esteira / extravio / violação -> EHA
    TRIAGEM = bipe "packed" (volume consolidado na TO/gaiola da rota)
      -> missort -> retriagem, EHA, ou (se ninguém percebe) misroute para outro hub
    OUTBOUND: handover (carregamento) na doca da rota e bipe lh_transporting na partida (CPT)
      -> avaria de doca -> EHA
      -> mis-scan: sai sem bipe e vira "fantasma digital" até o LMH confirmar
    LMH: recebimento no destino (confirma misroute e mis-scan)

Também simula, por data do turno, o quadro de pessoal (HC fixo, aptos, presentes,
diaristas, desligamentos), os rituais de segurança (SPI) e as ocorrências (LTIR).

Tudo que acontece depois de `now` é descartado: o banco é o retrato do CD "agora".
"""

from __future__ import annotations

import heapq
import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import catalog as cat
from . import exceptions as exc
from .rules import SIZE_ORDER, Dimensions, classify_size, conveyor_for, load_rules, next_departure, promised_dispatch, shift_of

STATUS_BY_EVENT = {
    "INBOUND_RECEBIDO": ("RECEBIDO", "DOCA_INBOUND"),
    "INDUZIDO_ESTEIRA": ("INDUZIDO", None),
    "TRIADO": ("TRIADO", None),
    "MISSORT_DETECTADO": ("TRIADO", None),
    "RETRIADO": ("TRIADO", None),
    "AVARIA_REPORTADA": ("EM_EHA", "EHA"),
    "EHA_ENTRADA": ("EM_EHA", "EHA"),
    "EHA_SAIDA": ("RECEBIDO", "EHA"),
    "OUTBOUND_CARREGADO": ("TRIADO", None),
    "EXPEDIDO": ("EXPEDIDO", None),
    "DEVOLVIDO_SELLER": ("DEVOLVIDO", "EHA"),
    "DESCARTADO": ("DESCARTADO", "EHA"),
}

BACK_TO_FLOW = {"REEMBALAR_E_SEGUIR", "REETIQUETAR", "RETRIAR"}


def shift_date_of(ts: datetime) -> date:
    """Data operacional (cutoff date): o T3 que começa às 22h pertence ao dia em que começou."""
    return (ts - timedelta(hours=6)).date()


@dataclass
class SimConfig:
    """Parâmetros de uma simulação: janela, volume base, seed e o 'agora' onde o retrato é cortado."""
    start: date
    days: int
    base_per_day: int
    seed: int
    now: datetime
    ai_catalog: dict | None = None


@dataclass
class Package:
    """Estado de um pacote durante a simulação (o que vai para a tabela packages no fim)."""
    package_id: str
    tracking_code: str
    seller_id: str
    route_id: str
    size_class: str
    seller_declared_size: str
    dims: Dimensions
    declared_value: float
    category: str
    product_name: str
    is_fragile: bool
    received_at: datetime
    arrived_at: datetime
    inbound_truck_id: str
    promised_dispatch_at: datetime
    seller_score: float
    reentries: int = 0

    @property
    def volume_m3(self) -> float:
        return self.dims.length_cm * self.dims.width_cm * self.dims.height_cm / 1_000_000


@dataclass
class SimResult:
    """Tudo o que a simulação produz, já como tuplas prontas para o INSERT."""
    sellers: list = field(default_factory=list)
    routes: list = field(default_factory=list)
    operators: list = field(default_factory=list)
    conveyors: list = field(default_factory=list)
    packages: list = field(default_factory=list)
    events: list = field(default_factory=list)
    eha_cases: list = field(default_factory=list)
    ground_truth: list = field(default_factory=list)
    trips: list = field(default_factory=list)
    trip_packages: list = field(default_factory=list)
    inbound_trucks: list = field(default_factory=list)
    lmh_receipts: list = field(default_factory=list)
    workforce: list = field(default_factory=list)
    safety_rituals: list = field(default_factory=list)
    safety_incidents: list = field(default_factory=list)


class Simulator:
    """Simulação por eventos, minuto a minuto, do SOC: pátio, indução, esteiras, EHA, docas e LMH."""
    def __init__(self, cfg: SimConfig):
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.rules = load_rules()
        self.now = cfg.now
        self.events: list[tuple] = []
        self.eha: list[dict] = []
        self.truth: list[tuple] = []
        self.trucks: list[tuple] = []
        self.trip_delay: dict[tuple[str, datetime], timedelta] = {}
        self.trip_slack: dict[tuple[str, datetime], float] = {}
        # (route, partida) -> [(package_id, carregado_em, m3, kg)]
        self.trip_loads: dict[tuple[str, datetime], list[tuple]] = defaultdict(list)
        self.lmh: list[tuple] = []
        self.case_seq = 0

        ai = cfg.ai_catalog or {}
        self.sellers = cat.build_sellers(self.rng, names=ai.get("sellers"))
        self.products = {c: (ai.get("products", {}).get(c) or cat.fallback_products(c)) for c in cat.all_categories()}
        # poucos sellers concentram muito volume (cauda longa realista)
        self.seller_weights = [1 / (i + 1) ** 0.8 for i in range(len(self.sellers))]
        self.routes = {r[0]: r for r in cat.ROUTES}
        self.operators = cat.build_operators(self.rng, cfg.now.date(), names=ai.get("operators"))
        self.ops_by: dict[tuple[str, str], list[str]] = defaultdict(list)
        for op in self.operators:
            self.ops_by[(op[2], op[3])].append(op[0])
        self.workforce = self.build_workforce()

    # ------------------------------------------------------------------ utils
    def op(self, ts: datetime, role: str) -> str:
        return self.rng.choice(self.ops_by[(shift_of(ts), role)])

    def emit(self, pkg: Package, etype: str, ts: datetime, station: str, conveyor: str | None, role: str | None, notes: str | None = None):
        operator = self.op(ts, role) if role else None
        self.events.append((pkg.package_id, etype, station, conveyor, operator, shift_of(ts), ts, notes))

    def minutes(self, lo: float, hi: float) -> timedelta:
        return timedelta(minutes=self.rng.uniform(lo, hi))

    # -------------------------------------------------------------- workforce
    def build_workforce(self) -> dict[tuple[date, str], dict]:
        """HC por data do turno. A capacidade de indução escala com quem está de fato no chão."""
        wf = {}
        rng = self.rng
        nominal = {s: sum(r.values()) for s, r in cat.HEADCOUNT.items()}
        for i in range(-1, self.cfg.days + 2):
            d = self.cfg.start + timedelta(days=i)
            campaign = cat.is_campaign(d) or cat.is_campaign(d + timedelta(days=1))
            for shift in ("T1", "T2", "T3"):
                fixed = nominal[shift] + rng.randint(-2, 1)
                away = rng.randint(0, 3)  # férias, afastamento
                aptos = fixed - away
                pres_mean = cat.PRESENCE_MEAN[shift] - (0.02 if d.weekday() == 0 else 0)
                present = min(aptos, int(round(aptos * min(0.995, rng.gauss(pres_mean, 0.018)))))
                lo, hi = cat.DAILY_WORKER_SHARE["campaign" if campaign else "normal"]
                daily = int(round(fixed * rng.uniform(lo, hi)))
                terms = sum(1 for _ in range(fixed) if rng.random() < cat.TERMINATION_RATE[shift])
                effective = present + daily * cat.DAILY_WORKER_EFFICIENCY
                wf[(d, shift)] = {
                    "fixed": fixed, "aptos": aptos, "present": present, "daily": daily, "terms": terms,
                    "cap_factor": effective / nominal[shift],
                    "dw_share": daily / max(1, present + daily),
                }
        return wf

    def wf_at(self, ts: datetime) -> dict:
        return self.workforce[(shift_date_of(ts), shift_of(ts))]

    # --------------------------------------------------------------- arrivals
    def build_arrivals(self) -> list[Package]:
        """Gera os veículos que chegam por hora e os pacotes de cada veículo."""
        pkgs: list[Package] = []
        total_w = sum(cat.HOURLY_ARRIVAL_WEIGHTS)
        sizes, size_w = zip(*cat.SIZE_MIX.items())
        seq = truck_seq = 0
        rng = self.rng
        for day_offset in range(self.cfg.days):
            d = self.cfg.start + timedelta(days=day_offset)
            vol = cat.day_volume(self.cfg.base_per_day, d)
            for h, w in enumerate(cat.HOURLY_ARRIVAL_WEIGHTS):
                expected = vol * w / total_w
                remaining = max(0, int(round(rng.gauss(expected, math.sqrt(expected)))))
                peak = h in cat.PEAK_YARD_HOURS
                while remaining > 0:
                    lh = rng.random() < cat.LH_SHARE
                    size_range = cat.LH_TRUCK_SIZE if lh else cat.FM_TRUCK_SIZE
                    n = min(remaining, rng.randint(*size_range))
                    remaining -= n
                    truck_seq += 1
                    checkin = cat.hour_start(d, h) + timedelta(seconds=rng.randint(0, 3599))
                    wait_rng = cat.LH_WAIT_MIN if lh else cat.FM_WAIT_MIN
                    wait = rng.uniform(*wait_rng) * (1.6 if peak else 1.0)
                    dock_start = checkin + timedelta(minutes=wait)
                    unload = rng.uniform(*(cat.LH_UNLOAD_MIN if lh else cat.FM_UNLOAD_MIN)) * (0.5 + n / size_range[1])
                    unload_end = dock_start + timedelta(minutes=unload)
                    if lh:
                        origin_type, origin = rng.choice(cat.LH_ORIGINS)
                        vtype = "CARRETA"
                    else:
                        origin_type, origin, vtype = "FM_PUDO", rng.choice(cat.FM_ORIGINS), "VAN"
                    truck_id = f"TRK-{checkin:%y%m%d}-{truck_seq:05d}"
                    self.trucks.append([truck_id, origin_type, origin, vtype, checkin, dock_start, unload_end, n])
                    for _ in range(n):
                        seq += 1
                        received = dock_start + timedelta(seconds=rng.uniform(30, max(60, (unload_end - dock_start).total_seconds())))
                        pkgs.append(self.new_package(seq, received, checkin, truck_id, sizes, size_w))
        pkgs.sort(key=lambda p: p.received_at)
        return pkgs

    def new_package(self, seq: int, received: datetime, arrived: datetime, truck_id: str, sizes, size_w) -> Package:
        """Cria um pacote: produto do catálogo, medidas coerentes com a categoria, tamanho medido e o
        declarado pelo seller (que erra para menos com alguma frequência)."""
        rng = self.rng
        drawn = rng.choices(sizes, weights=size_w)[0]
        prof = cat.SIZE_PROFILES[drawn]
        sides = sorted((round(rng.uniform(*r), 1) for r in prof["sides"]), reverse=True)
        dims = Dimensions(round(rng.uniform(*prof["weight"]), 2), *sides)
        size = classify_size(dims)  # a classe real vem das medidas, como na cubadora do CD
        declared = size
        if rng.random() > cat.SELLER_DECLARED_ACCURACY:
            idx = SIZE_ORDER.index(size)
            shift = -1 if rng.random() < 0.75 else 1   # seller tende a subdeclarar
            declared = SIZE_ORDER[min(len(SIZE_ORDER) - 1, max(0, idx + shift))]
        category, frag = rng.choice(cat.CATEGORIES[drawn])
        seller = rng.choices(self.sellers, weights=self.seller_weights)[0]
        route_id = rng.choices(list(self.routes), weights=cat.ROUTE_WEIGHTS)[0]
        cutoff = self.routes[route_id][4]
        return Package(
            package_id=f"SIM-{seq:07d}",
            tracking_code=f"BR{received:%y%m%d}{seq:07d}{rng.choice('ABCDEFGHJKLMNPQRSTUVWXYZ')}",
            seller_id=seller[0],
            route_id=route_id,
            size_class=size,
            seller_declared_size=declared,
            dims=dims,
            declared_value=round(rng.uniform(*cat.DECLARED_VALUE[drawn]), 2),
            category=category,
            product_name=rng.choice(self.products[category]),
            is_fragile=frag >= cat.FRAGILE_THRESHOLD,
            received_at=received,
            arrived_at=arrived,
            inbound_truck_id=truck_id,
            promised_dispatch_at=promised_dispatch(received, cutoff),
            seller_score=seller[4],
        )

    # -------------------------------------------------------------------- EHA
    def open_case(self, pkg: Package, opened: datetime, case: exc.ExceptionCase, opener_role: str = "EHA") -> datetime | None:
        """Abre caso de EHA, sorteia o tempo de tratativa e devolve quando o pacote volta ao fluxo."""
        self.case_seq += 1
        case_id = f"EHA-{opened:%y%m%d}-{self.case_seq:05d}"
        self.emit(pkg, "AVARIA_REPORTADA" if case.reason == "AVARIA" else "EHA_ENTRADA", opened, "EHA", None, opener_role, case.reason)
        if case.reason == "AVARIA":
            self.emit(pkg, "EHA_ENTRADA", opened + self.minutes(3, 20), "EHA", None, "EHA")

        # EHA do T3 tem 1 pessoa: tratativas abertas à noite demoram muito mais
        mean_h = {"T1": 2.5, "T2": 3.0, "T3": 7.5}[shift_of(opened)]
        if case.resolution == "AGUARDANDO_ANALISE":
            mean_h *= 6
        closed = opened + timedelta(hours=self.rng.lognormvariate(math.log(mean_h), 0.55))

        final_resolution = "INDENIZAR" if case.resolution == "AGUARDANDO_ANALISE" else case.resolution
        costs = self.rules["eha"]["cost_per_resolution"]
        cost = pkg.declared_value if final_resolution == "INDENIZAR" else costs.get(final_resolution, 0)

        self.eha.append({
            "case_id": case_id, "package_id": pkg.package_id, "opened_at": opened, "opened_by": self.op(opened, opener_role),
            "reason": case.reason, "process_stage": case.process_stage, "damage_type": case.damage_type,
            "responsibility": case.responsibility, "resolution": final_resolution, "severity": case.severity,
            "description": case.description, "cost_estimate": round(cost, 2), "closed_at": closed,
        })
        self.truth.append((case_id, case.process_stage, case.damage_type, case.responsibility, case.resolution))

        self.emit(pkg, "EHA_SAIDA", closed, "EHA", None, "EHA", final_resolution)
        if final_resolution in BACK_TO_FLOW:
            return closed
        if final_resolution == "DEVOLVER_SELLER":
            self.emit(pkg, "DEVOLVIDO_SELLER", closed + self.minutes(5, 30), "EHA", None, "EHA")
        else:
            # INDENIZAR = baixa como damaged/disposed (ou loss, se for extravio)
            note = "LOSS" if case.reason == "EXTRAVIO" else "DAMAGED"
            self.emit(pkg, "DESCARTADO", closed + self.minutes(5, 30), "EHA", None, "EHA", note)
        return None

    # ---------------------------------------------------------------- inbound
    def inbound(self, pkg: Package) -> datetime | None:
        """Recebimento e conferência. Retorna quando o pacote entra na fila de indução (ou None se ficou no EHA)."""
        rng = self.rng
        self.emit(pkg, "INBOUND_RECEBIDO", pkg.received_at, "DOCA_INBOUND", None, "INBOUND", pkg.inbound_truck_id)
        check = pkg.received_at + self.minutes(4, 25)

        fm_rate = cat.FIRST_MILE_DAMAGE_RATE * (2.0 if pkg.size_class in ("G", "BULK") else 1.0)
        pack_rate = cat.SELLER_PACKAGING_BASE * (1 - pkg.seller_score) * (1.8 if pkg.is_fragile else 0.5)
        roll = rng.random()
        if roll < fm_rate:
            return self.open_case(pkg, check, exc.first_mile_damage(rng, pkg.product_name), "INBOUND")
        roll -= fm_rate
        if roll < pack_rate:
            return self.open_case(pkg, check, exc.seller_packaging(rng, pkg.product_name, pkg.is_fragile, pkg.category), "INBOUND")
        roll -= pack_rate
        if roll < cat.WEIGHT_DIVERGENCE_RATE:
            declared = pkg.dims.weight_kg
            measured = declared * rng.choice([rng.uniform(1.25, 2.2), rng.uniform(0.4, 0.75)])
            return self.open_case(pkg, check, exc.weight_divergence(rng, declared, measured), "INBOUND")
        return check

    # ----------------------------------------------------------------- sorting
    def sort_and_ship(self, pkg: Package, inducted: datetime) -> datetime | None:
        """Indução -> triagem (packed) -> outbound. Retorna momento de reentrada se foi ao EHA e voltou ao fluxo."""
        rng = self.rng
        conv = conveyor_for(pkg.size_class)
        bulk = pkg.size_class == "BULK"
        self.emit(pkg, "INDUZIDO_ESTEIRA", inducted, f"INDUCAO_{conv}", conv, "INDUCAO")
        shift = shift_of(inducted)
        # diaristas sem treino aumentam avarias
        dw_factor = 1 + self.wf_at(inducted)["dw_share"] * (cat.DAILY_WORKER_DAMAGE_FACTOR - 1) * 2

        if rng.random() < cat.LABEL_ISSUE_RATE:
            return self.open_case(pkg, inducted + self.minutes(1, 8), exc.label_issue(rng, conv), "INDUCAO")
        dmg_rate = cat.CONVEYOR_DAMAGE_RATE[pkg.size_class] * cat.SHIFT_DAMAGE_FACTOR[shift] * (1.7 if pkg.is_fragile else 1.0) * dw_factor
        if rng.random() < dmg_rate:
            return self.open_case(pkg, inducted + self.minutes(2, 15), exc.conveyor_damage(rng, pkg.product_name, conv), "TRIAGEM")
        if rng.random() < cat.LOST_RATE:
            return self.open_case(pkg, inducted + timedelta(hours=rng.uniform(6, 12)), exc.lost_case(rng), "OUTBOUND")
        if rng.random() < 0.0006:
            return self.open_case(pkg, inducted + self.minutes(10, 90), exc.ambiguous_damage(rng, pkg.product_name), "TRIAGEM")
        if rng.random() < 0.0002:
            return self.open_case(pkg, inducted + self.minutes(30, 180), exc.tamper_case(rng, pkg.product_name), "OUTBOUND")

        sorted_at = inducted + (self.minutes(10, 40) if bulk else self.minutes(2, 12))
        self.emit(pkg, "TRIADO", sorted_at, conv, conv, None if not bulk else "TRIAGEM", "packed")
        ready = sorted_at + self.minutes(8, 30)
        ship_route = pkg.route_id

        if not bulk and rng.random() < cat.MISSORT_RATE[shift] * dw_factor:
            wrong = rng.choice([r for r in self.routes if r != pkg.route_id])
            detected = sorted_at + self.minutes(10, 70)
            roll = rng.random()
            if roll < 0.25:  # pego só na conferência do outbound -> EHA
                return self.open_case(pkg, detected, exc.missort_case(rng, wrong, pkg.route_id), "OUTBOUND")
            if roll < 0.25 + cat.UNDETECTED_MISSORT_SHARE:
                ship_route = wrong  # ninguém percebe: vai para o hub errado (misroute)
            else:
                self.emit(pkg, "MISSORT_DETECTADO", detected, f"GAIOLA_{wrong}", conv, "TRIAGEM", f"rota errada {wrong}")
                resorted = detected + self.minutes(15, 90)
                self.emit(pkg, "RETRIADO", resorted, conv, conv, "TRIAGEM", "packed")
                ready = resorted + self.minutes(8, 30)

        # ---------------------------------------------------------- outbound
        route = self.routes[ship_route]
        dock, cutoff = route[3], route[4]
        dock_cut = timedelta(minutes=self.rules["sla"]["dock_cutoff_minutes_before_departure"])
        departure = next_departure(ready, cutoff)
        load_window_start = max(ready, departure - timedelta(hours=3))
        loaded = load_window_start + timedelta(seconds=rng.uniform(0, max(60.0, (departure - dock_cut - load_window_start).total_seconds())))

        if rng.random() < cat.DOCK_DAMAGE_RATE[pkg.size_class] * (1.4 if shift_of(loaded) == "T3" else 1.0) * dw_factor:
            return self.open_case(pkg, loaded, exc.dock_damage(rng, pkg.product_name, dock, pkg.size_class), "OUTBOUND")

        key = (ship_route, departure)
        if key not in self.trip_delay:
            late_bias = 18 if shift_of(departure) == "T3" else 4
            self.trip_delay[key] = timedelta(minutes=max(-5.0, rng.gauss(late_bias, 12)))
            self.trip_slack[key] = rng.uniform(*cat.VEHICLE_SLACK)
        actual = departure + self.trip_delay[key]
        scanned = rng.random() >= cat.MISSCAN_RATE[shift_of(loaded)]
        if scanned:
            self.emit(pkg, "OUTBOUND_CARREGADO", loaded, dock, None, "OUTBOUND")   # handover
            self.emit(pkg, "EXPEDIDO", actual, dock, None, "OUTBOUND", "lh_transporting")
        self.trip_loads[key].append((pkg.package_id, loaded, pkg.volume_m3, pkg.dims.weight_kg))

        transit = timedelta(hours=rng.uniform(*cat.LMH_TRANSIT_HOURS))
        self.lmh.append((pkg.package_id, key, self.routes[pkg.route_id][2], route[2], actual + transit, int(scanned), int(ship_route != pkg.route_id)))
        return None

    # --------------------------------------------------------------------- run
    def pop_next(self, q: list, shift: str):
        """FIFO, exceto quando o operador 'escolhe' um volume mais novo (quebra de FIFO)."""
        if len(q) > 5 and self.rng.random() < cat.CHERRY_PICK_RATE[shift]:
            head = [heapq.heappop(q) for _ in range(min(25, len(q)))]
            pick = max(head, key=lambda it: it[0])
            for it in head:
                if it is not pick:
                    heapq.heappush(q, it)
            return pick
        return heapq.heappop(q)

    def run(self) -> SimResult:
        """Roda a janela inteira e corta tudo o que aconteceria depois de `now`."""
        arrivals = self.build_arrivals()
        packages: dict[str, Package] = {p.package_id: p for p in arrivals}

        queues: dict[str, list] = {"MAIN": [], "BULK": []}
        tie = 0
        for pkg in arrivals:
            ready = self.inbound(pkg)
            if ready is not None:
                tie += 1
                heapq.heappush(queues["BULK" if pkg.size_class == "BULK" else "MAIN"], (ready, tie, pkg.package_id))

        horizon_start = datetime.combine(self.cfg.start, datetime.min.time())
        horizon_end = horizon_start + timedelta(days=self.cfg.days + 2)
        hour = horizon_start
        while hour < horizon_end:
            shift = shift_of(hour)
            hour_end = hour + timedelta(hours=1)
            factor = self.wf_at(hour)["cap_factor"]
            for flow, q in queues.items():
                base_cap = cat.BULK_CAPACITY[shift] if flow == "BULK" else cat.INDUCTION_CAPACITY[shift]
                capacity = int(base_cap * factor * self.rng.uniform(0.9, 1.06))
                done = 0
                while q and done < capacity and q[0][0] < hour_end:
                    ready, _, pid = self.pop_next(q, shift)
                    if ready >= hour_end:  # cherry-pick pode trazer item ainda não pronto
                        tie += 1
                        heapq.heappush(q, (ready, tie, pid))
                        break
                    start = max(ready, hour)
                    span = max(60.0, (hour_end - start).total_seconds() - 1)
                    inducted = min(start + timedelta(seconds=self.rng.uniform(0, span)), hour_end - timedelta(seconds=1))
                    done += 1
                    pkg = packages[pid]
                    back = self.sort_and_ship(pkg, inducted)
                    if back is not None and pkg.reentries < 3:
                        pkg.reentries += 1
                        tie += 1
                        heapq.heappush(q, (back, tie, pid))
            hour = hour_end

        return self.snapshot(packages)

    # ---------------------------------------------------------------- safety
    def build_safety(self, res: SimResult) -> None:
        rng = self.rng
        inc_seq = 0
        for (d, shift), wf in sorted(self.workforce.items()):
            start = datetime.combine(d, datetime.min.time()) + timedelta(hours={"T1": 6, "T2": 14, "T3": 22}[shift])
            if start > self.now or d < self.cfg.start:
                continue
            campaign = cat.is_campaign(d)
            done_total = 0
            for ritual in cat.RITUALS:
                p = cat.RITUAL_DONE_PROB[shift] - (cat.RITUAL_CAMPAIGN_PENALTY if campaign else 0)
                done = int(rng.random() < p)
                done_total += done
                leader = self.rng.choice(self.ops_by[(shift, "LIDER")])
                res.safety_rituals.append((
                    d.isoformat(), shift, ritual, 1, done, int(wf["present"] * rng.uniform(0.7, 1.0)) if done else None,
                    leader, None if done else rng.choice(["Pico de volume", "Atraso na troca de turno", "Líder em outra área"]),
                    "SIM",
                ))
            spi = done_total / len(cat.RITUALS)
            # menos prevenção -> mais ocorrências
            lam = cat.INCIDENT_BASE_RATE * (1 + 5 * (1 - spi)) * (1 + wf["dw_share"])
            for _ in range(sum(1 for _ in range(6) if rng.random() < lam / 6)):
                inc_seq += 1
                kind = rng.choices(["QUASE_ACIDENTE", "SEM_AFASTAMENTO", "COM_AFASTAMENTO"], weights=[60, 30, 10])[0]
                ts = start + timedelta(minutes=rng.uniform(0, 479))
                if ts > self.now:
                    continue
                res.safety_incidents.append((
                    f"INC-{ts:%y%m%d}-{inc_seq:04d}", ts.isoformat(sep=" "), shift, rng.choice(cat.INCIDENT_AREAS), kind,
                    rng.randint(2, 30) if kind == "COM_AFASTAMENTO" else 0, rng.choice(cat.INCIDENT_TEXTS[kind]),
                ))

    # --------------------------------------------------------------- snapshot
    def snapshot(self, packages: dict[str, Package]) -> SimResult:
        """Recorta tudo em `now` e monta as linhas de cada tabela."""
        now = self.now
        res = SimResult()
        res.sellers = self.sellers
        route_w_total = sum(cat.ROUTE_WEIGHTS)
        res.routes = [(*r, int(self.cfg.base_per_day * w / route_w_total * 1.05)) for r, w in zip(cat.ROUTES, cat.ROUTE_WEIGHTS)]
        res.operators = self.operators
        res.conveyors = [
            (c["conveyor_id"], c["conveyor_name"], c["size_classes"], c["capacity_per_hour"]) for c in self.rules["conveyors"]
        ]

        lmh_visible = {r[0]: r for r in self.lmh if r[4] <= now}
        visible_events = sorted((e for e in self.events if e[6] <= now), key=lambda e: e[6])
        last_event: dict[str, tuple] = {}
        for e in visible_events:
            last_event[e[0]] = e
        res.events = [(*e[:6], e[6].isoformat(sep=" "), e[7]) for e in visible_events]

        for pid, pkg in packages.items():
            if pkg.received_at > now:
                continue
            le = last_event.get(pid)
            status, station = STATUS_BY_EVENT.get(le[1], ("RECEBIDO", None)) if le else ("RECEBIDO", "DOCA_INBOUND")
            station = station or (le[2] if le else "DOCA_INBOUND")
            if pid in lmh_visible and status != "EXPEDIDO":
                status, station = "EXPEDIDO", "CONCILIADO_LMH"   # fantasma digital reconciliado pelo destino
            res.packages.append((
                pid, pkg.tracking_code, pkg.seller_id, pkg.route_id, pkg.size_class,
                pkg.dims.weight_kg, pkg.dims.length_cm, pkg.dims.width_cm, pkg.dims.height_cm,
                pkg.declared_value, pkg.category, pkg.product_name, pkg.seller_declared_size,
                pkg.inbound_truck_id, pkg.arrived_at.isoformat(sep=" "), int(pkg.is_fragile),
                pkg.received_at.isoformat(sep=" "), pkg.promised_dispatch_at.isoformat(sep=" "),
                status, station, (le[6] if le else pkg.received_at).isoformat(sep=" "),
            ))

        truth_by_case = {t[0]: t for t in self.truth}
        for c in self.eha:
            if c["opened_at"] > now:
                continue
            res.ground_truth.append(truth_by_case[c["case_id"]])
            if c["closed_at"] <= now:
                res.eha_cases.append((
                    c["case_id"], c["package_id"], c["opened_at"].isoformat(sep=" "), c["opened_by"], c["reason"],
                    c["process_stage"], c["damage_type"], c["responsibility"], c["resolution"], c["severity"],
                    c["description"], None, "RESOLVIDO", "HUMANO", None, None, c["cost_estimate"],
                    c["closed_at"].isoformat(sep=" "), c["closed_at"].isoformat(sep=" "),
                ))
            else:
                # caso em aberto: sem classificação — trabalho para o agente de IA
                res.eha_cases.append((
                    c["case_id"], c["package_id"], c["opened_at"].isoformat(sep=" "), c["opened_by"], c["reason"],
                    None, None, None, None, None,
                    c["description"], None, "ABERTO", None, None, None, None,
                    None, c["opened_at"].isoformat(sep=" "),
                ))

        vehicles_cfg = self.rules["vehicles"]
        for (route_id, sched), loads in sorted(self.trip_loads.items(), key=lambda kv: kv[0][1]):
            visible = [ld for ld in loads if ld[1] <= now]
            if not visible:
                continue
            actual = sched + self.trip_delay[(route_id, sched)]
            trip_id = f"TRP-{route_id}-{sched:%y%m%d%H%M}"
            status = "EXPEDIDA" if actual <= now else "CARREGANDO"
            vtype = self.routes[route_id][5]
            vc = vehicles_cfg[vtype]
            m3 = sum(ld[2] for ld in loads)
            kg = sum(ld[3] for ld in loads)
            need = max(m3 / vc["capacity_m3"], kg / vc["max_kg"])
            vehicles = max(1, math.ceil(need - 1e-9), math.ceil(need * self.trip_slack[(route_id, sched)]))  # nunca abaixo do necessário
            res.trips.append((
                trip_id, route_id, self.routes[route_id][3], sched.isoformat(sep=" "),
                actual.isoformat(sep=" ") if actual <= now else None, len(visible), status,
                vtype, vehicles, vehicles * vc["capacity_m3"], round(sum(ld[2] for ld in visible), 3), round(sum(ld[3] for ld in visible), 1),
            ))
            res.trip_packages.extend((trip_id, ld[0], ld[1].isoformat(sep=" ")) for ld in visible)

        for pid, key, expected, received_st, ts, scanned, wrong in lmh_visible.values():
            res.lmh_receipts.append((pid, f"TRP-{key[0]}-{key[1]:%y%m%d%H%M}", expected, received_st, ts.isoformat(sep=" "), scanned, wrong))

        for t in self.trucks:
            truck_id, otype, origin, vtype, checkin, dock_start, unload_end, n = t
            if checkin > now:
                continue
            res.inbound_trucks.append((
                truck_id, otype, origin, vtype, checkin.isoformat(sep=" "),
                dock_start.isoformat(sep=" ") if dock_start <= now else None,
                unload_end.isoformat(sep=" ") if unload_end <= now else None, n,
            ))

        for (d, shift), wf in sorted(self.workforce.items()):
            start = datetime.combine(d, datetime.min.time()) + timedelta(hours={"T1": 6, "T2": 14, "T3": 22}[shift])
            if start <= now and d >= self.cfg.start:
                res.workforce.append((d.isoformat(), shift, wf["fixed"], wf["aptos"], wf["present"], wf["daily"], wf["terms"]))
        self.build_safety(res)
        return res


def simulate(cfg: SimConfig) -> SimResult:
    return Simulator(cfg).run()
