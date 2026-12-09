"""Plotly candlestick chart with the three Supertrends and the cloud (spec 12, page 2).

The Supertrend lines are drawn as one trace per colour run rather than one trace per
line: a Supertrend changes colour mid-series, and a single trace can only have one
colour. Breaking at each flip is what makes the chart match TradingView's look.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from scanner import indicators as I
from scanner.config import CFG

GREEN = "#26a69a"
RED = "#ef5350"
CLOUD_GREEN = "rgba(38, 166, 154, 0.18)"
CLOUD_RED = "rgba(239, 83, 80, 0.18)"
TENKAN = "#2962ff"
KIJUN = "#b71c1c"


def _colour_runs(dates: list, values: np.ndarray, green: np.ndarray) -> list[tuple]:
    """Split a line into consecutive same-colour runs, overlapping by one point.

    The overlap keeps the line continuous across a flip instead of leaving a gap.
    """
    runs: list[tuple] = []
    start = None
    for i in range(len(values)):
        if not np.isfinite(values[i]):
            if start is not None:
                runs.append((start, i - 1, bool(green[i - 1])))
                start = None
            continue
        if start is None:
            start = i
        elif bool(green[i]) != bool(green[i - 1]):
            runs.append((start, i, bool(green[i - 1])))
            start = i
    if start is not None:
        runs.append((start, len(values) - 1, bool(green[-1])))
    return runs


def stock_chart(history: pd.DataFrame, *, months: int = 12,
                show_lines: bool = False, match_dates: list | None = None) -> go.Figure:
    """Candles, the three Supertrends, the shaded cloud and volume.

    Indicators are computed on the WHOLE history and only the tail is drawn, so the
    values on screen are the same ones the scan used -- truncating first would change
    the Supertrend bands.
    """
    high = history["high"].to_numpy(dtype="float64")
    low = history["low"].to_numpy(dtype="float64")
    close = history["close"].to_numpy(dtype="float64")
    trio = I.supertrend_trio(high, low, close)
    ich = I.ichimoku(high, low, close)

    bars = min(len(history), max(40, int(months * 21)))
    first = len(history) - bars
    dates = list(history["date"])[first:]

    figure = go.Figure()
    figure.add_trace(
        go.Candlestick(
            x=dates, open=history["open"].to_numpy()[first:], high=high[first:],
            low=low[first:], close=close[first:], name="Price",
            increasing_line_color=GREEN, decreasing_line_color=RED, yaxis="y",
        )
    )

    # the cloud: one filled band, split where it changes colour
    top = ich.cloud_top[first:]
    bottom = ich.cloud_bottom[first:]
    a = ich.cloud_a[first:]
    b = ich.cloud_b[first:]
    bullish = a >= b
    for want_green in (True, False):
        upper = np.where(bullish == want_green, top, np.nan)
        lower = np.where(bullish == want_green, bottom, np.nan)
        if not np.isfinite(upper).any():
            continue
        figure.add_trace(go.Scatter(x=dates, y=lower, line={"width": 0},
                                    showlegend=False, hoverinfo="skip", yaxis="y"))
        figure.add_trace(
            go.Scatter(x=dates, y=upper, fill="tonexty", line={"width": 0},
                       fillcolor=CLOUD_GREEN if want_green else CLOUD_RED,
                       name="Cloud" if want_green else None,
                       showlegend=want_green, hoverinfo="skip", yaxis="y")
        )

    for n, st in enumerate(trio, start=1):
        length, factor = CFG.supertrend.trio[n - 1]
        label = f"ST({int(length)},{factor:g})"
        values = st.line[first:]
        greens = st.green[first:]
        shown = False
        for begin, end, is_green in _colour_runs(dates, values, greens):
            figure.add_trace(
                go.Scatter(
                    x=dates[begin:end + 1], y=values[begin:end + 1], mode="lines",
                    line={"color": GREEN if is_green else RED, "width": 1.4},
                    name=label, legendgroup=label, showlegend=not shown,
                    hovertemplate=f"{label} %{{y:.2f}}<extra></extra>", yaxis="y",
                )
            )
            shown = True

    if show_lines:
        for values, colour, label in ((ich.tenkan, TENKAN, "Tenkan"),
                                      (ich.kijun, KIJUN, "Kijun")):
            figure.add_trace(
                go.Scatter(x=dates, y=values[first:], mode="lines", name=label,
                           line={"color": colour, "width": 1}, yaxis="y")
            )

    # markers: Supertrend flips, cloud breakouts and past match dates
    flips_x, flips_y, flips_text = [], [], []
    for n, st in enumerate(trio, start=1):
        for i in range(max(1, first), len(close)):
            if st.bars_since_flip[i] == 0 and np.isfinite(st.line[i]):
                flips_x.append(history["date"].iloc[i])
                flips_y.append(low[i] * 0.985 if st.green[i] else high[i] * 1.015)
                flips_text.append(f"ST{n} {'green' if st.green[i] else 'red'}")
    if flips_x:
        figure.add_trace(
            go.Scatter(x=flips_x, y=flips_y, mode="markers", name="ST flip",
                       marker={"symbol": "triangle-up", "size": 7, "color": "#8e8e8e"},
                       text=flips_text, hovertemplate="%{text}<extra></extra>", yaxis="y")
        )

    breakouts = [history["date"].iloc[i] for i in range(max(1, first), len(close))
                 if np.isfinite(ich.cloud_top[i]) and close[i] > ich.cloud_top[i]
                 and close[i - 1] <= ich.cloud_top[i - 1]]
    if breakouts:
        lookup = dict(zip(history["date"], high))
        figure.add_trace(
            go.Scatter(x=breakouts, y=[lookup[d] * 1.03 for d in breakouts],
                       mode="markers", name="Cloud breakout",
                       marker={"symbol": "star", "size": 9, "color": "#ffa000"},
                       yaxis="y")
        )

    if match_dates:
        lookup = dict(zip(history["date"], low))
        shown = [d for d in match_dates if d in lookup and d >= dates[0]]
        if shown:
            figure.add_trace(
                go.Scatter(x=shown, y=[lookup[d] * 0.96 for d in shown], mode="markers",
                           name="Past match",
                           marker={"symbol": "diamond", "size": 8, "color": "#7e57c2"},
                           yaxis="y")
            )

    volume = pd.to_numeric(history["volume"], errors="coerce").to_numpy(dtype="float64")
    figure.add_trace(
        go.Bar(x=dates, y=volume[first:], name="Volume", yaxis="y2",
               marker={"color": ["rgba(38,166,154,0.5)" if c >= o else "rgba(239,83,80,0.5)"
                                 for c, o in zip(close[first:],
                                                 history["open"].to_numpy()[first:])]})
    )

    figure.update_layout(
        height=620, margin={"l": 10, "r": 10, "t": 30, "b": 10},
        xaxis={"rangeslider": {"visible": False}, "type": "date"},
        yaxis={"domain": [0.26, 1.0], "title": "Price", "side": "right"},
        yaxis2={"domain": [0.0, 0.2], "title": "Volume", "side": "right"},
        legend={"orientation": "h", "y": 1.02, "x": 0},
        hovermode="x unified", dragmode="pan",
    )
    return figure


def equity_chart(equity: pd.DataFrame) -> go.Figure:
    """Simulation equity against the Nifty, plus the drawdown underneath (spec 12, page 6)."""
    figure = go.Figure()
    figure.add_trace(go.Scatter(x=equity["date"], y=equity["equity"], name="Strategy",
                                line={"color": TENKAN, "width": 1.8}))
    if "nifty_equity" in equity.columns and equity["nifty_equity"].notna().any():
        figure.add_trace(go.Scatter(x=equity["date"], y=equity["nifty_equity"],
                                    name="Nifty 50 buy and hold",
                                    line={"color": "#8e8e8e", "width": 1.4,
                                          "dash": "dot"}))
    values = equity["equity"].to_numpy(dtype="float64")
    peaks = np.maximum.accumulate(values)
    with np.errstate(divide="ignore", invalid="ignore"):
        drawdown = (values - peaks) / peaks * 100.0
    figure.add_trace(go.Scatter(x=equity["date"], y=drawdown, name="Drawdown %",
                                yaxis="y2", fill="tozeroy", line={"color": RED,
                                                                  "width": 0.8}))
    figure.update_layout(
        height=460, margin={"l": 10, "r": 10, "t": 30, "b": 10},
        yaxis={"domain": [0.32, 1.0], "title": "Capital (Rs)"},
        yaxis2={"domain": [0.0, 0.26], "title": "Drawdown %"},
        legend={"orientation": "h", "y": 1.02, "x": 0}, hovermode="x unified",
    )
    return figure
