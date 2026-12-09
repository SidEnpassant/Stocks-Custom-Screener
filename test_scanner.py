"""Offline self-check with synthetic prices (no internet needed): python test_scanner.py"""
import numpy as np, pandas as pd
import scanner as s

n = 250
# long downtrend, then a recovery: fast Supertrends flip green first, slow one still red
c = np.r_[np.linspace(200, 120, 200), np.linspace(120, 131, 50)]
df = pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": np.full(n, 1e6)})

line, green = s.supertrend(*(df[k].to_numpy() for k in ("High", "Low", "Close")), 10, 1)
assert not green[150] and green[-1], "fast Supertrend should be red in the downtrend and green after recovery"
assert (line[-1] < c[-1]) and (line[150] > c[150]), "green line sits below price, red above"

ich = s.ichimoku(df)
assert ich["bottom"] <= ich["top"]
print("greens:", [s.supertrend(*(df[k].to_numpy() for k in ("High", "Low", "Close")), p, m)[1][-1] for p, m in s.SUPERTRENDS])
print("analyse ->", s.analyse("TEST", df))
print("ok")
