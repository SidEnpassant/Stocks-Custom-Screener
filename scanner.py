"""Daily NSE scanner: 2 of 3 Supertrends green + 3rd about to flip, price about to break above the Ichimoku cloud.
Free data: NSE equity list + Yahoo Finance (yfinance). Results -> results.csv and (optionally) Telegram.
This is a screener, not advice: always check the chart yourself."""
import io, os, sys
import numpy as np, pandas as pd, requests, yfinance as yf

# ---- settings (edit to taste) ----
SUPERTRENDS = [(10, 1), (11, 2), (12, 3)]   # (ATR period, multiplier), the common "3 Supertrend" setup
NEAR_PCT = 3.0          # "soon": price within this % of the red Supertrend line / cloud top
MIN_PRICE = 20          # skip penny stocks (₹)
MIN_TURNOVER_CR = 1.0   # skip illiquid stocks: 20-day avg daily turnover in ₹ crore
TOP_N = 25              # how many to send on Telegram
UA = {"User-Agent": "Mozilla/5.0"}


def nse_symbols():
    url = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
    df = pd.read_csv(io.StringIO(requests.get(url, headers=UA, timeout=30).text))
    df.columns = df.columns.str.strip()
    return sorted(df.loc[df["SERIES"].str.strip() == "EQ", "SYMBOL"].str.strip())


def supertrend(h, l, c, period, mult):
    """TradingView-style Supertrend. Returns (line, is_green) arrays."""
    tr = np.maximum(h - l, np.maximum(abs(h - np.roll(c, 1)), abs(l - np.roll(c, 1))))
    tr[0] = h[0] - l[0]
    atr = pd.Series(tr).ewm(alpha=1 / period, adjust=False).mean().to_numpy()  # Wilder's RMA
    hl2 = (h + l) / 2
    up, dn = hl2 - mult * atr, hl2 + mult * atr
    green = np.ones(len(c), bool)
    for i in range(1, len(c)):
        if c[i - 1] > up[i - 1]: up[i] = max(up[i], up[i - 1])
        if c[i - 1] < dn[i - 1]: dn[i] = min(dn[i], dn[i - 1])
        green[i] = c[i] > dn[i - 1] if not green[i - 1] else c[i] >= up[i - 1]
    return np.where(green, up, dn), green


def ichimoku(df):
    h, l = df["High"], df["Low"]
    mid = lambda n: (h.rolling(n).max() + l.rolling(n).min()) / 2
    tenkan, kijun, span_b = mid(9), mid(26), mid(52)
    span_a = (tenkan + kijun) / 2
    # cloud plotted at today = spans computed 26 bars ago; "future" cloud = today's spans
    return dict(tenkan=tenkan.iloc[-1], kijun=kijun.iloc[-1],
                top=max(span_a.iloc[-27], span_b.iloc[-27]), bottom=min(span_a.iloc[-27], span_b.iloc[-27]),
                future_bull=span_a.iloc[-1] > span_b.iloc[-1])


def analyse(sym, df):
    df = df.dropna()
    if len(df) < 120: return None
    h, l, c, v = (df[k].to_numpy(float) for k in ("High", "Low", "Close", "Volume"))
    price = c[-1]
    if price < MIN_PRICE or (c[-20:] * v[-20:]).mean() / 1e7 < MIN_TURNOVER_CR: return None

    sts = [supertrend(h, l, c, p, m) for p, m in SUPERTRENDS]
    greens = [g[-1] for _, g in sts]
    if sum(greens) != 2: return None                    # need exactly 2 green
    red_line = next(line[-1] for line, g in sts if not g[-1])
    st_gap = (red_line - price) / price * 100           # % rise needed to turn the 3rd green
    if st_gap > NEAR_PCT: return None

    ich = ichimoku(df)
    cloud_gap = (ich["top"] - price) / price * 100      # % rise needed to clear the cloud (<=0: already above)
    broke_recently = cloud_gap <= 0 and (c[-4:-1] <= ich["top"]).any()
    if not (0 < cloud_gap <= NEAR_PCT or broke_recently): return None

    vol_surge = v[-1] / v[-21:-1].mean()
    upside = (h[-63:].max() - price) / price * 100      # room back to 3-month high
    atr_pct = (pd.Series(h - l).rolling(14).mean().iloc[-1]) / price * 100
    # shortcut: heuristic rank (closer to both triggers, volume, bullish momentum, volatility), tune after you see results
    score = (NEAR_PCT - st_gap) + (NEAR_PCT - max(cloud_gap, 0)) + min(vol_surge, 3) \
            + (ich["tenkan"] > ich["kijun"]) + ich["future_bull"] + min(atr_pct, 5) / 2
    return dict(symbol=sym, price=round(price, 2), st_gap_pct=round(st_gap, 2), cloud_gap_pct=round(cloud_gap, 2),
                tk_bull=bool(ich["tenkan"] > ich["kijun"]), future_cloud_bull=bool(ich["future_bull"]),
                vol_surge=round(vol_surge, 2), upside_3m_high_pct=round(upside, 1), atr_pct=round(atr_pct, 2),
                score=round(score, 2), chart=f"https://www.tradingview.com/chart/?symbol=NSE:{sym}")


def scan(symbols):
    hits = []
    for i in range(0, len(symbols), 200):
        chunk = symbols[i:i + 200]
        data = yf.download([s + ".NS" for s in chunk], period="1y", interval="1d", group_by="ticker",
                           auto_adjust=False, threads=True, progress=False)
        for s in chunk:
            try:
                r = analyse(s, data[s + ".NS"])
                if r: hits.append(r)
            except Exception as e:                      # one bad ticker shouldn't kill the scan
                print(f"skip {s}: {e}", file=sys.stderr)
        print(f"scanned {min(i + 200, len(symbols))}/{len(symbols)}, hits so far {len(hits)}")
    return pd.DataFrame(hits).sort_values("score", ascending=False) if hits else pd.DataFrame()


def telegram(df):
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat): return print("Telegram not configured; skipping message")
    if df.empty:
        text = "NSE scan: no stocks matched today."
    else:
        lines = [f"<b>NSE scan: {len(df)} matches</b> (ST gap / cloud gap / vol×)"]
        for r in df.head(TOP_N).itertuples():
            lines.append(f'<a href="{r.chart}">{r.symbol}</a> ₹{r.price} | {r.st_gap_pct}% / {r.cloud_gap_pct}% / {r.vol_surge}x')
        text = "\n".join(lines)
    requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30,
                  data=dict(chat_id=chat, text=text, parse_mode="HTML", disable_web_page_preview=True)).raise_for_status()


if __name__ == "__main__":
    syms = sys.argv[1:] or nse_symbols()                # pass symbols to test a few: python scanner.py TCS INFY
    out = scan(syms)
    out.to_csv("results.csv", index=False)
    print(out.head(TOP_N).to_string(index=False) if not out.empty else "No matches today.")
    telegram(out)
