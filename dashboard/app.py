"""Dashboard executivo do SOC (Plotly Dash) — os 26 KPIs + diagnóstico por turno, rota, EHA e seller.

Lê SOMENTE os marts publicados pelo dbt no SQLite operacional (tabelas mart_*), ou seja,
apenas números que passaram nos testes e contratos do dbt.

    python dashboard/app.py            -> http://localhost:8050
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

from urllib.parse import parse_qs

import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, dash_table, dcc, html, no_update

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = Path(os.environ.get("SOC_DB_PATH", ROOT / "data" / "soc.db"))

# ---------------------------------------------------------------------------
# Paleta (validada com o validador de CVD/contraste — ver README)
# ---------------------------------------------------------------------------
THEMES = {  # espelha as variáveis de dashboard/assets/style.css; violeta = acento único da marca
    "light": {
        "surface": "#ffffff", "page": "#f3f4f1", "ink": "#121212", "ink2": "#6e6e73", "grid": "#ececef", "axis": "#cfcfd4",
        "series": ["#6d35e8", "#f47230", "#00b894", "#f2a600"], "border": "rgba(0,0,0,0.07)", "good_text": "#0a6b1f",
        "accent": "#6d35e8", "accent_ink": "#ffffff", "row": "#f5f5f6", "icon": "#6e6e73",
    },
    "dark": {
        "surface": "#18181b", "page": "#0e0e10", "ink": "#f1f1f3", "ink2": "#a1a1aa", "grid": "#2a2a2f", "axis": "#3f3f46",
        "series": ["#9b6dff", "#e76624", "#00a888", "#d28e05"], "border": "rgba(255,255,255,0.08)", "good_text": "#7ddc95",
        "accent": "#9b6dff", "accent_ink": "#120a24", "row": "#212125", "icon": "#a1a1aa",
    },
}
FONT = '"Hanken Grotesk", "Segoe UI", system-ui, sans-serif'
STATUS = {  # status nunca sozinho: sempre com ícone + rótulo
    "OK": ("#0aac23", "✔", "OK"),
    "ATENCAO": ("#fbb315", "▲", "Atenção"),
    "CRITICO": ("#dc3c3d", "✖", "Crítico"),
    "INFO": ("#9c9c9c", "•", "Info"),
    "SEM_DADO": ("#c2c2c2", "–", "Sem dado"),
}
SHIFT_ORDER = ["T1", "T2", "T3"]
RESP_ORDER = ["OPERACAO", "SELLER", "TRANSPORTADORA", "INDETERMINADO"]
RESP_LABEL = {"OPERACAO": "Operação", "SELLER": "Seller", "TRANSPORTADORA": "Transportadora", "INDETERMINADO": "Indeterminado"}


def q(sql: str, params: tuple = ()) -> pd.DataFrame:
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as con:
        return pd.read_sql_query(sql, con, params=params)


def kpi_target(kpi_id: str, default: float) -> float:
    df = q("SELECT target FROM mart_kpi_long WHERE kpi_id = ? AND target IS NOT NULL LIMIT 1", (kpi_id,))
    return float(df.target.iloc[0]) if not df.empty else default


def marts_ready() -> bool:
    try:
        return not q("SELECT name FROM sqlite_master WHERE name = 'mart_kpi_long'").empty
    except sqlite3.Error:
        return False


# ---------------------------------------------------------------------------
# Helpers de figura
# ---------------------------------------------------------------------------
def base_layout(fig: go.Figure, t: dict, *, height: int = 320, yaxis_title: str = "", legend: bool = True) -> go.Figure:
    """Estilo comum dos gráficos: fundo do tema, grade discreta, legenda em cima à esquerda."""
    fig.update_layout(
        height=height, margin=dict(l=56, r=90, t=16, b=44),
        paper_bgcolor=t["surface"], plot_bgcolor=t["surface"],
        font=dict(family=FONT, size=12, color=t["ink2"]),
        hovermode="x unified", hoverlabel=dict(bgcolor=t["surface"], font_color=t["ink"], bordercolor=t["axis"]),
        showlegend=legend, legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(color=t["ink2"]), traceorder="normal"),
        bargap=0.25,
    )
    fig.update_xaxes(gridcolor=t["grid"], linecolor=t["axis"], tickfont=dict(color=t["ink2"]), showgrid=False)
    fig.update_yaxes(gridcolor=t["grid"], linecolor=t["axis"], zerolinecolor=t["axis"], tickfont=dict(color=t["ink2"]),
                     title=dict(text=yaxis_title, font=dict(color=t["ink2"])))
    return fig


def end_labels(fig: go.Figure, df: pd.DataFrame, x: str, y: str, by: str, order: list[str], t: dict, fmt: str = "{:.1f}") -> None:
    """Rótulo direto no fim de cada linha (identidade nunca só pela cor)."""
    ends = []
    for name in order:
        d = df[df[by] == name].dropna(subset=[y])
        if not d.empty:
            last = d.iloc[-1]
            ends.append([name, last[x], float(last[y]), float(last[y])])
    if not ends:
        return
    # anti-colisão: afasta rótulos que terminariam a menos de ~8% da escala um do outro
    vals = df[y].dropna()
    gap = max(float(vals.max() - vals.min()), 1e-9) * 0.08
    ends.sort(key=lambda e: e[2])
    for i in range(1, len(ends)):
        ends[i][3] = max(ends[i][3], ends[i - 1][3] + gap)
    for name, lx, ly, pos in ends:
        fig.add_annotation(x=lx, y=pos, text=f"<b>{name}</b> {fmt.format(ly)}", showarrow=False,
                           xanchor="left", xshift=8, font=dict(color=t["ink"], size=11))


def empty_fig(t: dict, msg: str) -> go.Figure:
    """Figura vazia com uma mensagem, para quando o período não tem dado."""
    fig = go.Figure()
    fig.add_annotation(text=msg, showarrow=False, font=dict(color=t["ink2"]))
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return base_layout(fig, t, height=220, legend=False)


# ---------------------------------------------------------------------------
# Figuras
# ---------------------------------------------------------------------------
def hex_rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{alpha})"


def fig_backlog(t: dict) -> go.Figure:
    """Backlog dos últimos 7 dias: total sem packed e a parte com mais de 6 h."""
    df = q("SELECT hour_start, shift, backlog_total, backlog_aged FROM mart_backlog_hourly ORDER BY hour_start DESC LIMIT 168")
    df = df.sort_values("hour_start")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df.hour_start, y=df.backlog_total, name="Backlog (sem packed)", mode="lines",
                             line=dict(color=t["series"][0], width=2), fill="tozeroy",
                             fillcolor=hex_rgba(t["series"][0], 0.12), customdata=df["shift"],
                             hovertemplate="%{y:,} pacotes, turno %{customdata}<extra>Backlog</extra>"))
    fig.add_trace(go.Scatter(x=df.hour_start, y=df.backlog_aged, name="Envelhecido > 6h", mode="lines",
                             line=dict(color=t["series"][1], width=2), hovertemplate="%{y:,}<extra>Envelhecido > 6h</extra>"))
    return base_layout(fig, t, yaxis_title="pacotes")


def fig_shift_lines(metric: str, label: str, days: int, t: dict, fmt: str = "{:.1f}") -> go.Figure:
    """Uma métrica de mart_kpi_shift_daily com uma linha por turno e rótulo no fim de cada linha."""
    df = q(f"""SELECT shift_date, shift, {metric} AS v FROM mart_kpi_shift_daily
               WHERE shift_date >= date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?) ORDER BY shift_date""", (f"-{days - 1} day",))
    fig = go.Figure()
    for i, s in enumerate(SHIFT_ORDER):
        d = df[df["shift"] == s]
        fig.add_trace(go.Scatter(x=d.shift_date, y=d.v, name=s, mode="lines+markers", line=dict(color=t["series"][i], width=2),
                                 marker=dict(size=8, line=dict(color=t["surface"], width=2)),
                                 hovertemplate=f"{s}: %{{y:.2f}}<extra></extra>"))
    end_labels(fig, df.rename(columns={"v": "val"}), "shift_date", "val", "shift", SHIFT_ORDER, t, fmt)
    return base_layout(fig, t, yaxis_title=label)


def fig_eha_resp(days: int, t: dict) -> go.Figure:
    # só dias fechados, alinhado ao farol (o dia corrente parcial pareceria uma queda)
    """Avarias por dia empilhadas por responsável, só dias fechados."""
    df = q("""SELECT opened_date, responsibility, SUM(cases) AS cases FROM mart_eha_breakdown
              WHERE reason IN ('AVARIA','EMBALAGEM_INADEQUADA')
                AND opened_date <= (SELECT MAX(kpi_date) FROM mart_kpi_long)
                AND opened_date >  date((SELECT MAX(kpi_date) FROM mart_kpi_long), ?)
              GROUP BY 1, 2 ORDER BY 1""", (f"-{days} day",))
    df = df[df.responsibility.isin(RESP_ORDER)]
    fig = go.Figure()
    for i, r in enumerate(RESP_ORDER):
        d = df[df.responsibility == r]
        lbl = RESP_LABEL[r]
        fig.add_trace(go.Bar(x=d.opened_date, y=d.cases, name=lbl, marker=dict(color=t["series"][i], line=dict(color=t["surface"], width=2)),
                             hovertemplate=f"{lbl}: %{{y}}<extra></extra>"))
    fig.update_layout(barmode="stack")
    return base_layout(fig, t, yaxis_title="avarias")


def fig_opr_routes(days: int, t: dict) -> go.Figure:
    """Ocupação média por rota contra a meta do catálogo, da maior para a menor."""
    df = q("""SELECT route_id || '  ' || route_name AS rota, vehicle_type, ROUND(AVG(opr_pct), 1) AS opr
              FROM mart_route_daily WHERE kpi_date >= date((SELECT MAX(kpi_date) FROM mart_route_daily), ?)
              GROUP BY 1, 2 ORDER BY opr""", (f"-{days - 1} day",))
    fig = go.Figure(go.Bar(
        y=df.rota, x=df.opr, orientation="h", marker=dict(color=t["series"][0], line=dict(color=t["surface"], width=2)),
        text=[f"{v:.0f}%" for v in df.opr], textposition="outside", textfont=dict(color=t["ink"]),
        customdata=df.vehicle_type, hovertemplate="%{y}<br>Ocupação %{x:.1f}%, %{customdata}<extra></extra>",
    ))
    target = kpi_target("opr_pct", 75)
    fig.add_vline(x=target, line=dict(color=t["ink2"], dash="dash", width=1), annotation_text=f"meta {target:g}%",
                  annotation_font_color=t["ink2"], annotation_position="top")
    base_layout(fig, t, height=420, legend=False)
    fig.update_layout(hovermode="closest", margin=dict(l=210, r=40, t=24, b=40))
    fig.update_xaxes(range=[0, 110], title="OPR % (cubagem carregada / capacidade)")
    fig.update_yaxes(tickfont=dict(color=t["ink"]))
    return fig


def fig_lead_times(days: int, t: dict) -> go.Figure:
    """Os três lead times de pátio e travessia, média diária."""
    df = q("""SELECT kpi_date, lt_received_to_packed_h, lt_arrived_to_packed_lh_h, lt_arrived_to_packed_fm_h
              FROM mart_kpi_daily WHERE kpi_date >= date((SELECT MAX(kpi_date) FROM mart_kpi_daily), ?) ORDER BY kpi_date""", (f"-{days - 1} day",))
    series = [("lt_arrived_to_packed_lh_h", "Arrived→Packed LH"), ("lt_received_to_packed_h", "Received→Packed"),
              ("lt_arrived_to_packed_fm_h", "Arrived→Packed FM")]
    fig = go.Figure()
    long = []
    for i, (col, name) in enumerate(series):
        fig.add_trace(go.Scatter(x=df.kpi_date, y=df[col], name=name, mode="lines+markers", line=dict(color=t["series"][i], width=2),
                                 marker=dict(size=8, line=dict(color=t["surface"], width=2)), hovertemplate=f"{name}: %{{y:.2f}} h<extra></extra>"))
        long.append(df[["kpi_date", col]].rename(columns={col: "val"}).assign(s=name))
    end_labels(fig, pd.concat(long), "kpi_date", "val", "s", [n for _, n in series], t, "{:.1f} h")
    return base_layout(fig, t, yaxis_title="horas")


def fig_sellers(t: dict) -> go.Figure:
    """Os 10 sellers com mais exceções por 10 mil pacotes (só quem enviou pelo menos 200)."""
    df = q("""SELECT seller_name, faults_per_10k, packages, size_divergence_pct FROM mart_seller_offenders
              WHERE packages >= 200 ORDER BY faults_per_10k DESC LIMIT 10""").iloc[::-1]
    fig = go.Figure(go.Bar(y=df.seller_name, x=df.faults_per_10k, orientation="h",
                           marker=dict(color=t["series"][1], line=dict(color=t["surface"], width=2)),
                           text=[f"{v:.0f}" for v in df.faults_per_10k], textposition="outside", textfont=dict(color=t["ink"]),
                           customdata=df[["packages", "size_divergence_pct"]].values,
                           hovertemplate="%{y}<br>%{x:.1f} exceções/10 mil<br>%{customdata[0]:,} pacotes, divergência de tamanho %{customdata[1]:.1f}%<extra></extra>"))
    base_layout(fig, t, height=380, legend=False)
    fig.update_layout(hovermode="closest", margin=dict(l=220, r=40, t=10, b=40))
    fig.update_xaxes(title="exceções de responsabilidade do seller por 10 mil pacotes")
    fig.update_yaxes(tickfont=dict(color=t["ink"]))
    return fig


def fig_share(t: dict) -> go.Figure:
    """Share por tamanho: o que o seller declarou contra o que a cubagem mediu."""
    df = q("""SELECT size_class, AVG(declared_share_pct) AS declared, AVG(measured_share_pct) AS measured FROM mart_share_of_parcels
              WHERE kpi_date >= date((SELECT MAX(kpi_date) FROM mart_share_of_parcels), '-1 day') GROUP BY 1""")
    df["o"] = df.size_class.map({s: i for i, s in enumerate(["PP", "P", "M", "G", "BULK"])})
    df = df.sort_values("o")
    fig = go.Figure()
    fig.add_trace(go.Bar(x=df.size_class, y=df.declared, name="Indicado pelo seller", marker=dict(color=t["series"][0]),
                         text=[f"{v:.1f}%" for v in df.declared], textposition="outside", textfont=dict(color=t["ink"]),
                         hovertemplate="Seller: %{y:.1f}%<extra></extra>"))
    fig.add_trace(go.Bar(x=df.size_class, y=df.measured, name="Medido na cubagem", marker=dict(color=t["series"][2]),
                         text=[f"{v:.1f}%" for v in df.measured], textposition="outside", textfont=dict(color=t["ink"]),
                         hovertemplate="Medido: %{y:.1f}%<extra></extra>"))
    fig.update_layout(barmode="group", bargroupgap=0.08)
    return base_layout(fig, t, yaxis_title="% das ordens (D-1)")


# ---------------------------------------------------------------------------
# Componentes
# ---------------------------------------------------------------------------
ICONS = {  # traços próprios (24x24), servidos como data URI para não depender de biblioteca de ícones
    "box": '<path d="M3 7.5 12 3l9 4.5v9L12 21l-9-4.5z"/><path d="M3 7.5 12 12l9-4.5M12 12v9"/>',
    "truck": '<path d="M2 6.5h11.5v9H2z"/><path d="M13.5 9.5h4.2l3.3 3.3v2.7h-7.5z"/><circle cx="6" cy="17.5" r="2"/><circle cx="17" cy="17.5" r="2"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "back": '<path d="M14.5 5.5 8 12l6.5 6.5"/>',
    "alert": '<path d="M12 3.5 2.5 20h19z"/><path d="M12 10v4.5M12 17.3v.2"/>',
    "belt": '<rect x="2.5" y="9" width="19" height="6" rx="3"/><circle cx="6" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="18" cy="12" r="1"/>',
    "dock": '<path d="M3 20V9l9-5 9 5v11"/><path d="M7 20v-7h10v7M7 16h10"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
}
VEHICLE_LABEL = {"VAN": "Van", "TRUCK_3_4": "Caminhão 3/4", "TOCO": "Toco", "CARRETA": "Carreta"}
STATUS_WHERE = {"RECEBIDO": "esperando indução", "INDUZIDO": "na esteira", "EM_EHA": "parado na EHA"}
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def icon(name: str, color: str, size: int = 16) -> html.Img:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" '
           f'stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
    return html.Img(src="data:image/svg+xml;utf8," + quote(svg), width=size, height=size, alt="", className="ico")


def fmt_num(v: float, dec: int = 0) -> str:
    return f"{v:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_kpi(v, unit: str) -> str:
    if v is None or pd.isna(v):
        return "—"
    if unit == "%":
        return fmt_num(v, 1) + "%"
    return fmt_num(v, 0 if abs(v) >= 100 else 2)


def plural(n: int, one: str, many: str) -> str:
    return f"{fmt_num(n)} {one if n == 1 else many}"


def long_date(d) -> str:
    d = pd.Timestamp(d)
    return f"{d.day} de {MONTHS[d.month - 1]}"


def snapshot_at() -> pd.Timestamp:
    """Instante do retrato publicado (último recebimento nos marts), não o relógio da máquina."""
    return pd.Timestamp(q("SELECT MAX(received_at) AS s FROM mart_fct_packages")["s"].iloc[0])


def closed_day() -> str:
    return q("SELECT MAX(kpi_date) AS d FROM mart_kpi_long")["d"].iloc[0]


def shift_of_hour(h: int) -> str:
    return "T1" if 6 <= h < 14 else "T2" if 14 <= h < 22 else "T3"


def card(title: str, child, t: dict | None = None, subtitle: str = "", right=None, cls: str = "") -> html.Section:
    return html.Section([
        html.Div([html.H2(title, className="card-title"), right], className="card-head"),
        html.P(subtitle, className="card-sub") if subtitle else None,
        child,
    ], className=f"card {cls}".strip())


def graph(fig) -> dcc.Graph:
    # altura explícita: com responsive=True o Graph herda a altura do pai, que num grid CSS pode ser ~0
    return dcc.Graph(figure=fig, config={"displayModeBar": False, "responsive": True},
                     style={"height": f"{fig.layout.height or 320}px", "width": "100%"})


def badge(text: str, kind: str = "neutral"):
    return html.Span(text, className=f"badge {kind}")


def page_head(tab: str, t: dict, pub: str, day: str) -> html.Header:
    title, sub = PAGES.get(tab, PAGES["visao"])
    back = html.Button(icon("back", t["ink"], 16), id="back", className="back", title="Voltar para a visão da operação",
                       **{"aria-label": "Voltar para a visão da operação"}) if tab != "visao" else None
    return html.Header([
        html.Div([
            html.Div([back, html.H1(title, className="page-title")], className="title-row"),
            html.P(sub, className="page-sub"),
        ]),
        html.Div([
            html.Span([icon("lock", t["icon"], 14), "Atualizado às ", html.B(pub[11:16])], className="chip",
                      title="Só aparecem números que passaram em todos os testes do dbt."),
            html.Span([icon("clock", t["icon"], 14), "Referência ", html.B(long_date(day))], className="chip",
                      title="Último dia com todos os turnos fechados."),
        ], className="head-right"),
    ], className="page-head")


# ---------------------------------------------------------------------------
# Blocos da visão executiva
# ---------------------------------------------------------------------------
def metric_strip(t: dict) -> html.Div:
    """Faixa de números do topo da visão, cada um com a variação contra o mesmo dia da semana anterior."""
    day = closed_day()
    k = q("""SELECT kpi_id, kpi_date, value, unit, direction FROM mart_kpi_long
             WHERE kpi_id IN ('processed_ado','cpt_on_time_pct','packed_on_time_pct') AND kpi_date IN (?, date(?, '-7 day'))""", (day, day))
    crit = q("SELECT kpi_name FROM mart_kpi_long WHERE kpi_date = ? AND status = 'CRITICO' ORDER BY kpi_name", (day,))
    with_target = int(q("SELECT COUNT(*) AS n FROM mart_kpi_long WHERE kpi_date = ? AND target IS NOT NULL", (day,))["n"].iloc[0])
    bl = q("SELECT backlog_total, backlog_aged FROM mart_backlog_hourly ORDER BY hour_start DESC LIMIT 1").iloc[0]

    def metric(label, value, b=None, **kw):
        return html.Div([html.Div(label, className="m-label"), html.Div([html.Span(value, className="m-value"), b], className="m-row")],
                        className="metric", **kw)

    items = []
    for kid, label in (("processed_ado", "Pacotes processados"), ("cpt_on_time_pct", "Saíram no CPT"), ("packed_on_time_pct", "Packed no prazo")):
        cur = k[(k.kpi_id == kid) & (k.kpi_date == day)]
        prev = k[(k.kpi_id == kid) & (k.kpi_date != day)]
        if cur.empty:
            continue
        r = cur.iloc[0]
        b = None
        if not prev.empty and pd.notna(prev.value.iloc[0]) and pd.notna(r.value):
            d = r.value - prev.value.iloc[0]
            good = (d >= 0) == (r.direction != "lower_better")
            amount = f"{fmt_num(abs(d), 1)} p.p." if r.unit == "%" else fmt_num(abs(d))
            b = badge(f"{'▲' if d >= 0 else '▼'} {amount} na semana", "good" if good else "bad")
        items.append(metric(label, fmt_kpi(r.value, r.unit), b))
    aged_kind = "bad" if bl.backlog_aged > 0.3 * max(bl.backlog_total, 1) else "warn" if bl.backlog_aged else "good"
    items.append(metric("Backlog agora", fmt_num(bl.backlog_total), badge(f"{fmt_num(bl.backlog_aged)} há mais de 6 h", aged_kind)))
    items.append(html.Button(
        [html.Div("KPIs críticos", className="m-label"),
         html.Div([html.Span(f"{len(crit)} de {with_target}", className="m-value"),
                   badge("Ver farol", "bad" if len(crit) else "good")], className="m-row")],
        id="to-farol", className="metric metric-link", title="Críticos: " + (", ".join(crit.kpi_name) or "nenhum")))
    return html.Div(items, className="metrics")


def floor_plan(t: dict) -> html.Div:
    """Planta viva do SOC: pátio → esteiras → staging → expedição, com a EHA como desvio."""
    snap = snapshot_at()
    st = dict(q("SELECT status, COUNT(*) AS n FROM mart_fct_packages GROUP BY 1").values)
    bl = q("SELECT * FROM mart_backlog_hourly ORDER BY hour_start DESC LIMIT 1").iloc[0]
    out24 = int(q("SELECT COUNT(*) AS n FROM mart_fct_packages WHERE actual_departure >= ?",
                  (str(snap - pd.Timedelta(hours=24)),))["n"].iloc[0])
    eha_open = int(q("SELECT cases_open_eod FROM mart_eha_daily ORDER BY kpi_date DESC LIMIT 1")["cases_open_eod"].iloc[0])

    def station(title, value, note, ico, accent=False):
        col = t["accent_ink"] if accent else t["icon"]
        return html.Div([html.Div([icon(ico, col, 15), title], className="st-top"),
                         html.Div(fmt_num(value), className="st-val"), html.Div(note, className="st-note")],
                        className="station accent" if accent else "station")

    lanes = [("Sorter PP e P", bl.backlog_pp_p), ("Esteira M", bl.backlog_m), ("Esteira G", bl.backlog_g), ("Linha bulk", bl.backlog_bulk)]
    top = max([v for _, v in lanes] + [1])
    belts = html.Div([
        html.Div([html.Span(name, className="b-name"),
                  html.Div(html.Div(className="load" if v else "load calm", style={"width": f"{max(4, 100 * v / top):.0f}%"}),
                           className="belt", role="img", **{"aria-label": f"{name}: {fmt_num(v)} pacotes na fila"}),
                  html.Span(fmt_num(v), className="b-val")], className="belt-row")
        for name, v in lanes
    ], className="belts")

    shift = shift_of_hour(snap.hour)
    rail = html.Div([html.Div([html.Div(s, className="s on" if s == shift else "s", title=f"Turno {s}") for s in SHIFT_ORDER], className="rail"),
                     html.Div("turno", className="rail-label")], className="shift-rail", **{"aria-label": f"Turno atual: {shift}"})
    flow = html.Div([
        html.Div([
            station("Doca de entrada", st.get("RECEBIDO", 0), "esperando indução", "dock"),
            html.Div(className="arrow"),
            html.Div([html.Div([icon("belt", t["icon"], 15), html.Span("Fila em cada esteira")], className="belts-title"), belts]),
            html.Div(className="arrow"),
            station("Staging de saída", st.get("TRIADO", 0), "triados, esperando a viagem", "box"),
            html.Div(className="arrow"),
            station("Saíram em 24 h", out24, "pacotes expedidos pelas docas", "truck", accent=True),
        ], className="flow"),
        # a EHA fica pendurada embaixo das esteiras (coluna 3 do mesmo grid do fluxo)
        html.Div(html.Div([html.Div(className="drop"), station("EHA", eha_open, "casos abertos: avaria, etiqueta ou peso", "alert")],
                          className="eha-branch"), className="flow"),
        html.P(f"Retrato das {snap:%H:%M} de {long_date(snap)}, turno {shift}. A faixa se move quando a esteira tem fila.",
               className="plan-legend"),
    ])
    return html.Div([rail, flow], className="plan")


def load_planning(t: dict) -> html.Section:
    """As rotas com menor ocupação no último dia fechado, com a meta marcada na barra."""
    day = q("SELECT MAX(kpi_date) AS d FROM mart_route_daily WHERE kpi_date <= ?", (closed_day(),))["d"].iloc[0]
    df = q("""SELECT route_id, route_name, vehicle_type, trips, packages, opr_pct FROM mart_route_daily
              WHERE kpi_date = ? ORDER BY opr_pct LIMIT 6""", (day,))
    target = kpi_target("opr_pct", 75)
    rows = [html.Div([
        html.Div([html.Span([html.B(r.route_id), f" {r.route_name}"], className="lp-name"),
                  html.Span(f"{fmt_num(r.opr_pct)}%", className="lp-val")], className="lp-top"),
        html.Div([html.Div(className="bar-fill" if r.opr_pct >= target * 0.8 else "bar-fill low", style={"width": f"{min(r.opr_pct, 100):.0f}%"}),
                  html.Div(className="bar-target", style={"left": f"{target}%"}, title=f"Meta {target:g}%")], className="bar-track",
                 role="img", **{"aria-label": f"Ocupação {fmt_num(r.opr_pct)}% contra meta de {target:g}%"}),
        html.Div(f"{VEHICLE_LABEL.get(r.vehicle_type, r.vehicle_type)}, {plural(int(r.trips), 'viagem', 'viagens')}, "
                 f"{plural(int(r.packages), 'pacote', 'pacotes')}", className="lp-meta"),
    ], className="lp-row") for r in df.itertuples()]
    return card("Rotas rodando vazias", html.Div(rows), t,
                f"Ocupação do veículo em {long_date(day)}. O traço marca a meta de {target:g}%.")


def trip_cards(t: dict) -> html.Div:
    # a viagem pertence à rota do caminhão (trip_route_id), não à rota do pacote: um missort embarca na viagem errada
    """As 4 últimas viagens que saíram, com atraso contra a saída programada."""
    df = q("""SELECT f.trip_id, r.route_id, r.route_name, r.destination_hub, r.dock, r.vehicle_type, COUNT(*) AS n, SUM(f.weight_kg) AS kg,
                     MIN(f.scheduled_departure) AS sched, MAX(f.actual_departure) AS dep
              FROM mart_fct_packages f JOIN mart_dim_route r ON r.route_id = f.trip_route_id
              WHERE f.actual_departure IS NOT NULL GROUP BY 1, 2, 3, 4, 5, 6 ORDER BY dep DESC LIMIT 4""")
    cards = []
    for r in df.itertuples():
        dep = pd.Timestamp(r.dep)
        delay = (dep - pd.Timestamp(r.sched)).total_seconds() / 60
        b = badge("✔ No horário", "good") if delay <= 15 else badge(f"▲ {delay:.0f} min de atraso", "warn" if delay <= 45 else "bad")
        cards.append(html.Article([
            html.Div([html.Div([html.Div(f"Saiu às {dep:%H:%M}, doca {r.dock}", className="t-label"),
                                html.H3([r.route_id, html.Span(f" para {r.destination_hub}", className="t-dest")], className="t-id")]),
                      html.Div([icon("truck", t["icon"], 30), html.Span(VEHICLE_LABEL.get(r.vehicle_type, r.vehicle_type))], className="t-art")],
                     className="t-top"),
            html.Div([html.Span(f"{plural(int(r.n), 'pacote', 'pacotes')}, {fmt_num(r.kg)} kg"), b], className="t-foot"),
        ], className="card trip", title=r.trip_id))
    return html.Div(cards, className="grid g-cards")


def risk_list(t: dict) -> html.Section:
    """Pacotes sem packed com CPT vencido ou nas próximas 2 h, do mais urgente para o menos."""
    snap = snapshot_at()
    lim = str(snap + pd.Timedelta(hours=2))
    total = int(q("""SELECT COUNT(*) AS n FROM mart_fct_packages WHERE status IN ('RECEBIDO','INDUZIDO','EM_EHA')
                     AND promised_dispatch_at <= ?""", (lim,))["n"].iloc[0])
    df = q("""SELECT tracking_code, size_class, weight_kg, route_id, status, promised_dispatch_at FROM mart_fct_packages
              WHERE status IN ('RECEBIDO','INDUZIDO','EM_EHA') AND promised_dispatch_at <= ?
              ORDER BY promised_dispatch_at LIMIT 12""", (lim,))
    rows = []
    for r in df.itertuples():
        mins = (pd.Timestamp(r.promised_dispatch_at) - snap).total_seconds() / 60
        when = badge(f"Atrasado {abs(mins) / 60:.0f} h" if mins < -60 else "Atrasado" if mins < 0 else f"Vence em {mins:.0f} min",
                     "bad" if mins < 0 else "warn")
        rows.append(html.Li([
            html.Span(r.size_class, className=f"size s-{r.size_class.lower()}", title=f"Tamanho {r.size_class}"),
            html.Div([html.Div(r.tracking_code, className="code"), html.Div(f"Rota {r.route_id}, {STATUS_WHERE[r.status]}", className="sub")]),
            html.Div(f"{fmt_num(r.weight_kg, 1)} kg", className="kg"), when,
        ], className="list-row"))
    body = html.Ul(rows, className="list") if rows else html.P("Nenhum pacote perto do CPT. A fila está em dia.", className="empty")
    return card("Pacotes que vão perder o CPT", body, t,
                f"Ainda sem packed e com o CPT vencido ou nas próximas 2 horas. Os {min(total, 12)} mais urgentes de {fmt_num(total)}.",
                right=badge(plural(total, "pacote", "pacotes"), "bad" if total else "good"))


def fig_gantt(t: dict) -> go.Figure:
    """Janela de carregamento de cada viagem das últimas 24 h, com a saída programada marcada."""
    snap = snapshot_at()
    # uma barra por viagem (rota do caminhão), da 1ª bipagem de carregamento até a saída; só viagens que saíram nas últimas 24 h
    df = q("""SELECT f.trip_id, r.route_id, r.destination_hub, r.dock, COUNT(*) AS n,
                     MIN(f.last_handover_at) AS load_start, MAX(f.actual_departure) AS dep, MIN(f.scheduled_departure) AS sched
              FROM mart_fct_packages f JOIN mart_dim_route r ON r.route_id = f.trip_route_id
              WHERE f.actual_departure >= ? GROUP BY 1, 2, 3, 4 ORDER BY r.dock DESC""", (str(snap - pd.Timedelta(hours=24)),))
    if df.empty:
        return empty_fig(t, "Nenhuma viagem saiu nas últimas 24 horas.")
    for c in ("load_start", "dep", "sched"):
        df[c] = pd.to_datetime(df[c], format="mixed")
    df["dur_ms"] = (df.dep - df.load_start).dt.total_seconds() * 1000
    df["delay"] = (df.dep - df.sched).dt.total_seconds() / 60
    df["y"] = df.dock + "  " + df.route_id
    fig = go.Figure(go.Bar(
        y=df.y, x=df.dur_ms, base=df.load_start, orientation="h", name="Carregando até a saída", showlegend=False,
        marker=dict(color=t["accent"], cornerradius=8, line=dict(width=0)),
        text=df.destination_hub, textposition="inside", insidetextanchor="start",
        textfont=dict(color=t["accent_ink"], size=11), width=0.66,
        customdata=df[["n", "delay", "trip_id"]].values,
        hovertemplate="%{customdata[2]}<br>Carregou de %{base|%H:%M} até a saída às %{x|%H:%M}"
                      "<br>%{customdata[0]:,} pacotes, %{customdata[1]:.0f} min de atraso<extra></extra>",
    ))
    fig.add_trace(go.Scatter(x=df.sched, y=df.y, mode="markers", name="Saída programada",
                             marker=dict(symbol="line-ns", size=20, line=dict(width=3, color=t["ink"])),
                             hovertemplate="Programada para %{x|%H:%M}<extra></extra>"))
    base_layout(fig, t, height=max(320, 30 * len(df) + 80), legend=True)
    fig.update_layout(hovermode="closest", margin=dict(l=82, r=16, t=30, b=36), bargap=0.3,
                      uniformtext=dict(minsize=9, mode="hide"), legend=dict(orientation="h", y=1.06, x=1, xanchor="right"))
    start = min(df.load_start.min(), snap - pd.Timedelta(hours=24))
    fig.update_xaxes(type="date", tickformat="%H:%M\n%d/%m", showgrid=True, gridcolor=t["grid"],
                     range=[start - pd.Timedelta(minutes=30), snap + pd.Timedelta(minutes=30)])
    fig.update_yaxes(tickfont=dict(color=t["ink"]), showgrid=False)
    return fig


# ---------------------------------------------------------------------------
# Farol: scorecard agrupado por pilar
# ---------------------------------------------------------------------------
def fmt_val(v, unit: str) -> str:
    """Formata um valor de KPI na unidade dele (%, h, min ou número) no padrão brasileiro."""
    if v is None or pd.isna(v):
        return "—"
    if unit == "%":
        return fmt_num(v, 2 if abs(v) < 1 else 1) + "%"
    if unit == "h":
        return fmt_num(v, 1) + " h"
    if unit == "min":
        return fmt_num(v, 0) + " min"
    return fmt_num(v, 0 if abs(v) >= 100 else 2)


def fmt_target(target, direction: str, unit: str) -> str:
    if target is None or pd.isna(target) or direction == "info":
        return "Sem meta"
    return ("≥ " if direction == "higher_better" else "≤ ") + fmt_val(target, unit)


def scorecard(days: int, t: dict) -> html.Div:
    """Página do farol: contagem por status e a tabela dos 26 KPIs agrupada por pilar."""
    df = q("""SELECT kpi_date, kpi_id, kpi_name, pillar, unit, direction, target, value, status FROM mart_kpi_long
              WHERE kpi_date > date((SELECT MAX(kpi_date) FROM mart_kpi_long), ?) ORDER BY pillar, kpi_name, kpi_date""", (f"-{days} day",))
    last = df.kpi_date.max()
    today = df[df.kpi_date == last]
    counts = today.status.value_counts()
    summary = html.Div([
        html.Div([html.Div(lbl, className="m-label"), html.Div([html.Span(str(int(counts.get(s, 0))), className="m-value"),
                                                               badge(f"{STATUS[s][1]} {STATUS[s][2]}", kind)], className="m-row")], className="metric")
        for s, lbl, kind in (("OK", "Dentro da meta", "good"), ("ATENCAO", "Perto da meta", "warn"), ("CRITICO", "Fora da meta", "bad"),
                             ("INFO", "Acompanhamento", "neutral"))
    ], className="metrics")

    groups = []
    for pillar in sorted(df.pillar.unique()):
        sub = df[df.pillar == pillar]
        rows = []
        for _, g in sub.groupby("kpi_id", sort=False):
            cur = g.iloc[-1]
            chip_kind = {"OK": "good", "ATENCAO": "warn", "CRITICO": "bad"}.get(cur.status, "neutral")
            cells = [html.Span(STATUS[r.status][1], className=f"cell st-{r.status.lower()}",
                               title=f"{long_date(r.kpi_date)}: {fmt_val(r.value, r.unit)} ({STATUS[r.status][2]})")
                     for r in g.itertuples()]
            rows.append(html.Tr([
                html.Th(cur.kpi_name, scope="row"),
                html.Td(fmt_target(cur.target, cur.direction, cur.unit), className="num muted"),
                html.Td(fmt_val(cur.value, cur.unit), className="num strong"),
                html.Td(badge(f"{STATUS[cur.status][1]} {STATUS[cur.status][2]}", chip_kind)),
                html.Td(html.Div(cells, className="strip")),
            ]))
        name = pillar.split(". ", 1)[-1]
        groups.append(html.Tbody([html.Tr(html.Th(name, colSpan=5, className="pillar"))] + rows))
    table = html.Div(html.Table([
        html.Thead(html.Tr([html.Th("KPI"), html.Th("Meta", className="num"), html.Th(f"Em {long_date(last)}", className="num"),
                            html.Th("Status"), html.Th(f"Últimos {days} dias")])),
        *groups,
    ], className="scorecard"), className="table-wrap")
    return html.Div([summary, card("Os 26 KPIs avaliados", table, t,
                                   "Agrupados por pilar. Cada quadrado da faixa é um dia; passe o mouse para ver o valor.")])


# ---------------------------------------------------------------------------
# Turnos e pessoas
# ---------------------------------------------------------------------------
SHIFT_METRICS = [  # coluna, rótulo, unidade, maior é melhor
    ("cpt", "Saíram no CPT", "%", True),
    ("pot", "Packed no prazo", "%", True),
    ("prod", "Pacotes por pessoa", "", True),
    ("mis", "Missort", "%", False),
    ("pres", "Presença do time fixo", "%", True),
    ("fila", "Espera até a indução", "h", False),
    ("av", "Avarias da operação por dia", "", False),
    ("spi", "Rituais de segurança feitos", "%", True),
]


def shift_table(days: int, t: dict) -> html.Section:
    """Tabela T1 x T2 x T3 com melhor e pior turno marcados quando a diferença passa de 3%."""
    df = q("""SELECT shift, AVG(cpt_on_time_pct) AS cpt, AVG(packed_on_time_pct) AS pot, AVG(packed_productivity) AS prod,
                     AVG(missort_pct) AS mis, AVG(absenteeism_pct) AS pres, AVG(avg_queue_wait_h) AS fila,
                     SUM(damages_operation) * 1.0 / COUNT(*) AS av, AVG(spi_pct) AS spi
              FROM mart_kpi_shift_daily WHERE shift_date > date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?)
              GROUP BY shift ORDER BY shift""", (f"-{days} day",)).set_index("shift").reindex(SHIFT_ORDER)
    rows = []
    for col, label, unit, higher in SHIFT_METRICS:
        vals = df[col]
        best = vals.idxmax() if higher else vals.idxmin()
        worst = vals.idxmin() if higher else vals.idxmax()
        spread = abs(vals.max() - vals.min()) / max(abs(vals.mean()), 1e-9)
        cells = []
        for s in SHIFT_ORDER:
            v = vals[s]
            txt = fmt_val(v, unit) if unit else fmt_num(v, 1)
            tag = badge("▼ pior", "bad") if s == worst and spread > 0.03 else badge("✔ melhor", "good") if s == best and spread > 0.03 else None
            cells.append(html.Td([html.Span(txt, className="strong" if s == best else ""), tag], className="num"))
        rows.append(html.Tr([html.Th(label, scope="row")] + cells))
    table = html.Div(html.Table([html.Thead(html.Tr([html.Th("")] + [html.Th(f"{s}  {lbl}", className="num") for s, lbl in
                                                                      zip(SHIFT_ORDER, ("06h às 14h", "14h às 22h", "22h às 06h"))])),
                                 html.Tbody(rows)], className="scorecard shifts"), className="table-wrap")
    return card("Comparativo dos turnos", table, t,
                f"Média dos últimos {days} dias. Destacamos o melhor e o pior turno quando a diferença passa de 3%.")


def fig_presence(days: int, t: dict) -> go.Figure:
    """Presença do time fixo por turno, eixo aproximado e faixa da meta."""
    df = q("""SELECT shift_date, shift, absenteeism_pct AS v FROM mart_kpi_shift_daily
              WHERE shift_date > date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?) ORDER BY shift_date""", (f"-{days} day",))
    target = kpi_target("absenteeism_pct", 95)
    fig = go.Figure()
    fig.add_hrect(y0=target, y1=100.5, fillcolor=hex_rgba(t["series"][2], 0.08), line_width=0, layer="below")
    fig.add_hline(y=target, line=dict(color=t["ink2"], dash="dash", width=1),
                  annotation_text=f"meta {target:g}%", annotation_position="top left", annotation_font_color=t["ink2"])
    for i, s in enumerate(SHIFT_ORDER):
        d = df[df["shift"] == s]
        fig.add_trace(go.Scatter(x=d.shift_date, y=d.v, name=s, mode="lines+markers", line=dict(color=t["series"][i], width=2),
                                 marker=dict(size=8, line=dict(color=t["surface"], width=2)),
                                 hovertemplate=f"{s}: %{{y:.1f}}% presentes<extra></extra>"))
    end_labels(fig, df, "shift_date", "v", "shift", SHIFT_ORDER, t, "{:.1f}%")
    lo = min(85.0, float(df.v.min()) - 1) if not df.empty else 85
    base_layout(fig, t, height=320, yaxis_title="% do time fixo presente")
    fig.update_yaxes(range=[lo, 100.5], ticksuffix="%")
    return fig


def fig_headcount(days: int, t: dict) -> go.Figure:
    """Pessoas operando por dia: fixos presentes mais diaristas."""
    df = q("""SELECT shift_date, SUM(hc_present) AS fixos, SUM(daily_workers) AS diaristas FROM mart_kpi_shift_daily
              WHERE shift_date > date((SELECT MAX(shift_date) FROM mart_kpi_shift_daily), ?) GROUP BY 1 ORDER BY 1""", (f"-{days} day",))
    df["share"] = 100 * df.diaristas / (df.fixos + df.diaristas).clip(lower=1)
    fig = go.Figure()
    fig.add_trace(go.Bar(x=df.shift_date, y=df.fixos, name="Time fixo presente", marker=dict(color=t["series"][0], line=dict(color=t["surface"], width=2)),
                         hovertemplate="Fixos presentes: %{y}<extra></extra>"))
    fig.add_trace(go.Bar(x=df.shift_date, y=df.diaristas, name="Diaristas", marker=dict(color=t["series"][1], line=dict(color=t["surface"], width=2)),
                         customdata=df.share, hovertemplate="Diaristas: %{y} (%{customdata:.0f}% do time)<extra></extra>"))
    # rótulo só onde a dependência de diarista salta (campanha), nunca em todas as barras
    for r in df[df.share >= 20].itertuples():
        fig.add_annotation(x=r.shift_date, y=r.fixos + r.diaristas, text=f"{r.share:.0f}%", showarrow=False, yshift=10,
                           font=dict(color=t["ink"], size=11))
    fig.update_layout(barmode="stack")
    return base_layout(fig, t, height=320, yaxis_title="pessoas operando no dia")


# ---------------------------------------------------------------------------
# Frota, EHA e sellers
# ---------------------------------------------------------------------------
STAGE_LABEL = {"FIRST_MILE": "First mile", "INBOUND": "Recebimento", "ESTEIRA": "Esteiras", "EHA": "EHA", "DOCA": "Doca",
               "OUTBOUND": "Expedição", "INDUCAO": "Indução", "INDETERMINADO": "Indeterminada", "NAO_CLASSIFICADO": "Ainda sem classificação"}


def fig_eha_stage(days: int, t: dict) -> go.Figure:
    """Casos de EHA por etapa do processo, empilhados por responsável."""
    df = q("""SELECT process_stage, responsibility, SUM(cases) AS n FROM mart_eha_breakdown
              WHERE opened_date > date((SELECT MAX(opened_date) FROM mart_eha_breakdown), ?) GROUP BY 1, 2""", (f"-{days} day",))
    if df.empty:
        return empty_fig(t, "Nenhum caso de EHA no período.")
    df["stage"] = df.process_stage.map(lambda s: STAGE_LABEL.get(s, str(s).replace("_", " ").capitalize()))
    order = df.groupby("stage").n.sum().sort_values().index.tolist()
    fig = go.Figure()
    for i, r in enumerate(RESP_ORDER):
        d = df[df.responsibility == r].set_index("stage").reindex(order)
        fig.add_trace(go.Bar(y=order, x=d.n.fillna(0), name=RESP_LABEL[r], orientation="h",
                             marker=dict(color=t["series"][i], line=dict(color=t["surface"], width=2)),
                             hovertemplate=f"%{{y}}: %{{x:.0f}} casos de {RESP_LABEL[r].lower()}<extra></extra>"))
    totals = df.groupby("stage").n.sum().reindex(order)
    fig.add_trace(go.Scatter(y=order, x=totals, mode="text", text=[fmt_num(v) for v in totals], textposition="middle right",
                             textfont=dict(color=t["ink"]), showlegend=False, hoverinfo="skip"))
    fig.update_layout(barmode="stack")
    base_layout(fig, t, height=max(300, 42 * len(order) + 90))
    fig.update_layout(hovermode="closest", margin=dict(l=110, r=50, t=30, b=40))
    fig.update_yaxes(tickfont=dict(color=t["ink"]))
    fig.update_xaxes(title="casos abertos na EHA")
    return fig


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
PAGES = {
    "visao": ("Visão da operação", "Onde os pacotes estão, quais rotas rodam vazias e o que vai perder o CPT."),
    "farol": ("Farol dos 26 KPIs", "Cada KPI avaliado contra a meta, dia a dia. Passe o mouse num quadrado para ver valor e meta."),
    "turnos": ("Turnos e pessoas", "A noite roda enxuta e no limite: produz mais por pessoa, mas erra mais, falta mais e perde CPT."),
    "frota": ("Frota, EHA e sellers", "Ocupação por rota, avarias por responsável e os sellers que mais geram exceção."),
    "tabela": ("Dados", "Os números por trás do farol, dia a dia, para conferir ou levar para a planilha."),
}
DEFAULT_THEME = os.environ.get("DASH_THEME") if os.environ.get("DASH_THEME") in THEMES else "light"

app = Dash(__name__, title="SOC Flow", suppress_callback_exceptions=True,
           external_stylesheets=["https://fonts.googleapis.com/css2?family=Hanken+Grotesk:wght@300;400;500;600&display=swap"])
app.layout = html.Div(id="root", className=f"app theme-{DEFAULT_THEME}", children=[
    dcc.Location(id="url", refresh=False),
    html.Nav([
        html.Div([html.Div(className="brand-mark"), "SOC Flow"], className="brand"),
        dcc.RadioItems(id="tab", value="visao", className="pills nav", labelClassName="pill", inputClassName="pill-input",
                       options=[{"label": lbl, "value": v} for v, lbl in
                                (("visao", "Visão"), ("farol", "Farol"), ("turnos", "Turnos e pessoas"),
                                 ("frota", "Frota, EHA e sellers"), ("tabela", "Dados"))]),
        html.Div([
            dcc.RadioItems(id="days", value=14, className="pills seg", labelClassName="pill", inputClassName="pill-input",
                           options=[{"label": f"{d} dias", "value": d} for d in (7, 14, 30)]),
            dcc.RadioItems(id="theme", value=DEFAULT_THEME, className="pills seg", labelClassName="pill", inputClassName="pill-input",
                           options=[{"label": "Claro", "value": "light"}, {"label": "Escuro", "value": "dark"}]),
        ], className="top-tools"),
    ], className="topbar"),
    html.Main(id="content"),
    html.Footer("Dados sintéticos, sem nenhum dado real de empresa.", className="foot"),
    dcc.Interval(id="tick", interval=5 * 60 * 1000),
])


@app.callback(Output("tab", "value", allow_duplicate=True), Output("theme", "value"), Input("url", "search"),
              prevent_initial_call="initial_duplicate")
def from_url(search):
    """?tab=turnos&tema=escuro abre direto na página: link compartilhável e útil para TV na operação."""
    qs = parse_qs((search or "").lstrip("?"))
    tab = qs.get("tab", [None])[0]
    theme = {"escuro": "dark", "dark": "dark", "claro": "light", "light": "light"}.get(qs.get("tema", [""])[0])
    return (tab if tab in PAGES else no_update), (theme or no_update)


@app.callback(Output("tab", "value", allow_duplicate=True), Input("back", "n_clicks"), prevent_initial_call=True)
def go_back(n):
    return "visao" if n else no_update


@app.callback(Output("tab", "value", allow_duplicate=True), Input("to-farol", "n_clicks"), prevent_initial_call=True)
def go_farol(n):
    return "farol" if n else no_update


@app.callback(Output("content", "children"), Output("root", "className"),
              Input("tab", "value"), Input("days", "value"), Input("theme", "value"), Input("tick", "n_intervals"))
def render(tab: str, days: int, theme: str, _):
    """Monta a página da aba escolhida. Tudo é lido dos marts a cada troca de aba, período ou tema."""
    t = THEMES[theme]
    cls = f"app theme-{theme}"
    if not marts_ready():
        return html.P("Os dados ainda não foram publicados. Rode python scripts/run_pipeline.py e recarregue a página.", className="empty"), cls
    pub = q("SELECT MAX(published_at) AS p FROM mart__publish_log")["p"].iloc[0]
    head = page_head(tab, t, pub, closed_day())

    if tab == "visao":
        body = html.Div([
            metric_strip(t),
            html.Div([card("Onde os pacotes estão agora", floor_plan(t), t, cls="hero"), load_planning(t)], className="grid g-hero"),
            trip_cards(t),
            html.Div([risk_list(t),
                      card("Docas nas últimas 24 horas", graph(fig_gantt(t)), t,
                           "Cada barra vai do primeiro pacote carregado até a saída do caminhão. O traço vertical é a saída programada.")],
                     className="grid g-bottom"),
            html.Div([
                card("Backlog hora a hora", graph(fig_backlog(t)), t, "Pacotes recebidos que ainda não foram triados, nos últimos 7 dias."),
                card("Saíram no CPT, por turno", graph(fig_shift_lines("cpt_on_time_pct", "% no CPT prometido", days, t)), t,
                     "Turno em que o pacote foi recebido. CPT vencido sem expedição conta como falha."),
            ], className="grid g-2"),
            html.Div([
                card("Lead times", graph(fig_lead_times(days, t)), t, "Horas da chegada ou do recebimento até o packed, média do dia."),
                card("Avarias por responsável", graph(fig_eha_resp(days, t)), t, "Casos de avaria e embalagem abertos na EHA por dia."),
            ], className="grid g-2"),
        ])
    elif tab == "farol":
        body = scorecard(days, t)
    elif tab == "turnos":
        body = html.Div([
            shift_table(days, t),
            html.Div([
                card("Presença do time fixo", graph(fig_presence(days, t)), t,
                     "Quanto do time fixo apto veio trabalhar, por turno. A faixa verde é a zona dentro da meta."),
                card("Quem operou cada dia", graph(fig_headcount(days, t)), t,
                     "Pessoas do time fixo e diaristas somando os três turnos. O número aparece quando diarista passa de 20% do time."),
            ], className="grid g-2"),
            html.Div([
                card("Produtividade por turno", graph(fig_shift_lines("packed_productivity", "pacotes por pessoa", days, t)), t,
                     "Pacotes com packed divididos pelas pessoas operando no turno."),
                card("Missort por turno", graph(fig_shift_lines("missort_pct", "% das triagens", days, t, "{:.2f}%")), t,
                     "Pacotes triados para a rota errada e pegos antes de sair."),
            ], className="grid g-2"),
        ])
    elif tab == "frota":
        body = html.Div([
            html.Div([
                card("Ocupação por rota", graph(fig_opr_routes(days, t)), t, "Média do período. Abaixo da meta, a rota está pagando caminhão para levar ar."),
                card("Onde a exceção acontece", graph(fig_eha_stage(days, t)), t, "Casos abertos na EHA por etapa do processo e por quem responde por eles."),
            ], className="grid g-2"),
            html.Div([
                card("Sellers que mais geram exceção", graph(fig_sellers(t)), t, "Embalagem, etiqueta e peso de responsabilidade do seller, por 10 mil pacotes."),
                card("Tamanho declarado e medido", graph(fig_share(t)), t, "O que o seller informou contra o que a cubagem mediu, no último dia."),
            ], className="grid g-2"),
        ])
    else:
        body = data_grid(days, t)
    return html.Div([head, body]), cls


# ---------------------------------------------------------------------------
# Dados: KPIs x dias, legível e exportável
# ---------------------------------------------------------------------------
def data_grid(days: int, t: dict) -> html.Section:
    """Página de dados: KPIs nas linhas, dias nas colunas (mais recente primeiro), exportável em CSV."""
    df = q("""SELECT kpi_date, kpi_id, kpi_name, pillar, unit, direction, target, value, status FROM mart_kpi_long
              WHERE kpi_date > date((SELECT MAX(kpi_date) FROM mart_kpi_long), ?)""", (f"-{days} day",))
    dates = sorted(df.kpi_date.unique(), reverse=True)  # mais recente primeiro: aparece sem rolar
    head = html.Thead(html.Tr([html.Th("KPI", className="sticky c1"), html.Th("Meta", className="sticky c2 num")] +
                              [html.Th(f"{pd.Timestamp(d).day} {MONTHS[pd.Timestamp(d).month - 1][:3]}", className="num") for d in dates]))
    bodies = []
    for pillar in sorted(df.pillar.unique()):
        sub = df[df.pillar == pillar]
        rows = [html.Tr(html.Th(pillar.split(". ", 1)[-1], colSpan=2, className="pillar sticky c1"))]
        for kid, g in sub.groupby("kpi_id", sort=False):
            first = g.iloc[0]
            by_day = g.set_index("kpi_date")
            cells = []
            for d in dates:
                if d not in by_day.index:
                    cells.append(html.Td("—", className="num"))
                    continue
                r = by_day.loc[d]
                st = r.status if r.status in STATUS else "SEM_DADO"
                mark = STATUS[st][1] if st in ("ATENCAO", "CRITICO") else ""
                cells.append(html.Td([html.Span(mark, className="mk"), fmt_val(r.value, r.unit)], className=f"num v st-{st.lower()}",
                                     title=f"{first.kpi_name} em {long_date(d)}: {STATUS[st][2]}"))
            rows.append(html.Tr([html.Th(first.kpi_name, scope="row", className="sticky c1"),
                                 html.Td(fmt_target(first.target, first.direction, first.unit), className="sticky c2 num muted")] + cells))
        bodies.append(html.Tbody(rows))
    grid = html.Div(html.Table([head, *bodies], className="datagrid"), className="datagrid-wrap", tabIndex="0",
                    **{"aria-label": "Tabela de KPIs por dia, role para os lados para ver dias anteriores"})
    actions = html.Div([html.Button("Baixar CSV", id="dl-btn", className="btn"), dcc.Download(id="dl")], className="card-actions")
    return card("KPIs dia a dia", grid, t,
                f"Os 26 KPIs nos últimos {days} dias, do mais recente para o mais antigo. ▲ perto da meta, ✖ fora da meta.",
                right=actions)


@app.callback(Output("dl", "data"), Input("dl-btn", "n_clicks"), prevent_initial_call=True)
def download_csv(n):
    if not n:
        return no_update
    df = q("SELECT * FROM mart_kpi_daily ORDER BY kpi_date DESC")
    return dcc.send_data_frame(df.to_csv, "soc_kpis_diarios.csv", index=False, sep=";", decimal=",", encoding="utf-8-sig")


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=int(os.environ.get("DASH_PORT", 8050)))
