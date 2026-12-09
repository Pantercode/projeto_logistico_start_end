"""Cenários de exceção (EHA) com descrições em linguagem natural.

Cada cenário gera um texto como o que um operador de EHA escreveria, mais o
gabarito (estágio, tipo de dano, responsável, tratativa). O texto carrega pistas
reais — e às vezes ambíguas — para que a classificação por IA seja um desafio
honesto e mensurável.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class ExceptionCase:
    """Um caso de EHA: o texto que o operador escreveria e o gabarito (etapa, dano, culpa, destino)."""
    reason: str
    process_stage: str
    damage_type: str
    responsibility: str
    resolution: str
    severity: str
    description: str


BAD_PACKAGING = [
    "caixa reaproveitada de outro produto, ainda com logos antigos e sem calço interno",
    "embalagem sem plástico bolha nem berço, produto solto dentro da caixa",
    "caixa fechada só com fita fina que se soltou com o próprio peso",
    "papelão de parede simples, fino demais para o peso do item",
    "envelope plástico usado para enviar item de vidro",
    "caixa muito maior que o produto, sem preenchimento, produto batendo nas paredes",
    "embalagem original da fábrica sem caixa de transporte por fora",
]

SELLER_EVIDENCE = [
    "Conferência de inbound fotografou o volume na descarga, antes de qualquer manuseio.",
    "Dano percebido no ato do recebimento, ainda na doca de inbound.",
    "Não há marcas de impacto externo; o problema é de acondicionamento na origem.",
    "Fita e lacre do seller intactos, o dano é interno por falta de proteção.",
    "Ruído de peças soltas já na pesagem de entrada.",
]

CONVEYOR_EVENTS = [
    "travou na transferência da {conv} e caiu de cerca de 1 metro no piso",
    "foi prensado pelo desviador do sorter durante a triagem na {conv}",
    "sofreu acúmulo na rampa de saída da {conv} e foi esmagado por volumes maiores",
    "foi arremessado na indução da {conv} por operador para acompanhar o ritmo",
    "enroscou no rolete com defeito da {conv} e rasgou a lateral",
    "caiu do chute da {conv} por excesso de volumes na gaiola",
]

CONVEYOR_EVIDENCE = [
    "Câmera da linha confirma o momento da queda.",
    "Embalagem estava íntegra na foto de inbound.",
    "Líder do turno registrou ocorrência na passagem de turno.",
    "Outros dois volumes do mesmo trecho também apresentaram marcas do rolete.",
    "Foto de entrada mostra caixa sem avarias.",
]

DOCK_EVENTS = [
    "caiu da paleteira durante o carregamento na doca {dock}",
    "teve a embalagem perfurada pelo garfo da empilhadeira na doca {dock}",
    "foi empilhado embaixo de volumes G no baú durante o carregamento na doca {dock}",
    "caiu da rampa do veículo durante o handover na doca {dock}",
]

OUTBOUND_EVENTS = [
    "tombou do palete na movimentação do staging para a doca {dock}",
    "caiu da gaiola da rota no staging do outbound",
    "foi atingido pela paleteira no corredor do staging, a caminho da doca {dock}",
]

FIRST_MILE_EVENTS = [
    "chegou encharcado: veículo da coleta teve infiltração de chuva no baú",
    "chegou amassado por empilhamento excessivo no veículo da coleta",
    "chegou com a quina esmagada, registrado na conferência de descarga do caminhão da coleta",
    "chegou molhado; motorista da coleta confirmou lona rasgada na viagem",
]

AMBIGUOUS = [
    "Avaria só foi percebida na triagem. A embalagem também é frágil e não há registro de impacto em nenhuma etapa.",
    "Produto chegou ao EHA com dano interno, sem marcas externas claras; foto de inbound não foi tirada.",
    "Volume sem rastreio de câmera no trecho; operador não sabe dizer onde o dano ocorreu.",
]


def _product_state(rng: random.Random, damage_type: str, category: str) -> str:
    if damage_type == "QUEBRA":
        return rng.choice([
            f"{category} com peças quebradas, barulho de cacos",
            f"{category} com tela/vidro trincado",
            f"{category} com estrutura partida",
        ])
    if damage_type == "VAZAMENTO":
        return rng.choice([f"{category} vazando líquido", f"frasco de {category.lower()} rompido, caixa úmida e com odor"])
    if damage_type == "MOLHADO":
        return rng.choice([f"caixa encharcada, {category.lower()} úmido", "papelão desmanchando de umidade"])
    if damage_type == "AMASSADO":
        return rng.choice([f"caixa amassada, {category.lower()} aparentemente íntegro", f"quina amassada, {category.lower()} sem dano visível"])
    if damage_type == "RASGADO":
        return rng.choice([f"embalagem rasgada, {category.lower()} exposto mas íntegro", "lateral rasgada, produto à mostra"])
    if damage_type == "VIOLACAO":
        return "fita de lacre cortada e recolocada, conteúdo possivelmente faltando"
    return "produto íntegro"


def seller_packaging(rng: random.Random, category: str, fragile: bool, real_category: str = "") -> ExceptionCase:
    """Avaria por embalagem do seller, pega no inbound.

    Produto frágil puxa para quebra; perfume, cosmético e suplemento, para vazamento.
    Caixa rasgada volta a ser reembalada; quebra e vazamento são devolvidos ao seller.
    """
    dmg = rng.choices(["QUEBRA", "VAZAMENTO", "RASGADO"], weights=[5 if fragile else 2, 2, 3])[0]
    if any(k in (real_category or category) for k in ("Perfume", "Cosmét", "Suplement")):
        dmg = rng.choice(["VAZAMENTO", "VAZAMENTO", dmg])
    resolution = "REEMBALAR_E_SEGUIR" if dmg == "RASGADO" else "DEVOLVER_SELLER"
    reason = "EMBALAGEM_INADEQUADA" if dmg == "RASGADO" else "AVARIA"
    severity = "MEDIA" if dmg == "RASGADO" else "ALTA"
    text = (
        f"Volume de {category.lower()} recebido no inbound com {_product_state(rng, dmg, category)}. "
        f"Seller enviou {rng.choice(BAD_PACKAGING)}. {rng.choice(SELLER_EVIDENCE)}"
    )
    return ExceptionCase(reason, "INBOUND", dmg, "SELLER", resolution, severity, text)


def conveyor_damage(rng: random.Random, category: str, conveyor: str) -> ExceptionCase:
    """Avaria na esteira: culpa da operação. Cresce com o tamanho do volume e no T3."""
    conv_name = conveyor.replace("_", " ").title().replace("Esteira", "esteira")
    dmg = rng.choices(["QUEBRA", "AMASSADO", "RASGADO"], weights=[4, 4, 2])[0]
    resolution = "INDENIZAR" if dmg == "QUEBRA" else "REEMBALAR_E_SEGUIR"
    severity = "ALTA" if dmg == "QUEBRA" else "MEDIA"
    text = (
        f"Pacote ({category.lower()}) {rng.choice(CONVEYOR_EVENTS).format(conv=conv_name)}. "
        f"Resultado: {_product_state(rng, dmg, category)}. {rng.choice(CONVEYOR_EVIDENCE)}"
    )
    return ExceptionCase("AVARIA", "ESTEIRA", dmg, "OPERACAO", resolution, severity, text)


def dock_damage(rng: random.Random, category: str, dock: str, size: str) -> ExceptionCase:
    """Avaria na doca ou no carregamento; a etapa vem do evento (doca de entrada ou expedição)."""
    dmg = rng.choices(["QUEBRA", "AMASSADO"], weights=[5 if size == "BULK" else 3, 4])[0]
    resolution = "INDENIZAR" if dmg == "QUEBRA" else "REEMBALAR_E_SEGUIR"
    severity = "CRITICA" if (dmg == "QUEBRA" and size == "BULK") else ("ALTA" if dmg == "QUEBRA" else "MEDIA")
    # o estágio é determinado pelo evento descrito (sem ruído de rótulo)
    if rng.random() < 0.7:
        stage, event = "DOCA", rng.choice(DOCK_EVENTS)
        tail = "Pacote já estava triado e conferido sem avarias no staging."
    else:
        stage, event = "OUTBOUND", rng.choice(OUTBOUND_EVENTS)
        tail = "Volume tinha sido triado sem avarias; dano ocorreu antes de chegar à doca."
    text = (
        f"Volume {size} ({category.lower()}) {event.format(dock=dock)}. "
        f"{_product_state(rng, dmg, category).capitalize()}. {tail}"
    )
    return ExceptionCase("AVARIA", stage, dmg, "OPERACAO", resolution, severity, text)


def first_mile_damage(rng: random.Random, category: str) -> ExceptionCase:
    """Volume que já chega avariado do first mile: responsabilidade da transportadora."""
    event = rng.choice(FIRST_MILE_EVENTS)
    dmg = "MOLHADO" if ("molhado" in event or "encharcado" in event) else "AMASSADO"
    product_ok = rng.random() < 0.6
    resolution = "REEMBALAR_E_SEGUIR" if product_ok else "INDENIZAR"
    tail = "Produto íntegro após inspeção." if product_ok else "Produto comprometido após inspeção."
    text = f"Volume de {category.lower()} {event}. {_product_state(rng, dmg, category).capitalize()}. {tail}"
    return ExceptionCase("AVARIA", "FIRST_MILE", dmg, "TRANSPORTADORA", resolution, "MEDIA" if product_ok else "ALTA", text)


def label_issue(rng: random.Random, conveyor: str) -> ExceptionCase:
    """Etiqueta ilegível: em 55% dos casos já veio ruim do seller, no resto foi arrancada na esteira (operação)."""
    if rng.random() < 0.55:
        text = rng.choice([
            "Etiqueta impressa borrada desde a origem, código de barras não lê no scanner da indução.",
            "Seller colou a etiqueta sobre a dobra da caixa; código cortado ao meio, ilegível desde o recebimento.",
            "Etiqueta impressa em papel comum com tinta fraca; leitura falhou em todos os scanners.",
        ])
        return ExceptionCase("ETIQUETA_ILEGIVEL", "INDUCAO", "NENHUM", "SELLER", "REETIQUETAR", "BAIXA", text)
    conv_name = conveyor.replace("_", " ").lower()
    text = rng.choice([
        f"Etiqueta arrancada parcialmente pelo raspador da {conv_name}; estava legível na foto de inbound.",
        f"Etiqueta descolou no atrito com a lateral da {conv_name}; leitura OK no recebimento.",
    ])
    return ExceptionCase("ETIQUETA_ILEGIVEL", "ESTEIRA", "NENHUM", "OPERACAO", "REETIQUETAR", "BAIXA", text)


def missort_case(rng: random.Random, wrong_route: str, right_route: str) -> ExceptionCase:
    text = rng.choice([
        f"Pacote encontrado na gaiola da rota {wrong_route} durante a conferência de expedição; destino correto é {right_route}. Leitura do sorter registrou chute errado.",
        f"Conferente do outbound bipou volume com destino {right_route} dentro da saca da {wrong_route}. Erro de triagem manual no turno.",
    ])
    return ExceptionCase("MISSORT", "ESTEIRA", "NENHUM", "OPERACAO", "RETRIAR", "BAIXA", text)


def weight_divergence(rng: random.Random, declared: float, measured: float) -> ExceptionCase:
    text = (
        f"Peso declarado pelo seller {declared:.2f} kg, balança do inbound mediu {measured:.2f} kg "
        f"({(measured / declared - 1) * 100:+.0f}%). Embalagem íntegra, sem sinal de violação. Cadastro do anúncio divergente."
    )
    return ExceptionCase("DIVERGENCIA_PESO", "INBOUND", "NENHUM", "SELLER", "REETIQUETAR", "BAIXA", text)


def lost_case(rng: random.Random) -> ExceptionCase:
    text = rng.choice([
        "Pacote consta como triado no sistema mas não foi localizado no staging nem na gaiola da rota após 2 buscas.",
        "Volume bipado na indução e sem leitura posterior; busca física nas esteiras e no EHA sem sucesso.",
    ])
    return ExceptionCase("EXTRAVIO", "INDETERMINADO", "NENHUM", "INDETERMINADO", "INDENIZAR", "ALTA", text)


def ambiguous_damage(rng: random.Random, category: str) -> ExceptionCase:
    dmg = rng.choice(["QUEBRA", "AMASSADO"])
    text = f"{category}: {_product_state(rng, dmg, category)}. {rng.choice(AMBIGUOUS)}"
    return ExceptionCase("AVARIA", "INDETERMINADO", dmg, "INDETERMINADO", "AGUARDANDO_ANALISE", "MEDIA", text)


def tamper_case(rng: random.Random, category: str) -> ExceptionCase:
    text = (
        f"Volume de {category.lower()} com {_product_state(rng, 'VIOLACAO', category)}. "
        "Peso na saída 18% menor que no inbound. Sem câmera cobrindo o trecho entre triagem e staging."
    )
    return ExceptionCase("AVARIA", "INDETERMINADO", "VIOLACAO", "INDETERMINADO", "AGUARDANDO_ANALISE", "CRITICA", text)
