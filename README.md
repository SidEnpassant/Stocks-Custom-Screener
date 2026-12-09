# NSE 3-Supertrend + Ichimoku daily scanner

Scans all NSE EQ stocks after market close each weekday. It sends a shortlist to Telegram. All of it is free.

**A stock matches when:**
- Exactly 2 of the 3 Supertrends, (10,1), (11,2) and (12,3), are green, and price is within 3% of the red one's line. That means the 3rd is close to flipping.
- Price is within 3% below the top of the Ichimoku cloud, or has broken above it in the last 3 days.
- Price is above ₹20 and the 20-day average turnover is above ₹1 crore.

Matches are ranked by a score. A stock scores higher when it is closer to both triggers, has a volume surge, has Tenkan above Kijun, has a bullish future cloud and has higher volatility (so it moves faster). You can change any of these numbers at the top of `scanner.py`.

## Setup (about 10 minutes)
1. **Telegram bot:** message @BotFather, send `/newbot`, and copy the token. Send your new bot any message. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.
2. **GitHub:** create a **private** repo and push this folder. Go to Settings → Secrets and variables → Actions and add `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID`.
3. Open the Actions tab, pick "Daily NSE scan" and click **Run workflow** to test it. After that it runs by itself every weekday at about 4:37 pm IST. The full list is saved as `results.csv` under each run's artifacts.

## Run locally
```
pip install -r requirements.txt
python scanner.py TCS INFY TATAMOTORS   # a few stocks
python scanner.py                        # whole NSE (~10 min)
python test_scanner.py                   # offline self-check
```

Columns: `st_gap_pct` is the % rise needed to turn the 3rd Supertrend green. `cloud_gap_pct` is the % rise needed to clear the cloud (a negative value means it has already broken out). `vol_surge` is today's volume divided by the 20-day average.

Yahoo data is free but unofficial. It is sometimes delayed, or missing for a stock. This is a screener, not a buy signal.
