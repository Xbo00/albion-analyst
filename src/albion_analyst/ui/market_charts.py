"""Gráficos de ventas agregadas y de extremos de órdenes observados en Europa."""

import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from albion_analyst.analytics.data_quality import HistoryPoint

_PRICE = "#147E78"
_VOLUME = "#528AC2"
_CAUTION = "#D87916"
_PARTIAL = "#9672C4"


def _utc(value: datetime | str) -> datetime:
    """Convierte a UTC antes de que el navegador interprete las fechas de Plotly."""
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _style(fig: go.Figure, title: str, height: int) -> None:
    fig.update_layout(
        title=dict(text=title, x=0, font_size=16),
        height=height,
        margin=dict(l=12, r=16, t=55, b=10),
        separators=", ",
        hovermode="closest",
        legend=dict(orientation="h", x=0, y=-0.24, yanchor="top"),
    )
    fig.update_xaxes(type="date", automargin=True, showgrid=False)
    fig.update_yaxes(automargin=True, separatethousands=True, zeroline=False)


def _positive(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) and value > 0 else None


def _tooltip(point: HistoryPoint | None) -> str:
    if point is None:
        return ""
    original = f"{point.price:,.2f} de plata · {point.volume:,} uds."
    original = original.replace(",", " ").replace(".", ",")
    note = f"<br>{point.reason}" if point.reason else ""
    return f"Original · {original}{note}"


def history_chart(
    slots: list[tuple[datetime, HistoryPoint | None]], hours: int, show_raw: bool = False,
) -> go.Figure:
    """Mantiene la rejilla UTC completa. Los puntos singulares se muestran aislados."""
    if hours not in (1, 24):
        raise ValueError("La periodicidad debe ser de 1 o 24 horas.")
    if not any(point is not None for _, point in slots):
        return go.Figure()

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.65, 0.35],
                        vertical_spacing=0.07)
    times = [_utc(t) for t, _ in slots]
    points = [p for _, p in slots]
    prices: list[float | None] = []
    volumes: list[float | None] = []
    colors: list[str] = []
    special: dict[str, list[tuple[int, float]]] = defaultdict(list)

    for i, p in enumerate(points):
        price = volume = None
        color = _VOLUME
        if p is not None:
            if show_raw or not p.partial:
                price = _positive(p.price if show_raw else p.clean_price)
                volume = _positive(p.volume if show_raw else p.clean_volume)
            if p.partial:
                color = _PARTIAL
                if not show_raw:
                    # Indicar el intervalo sin atribuirle una altura artificial.
                    fig.add_annotation(x=times[i], y=1, xref="x", yref="paper", xanchor="right",
                                       text="En curso", showarrow=False, font_color=color)
            elif p.clean_volume is not None and p.clean_volume != p.volume:
                color = _CAUTION
            if p.outlier and price is None and not show_raw:
                fig.add_annotation(x=times[i], y=1, xref="x", yref="paper", text="×",
                                   hovertext="Precio atípico excluido", showarrow=False,
                                   font=dict(color=_CAUTION, size=18))
            if price is not None and (p.outlier or p.partial or p.regime_change):
                group = "partial" if p.partial else "outlier" if p.outlier else "regime"
                special[group].append((i, price))
                price = None  # La línea no atraviesa saltos confirmados ni anomalías.
        prices.append(price)
        volumes.append(volume)
        colors.append(color)

    notes = [_tooltip(p) for p in points]
    stamp = "Inicio · %{x|%d/%m/%Y %H:%M} UTC<br>"
    hover = stamp + "%{y:,.2f} de plata por unidad<br>%{text}<extra></extra>"
    if any(v is not None for v in prices):
        fig.add_trace(go.Scatter(
            x=times, y=prices, text=notes, name="Precio medio", mode="lines+markers",
            connectgaps=False, line=dict(color=_PRICE, width=2), marker_size=5,
            hovertemplate=hover,
        ), row=1, col=1)

    labels = {
        "partial": ("En curso", _PARTIAL, "square-open"),
        "outlier": ("Precio atípico" if show_raw else "Precio acotado", _CAUTION, "diamond"),
        "regime": ("Cambio de nivel", _VOLUME, "triangle-up"),
    }
    for kind, marks in special.items():
        label, color, symbol = labels[kind]
        fig.add_trace(go.Scatter(
            x=[times[i] for i, _ in marks], y=[value for _, value in marks],
            text=[notes[i] for i, _ in marks], mode="markers", name=label,
            marker=dict(symbol=symbol, size=10, color=color, line_width=1.5),
            hovertemplate=hover,
        ), row=1, col=1)

    if any(v is not None for v in volumes):
        fig.add_trace(go.Bar(
            x=times, y=volumes, text=notes, textposition="none", name="Volumen",
            marker_color=colors, width=hours * 3_600_000 * 0.78,
            hovertemplate=stamp + "%{y:,.2~f} unidades<br>%{text}<extra></extra>",
        ), row=2, col=1)

    period = "hora" if hours == 1 else "día"
    mode = "datos originales" if show_raw else "serie depurada"
    if not fig.data:
        # Solo puede haber un período sin cerrar o registros sin valores válidos.
        fig.update_xaxes(visible=False)
        fig.update_yaxes(visible=False)
        fig.add_annotation(x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
                           text="Sin valores válidos en esta vista")
        _style(fig, f"Ventas por {period} · {mode}", 165)
        return fig
    _style(fig, f"Ventas por {period} · {mode}", 465)
    margin = timedelta(hours=hours / 2)
    fig.update_xaxes(range=[times[0] - margin, times[-1] + margin],
                     tickformat="%d/%m/%y" if hours == 24 else "%d/%m<br>%H:%M")
    fig.update_xaxes(title_text="Inicio del período · UTC", row=2, col=1)
    fig.update_yaxes(title_text="Plata por unidad", row=1, col=1)
    fig.update_yaxes(title_text="Unidades", rangemode="tozero", row=2, col=1)
    return fig


def snapshots_chart(rows: list[dict]) -> go.Figure:
    """Representa ofertas brutas por hora de observación. Recapturar no es una nueva oferta."""
    fig = go.Figure()
    fields = (
        ("sell_price_min", "Venta mínima", _PRICE, "circle", True),
        ("buy_price_max", "Compra máxima", _VOLUME, "diamond", True),
        ("sell_price_max", "Venta máxima", _CAUTION, "triangle-up-open", False),
        ("buy_price_min", "Compra mínima", _PARTIAL, "triangle-down-open", False),
    )
    for field, name, color, symbol, primary in fields:
        seen: dict[tuple[datetime, int], set[datetime]] = defaultdict(set)
        for row in rows:
            value = row.get(field)
            stamp = row.get(field + "_date")
            if not stamp or not row.get("captured_at") or _positive(value) is None:
                continue
            try:
                observed, captured = _utc(stamp), _utc(row["captured_at"])
            except ValueError:
                # Sin fecha válida no se puede situar la observación en la gráfica.
                continue
            if observed.year > 1 and observed <= captured:
                seen[observed, value].add(captured)
        if not seen:
            continue
        keys = sorted(seen)
        custom = [
            (f"{min(seen[k]):%d/%m/%Y %H:%M:%S}", f"{max(seen[k]):%d/%m/%Y %H:%M:%S}", len(seen[k]))
            for k in keys
        ]
        fig.add_trace(go.Scatter(
            x=[t for t, _ in keys], y=[v for _, v in keys], mode="markers", name=name,
            visible=True if primary else "legendonly",
            marker=dict(size=10, symbol=symbol, color=color, line_width=1.5),
            customdata=custom,
            hovertemplate=(
                f"<b>{name}</b> · " + "%{y:,.0f} de plata<br>"
                "Observación · %{x|%d/%m/%Y %H:%M:%S} UTC<br>"
                "Primera captura · %{customdata[0]} UTC<br>"
                "Última captura · %{customdata[1]} UTC<br>"
                "Capturas distintas · %{customdata[2]}<extra></extra>"
            ),
        ))
    if not fig.data:
        return fig
    # Una fuente puede ofrecer únicamente los extremos secundarios.
    if not any(trace.visible is True for trace in fig.data):
        fig.update_traces(visible=True)
    _style(fig, "Ofertas observadas · datos brutos", 365)
    fig.update_xaxes(title_text="Hora de observación · UTC", tickformat="%d/%m/%y<br>%H:%M")
    fig.update_yaxes(title_text="Plata por unidad")
    return fig
