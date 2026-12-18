# Running the scanner on Oracle Cloud (Always Free)

The scan and the dashboard move off the laptop to a server that is always on, and
you reach the dashboard from any device. Cost: nothing, permanently.

**Status of this document:** the files it installs were written here and the facts
it quotes were measured (see "What was verified" at the end). The sequence itself
has not been run end to end on a live Oracle instance — expect to debug a step.

---

## 0. What this needs

- An Oracle Cloud account (a card is required for identity verification, with a
  small temporary hold that reverses; the Always Free resources are not charged).
- A Tailscale account (free tier) — this is how you reach the dashboard.
- About an hour, most of it waiting.

Two things to get right at signup, because neither can be undone:

| | |
|---|---|
| **Home region** | Pick **Mumbai** or **Hyderabad**. Permanent — Always Free resources only exist in your home region. |
| **Shape** | `VM.Standard.A1.Flex` (Arm). Free allowance is 2 OCPU / 12 GB. |

> **"Out of host capacity"** is the normal experience when creating a free Arm
> instance. It is not your fault and there is no fix but retrying, sometimes over
> several days. A script that retries hourly is the usual workaround. If you lose
> patience, the free AMD micro shape (1 GB RAM) also runs this — a scan peaks at
> 157 MB — but it is slower and has far less headroom.

---

## 1. Create the instance

In the Oracle console: **Compute → Instances → Create instance**.

- **Image:** Ubuntu 24.04 (make sure it is the **aarch64** build)
- **Shape:** `VM.Standard.A1.Flex`, 2 OCPU, 12 GB memory
- **Boot volume:** 100 GB (you are allowed 200 GB total, and the default 47 GB is
  enough — 100 GB just removes the question)
- **SSH keys:** upload your public key, or let Oracle generate one and download it
- **Networking:** leave the defaults. Do **not** add any ingress rules. Nothing
  needs to be reachable from the public internet.

Note the public IP once it boots.

## 2. First login

```bash
ssh -i /path/to/your_key ubuntu@<PUBLIC_IP>
```

(On an **Oracle Linux** image the user is `opc`, not `ubuntu`. If you chose that
image, see the note in step 7.)

Set the clock to Indian time, so the 19:00 timer means 19:00 for you:

```bash
sudo timedatectl set-timezone Asia/Kolkata
timedatectl        # confirm: "Time zone: Asia/Kolkata (IST, +0530)"
```

Update and install what the build needs:

```bash
sudo apt update && sudo apt -y upgrade
sudo apt -y install git curl
```

## 3. Install Python 3.14

No distro ships 3.14 yet. `uv` fetches a prebuilt Arm64 version in about a minute
— do not use the system Python.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc
uv python install 3.14
```

## 4. Get the code

```bash
git clone <your-repo-url> ~/nse-scanner
cd ~/nse-scanner
uv venv --python 3.14 .venv
.venv/bin/pip install -r requirements.lock.txt
```

Install from `requirements.lock.txt`, not `requirements.txt`. The latter says
`pandas>=2.2` with no ceiling; the lock file pins the versions this project was
actually tested against.

This step is the one that would have hurt on Arm. It does not: pandas, numpy and
pyarrow all publish prebuilt `cp314 manylinux aarch64` wheels, so nothing compiles.

## 5. Copy your data up

`data/` is gitignored, so it travels separately. From **PowerShell on the laptop**,
in the project folder:

```powershell
tar -czf data.tar.gz data
```

```powershell
scp -i C:\path\to\your_key data.tar.gz ubuntu@<PUBLIC_IP>:~/nse-scanner/
```

Then on the server:

```bash
cd ~/nse-scanner && tar -xzf data.tar.gz && rm data.tar.gz
du -sh data/        # expect ~319M
```

To halve the upload you can leave out `data/raw` (148 MB of downloaded source
files). Everything the dashboard and the daily scan read is derived and already in
`data/history`. The cost is that `--rebuild-store` would have to re-download first.

## 6. Check it actually works, before automating anything

```bash
cd ~/nse-scanner
curl -sI -A "Mozilla/5.0" https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv | head -1
```

`HTTP/1.1 200 OK` means NSE serves this box. Then:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m scanner.daily --no-lists --scan-dates 1
```

334 tests should pass and the scan should finish in a few minutes. **Do not go on
until both work** — everything after this is just scheduling.

Also check the live API the intraday recorder needs, which is a different host
and a different mechanism from the bhavcopy files above:

```bash
cd ~/nse-scanner && .venv/bin/python -c "
from scanner.live import snapshot, market_status
print(market_status())
df = snapshot()
print(len(df), 'symbols'); print(df.head(3))"
```

About 750 rows means the Oracle instance can see the live feed.

---

## 7. Install the three services

```bash
chmod +x ~/nse-scanner/deploy/run_scan.sh
sudo cp ~/nse-scanner/deploy/nse-scan.service   /etc/systemd/system/
sudo cp ~/nse-scanner/deploy/nse-scan.timer     /etc/systemd/system/
sudo cp ~/nse-scanner/deploy/nse-dashboard.service /etc/systemd/system/
sudo cp ~/nse-scanner/deploy/nse-intraday.service  /etc/systemd/system/
sudo systemctl daemon-reload
```

**On an Oracle Linux image** (user `opc`), fix the paths first:

```bash
sudo sed -i 's|ubuntu|opc|g' /etc/systemd/system/nse-*.service
```

Check the timer's schedule parses the way you expect before enabling it:

```bash
systemd-analyze calendar '*-*-* 19:00:00'
```

Start them:

```bash
sudo systemctl enable --now nse-scan.timer
sudo systemctl enable --now nse-dashboard.service
sudo systemctl enable --now nse-intraday.service
systemctl list-timers nse-scan.timer     # shows the next fire time
systemctl status nse-dashboard.service   # should be "active (running)"
systemctl status nse-intraday.service    # also "active (running)", all day
```

The recorder has **no timer**: its own loop checks the clock and samples only
between 09:15 and 15:30 IST on weekdays, so it is simply left running. Outside
those hours it costs one sleep a minute. Confirm it is awake and sampling:

```bash
journalctl -u nse-intraday.service -f    # during market hours: "N rows stored"
```

Test the scan immediately rather than waiting for 19:00:

```bash
sudo systemctl start nse-scan.service
journalctl -u nse-scan.service -n 40 --no-pager
```

And test the recorder without waiting for the open — this works at any hour,
because the snapshot endpoint keeps the session's closing values:

```bash
cd ~/nse-scanner && .venv/bin/python -m scanner.intraday --once
```

It should print `intraday: N rows stored` with N around 750. **If this 403s or
times out, stop here** — the recorder is the one part that needs NSE's live API
rather than its published files, and nothing downstream will work without it.

## 8. Reach the dashboard from anywhere

The dashboard is bound to `127.0.0.1`, so right now nothing outside the box can
see it. That is deliberate: **Streamlit has no login of its own**, so anything that
can reach it can read and operate it.

Tailscale puts it on a private network only your own devices can join, free, with
no domain and no open ports:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Follow the printed URL to authenticate. Then publish the dashboard inside your
tailnet, with HTTPS:

```bash
sudo tailscale serve --bg 8501
sudo tailscale serve status     # prints the https://<machine>.<tailnet>.ts.net URL
```

Install Tailscale on your phone and laptop, sign in to the same account, and that
URL works from anywhere — office, mobile data, abroad. Nothing is exposed publicly.

**If you own a domain** and would rather have a normal URL with an email login,
Cloudflare Tunnel plus Cloudflare Access does that on Cloudflare's free plan
instead. It needs a domain on Cloudflare, which is why it is not the default here.

---

## Day to day

| | |
|---|---|
| Did tonight's scan run? | `systemctl list-timers nse-scan.timer` |
| What did it say? | `journalctl -u nse-scan.service -n 50 --no-pager` |
| Run it now | `sudo systemctl start nse-scan.service` |
| Dashboard misbehaving | `sudo systemctl restart nse-dashboard.service` |
| Dashboard logs | `journalctl -u nse-dashboard.service -f` |
| Is the recorder sampling? | `journalctl -u nse-intraday.service -n 20 --no-pager` |
| Recorder stopped | `sudo systemctl restart nse-intraday.service` |
| How much intraday is stored | `.venv/bin/python -c "from scanner import intraday; print(intraday.recorded_days())"` |
| Which timeframes are live | `.venv/bin/python -c "from scanner import intraday as i; [print(i.coverage(t)) for t in i.timeframes()]"` |
| Forward test state | `.venv/bin/python -c "from scanner import forward; print(forward.scorecard())"` |

Exit code `2` from the scan means NSE had not published yet. It is not a failure;
the timer fires again on the half hour until 22:00 and the scan is idempotent.

## Back up the data

Oracle's free tier is free, not guaranteed. The data is small, so this is cheap
insurance — from the laptop, occasionally:

```powershell
scp -i C:\path\to\your_key -r ubuntu@<PUBLIC_IP>:~/nse-scanner/data/history ./backup/
```

Once the recorder has been running, back up `data/intraday` too. Unlike the
history, **it cannot be re-downloaded from anywhere** — NSE publishes no intraday
files, so a lost tick file is a session that no longer exists:

```powershell
scp -i C:\path\to\your_key -r ubuntu@<PUBLIC_IP>:~/nse-scanner/data/intraday ./backup/
```

## Troubleshooting

| Symptom | Cause |
|---|---|
| `Out of host capacity` at creation | Oracle has no free Arm hardware spare in your region. Retry, including at odd hours. |
| Timer never fires | Did you `enable --now`? Check `systemctl list-timers`. Check the clock with `timedatectl`. |
| Scan exits 1, "No .venv found" | `WorkingDirectory` in the unit does not match where you cloned. |
| `pip install` compiles for ages | You are on the system Python, not 3.14 from `uv`. |
| NSE returns 403 | Try again at a different hour before concluding anything; if it persists, that region is blocked. |
| Dashboard shows stale data | The dashboard caches on `latest.json`'s mtime. If the scan did not run, there is nothing newer. |
| Intraday page empty during market hours | The recorder is not running. The page only reads what it writes; it says so in red when the market is open and samples have stopped. |
| Intraday page shows no timeframes | Fewer than 14 bars recorded. 1m needs 14 minutes of a live session; 4h needs seven sessions. |

---

## What was verified, and what was not

Measured on 14 December 2026:

- **NSE serves datacenter IPs.** `EQUITY_L.csv` (200, 2,662 rows),
  `sec_bhavdata_full` (200, 394 KB), the bhavcopy zip, `api/holiday-master` and
  `api/reportASM` all returned real data from a **US** datacenter IP with no
  stealth proxying. This contradicts the widely repeated claim that NSE blocks
  cloud servers, and BUILD_SPEC section 5 has been updated to record it.
- **Arm64 wheels exist** for pandas 3.1.2, numpy 2.5.5 and pyarrow 26.0.1 on
  Python 3.14 — checked against PyPI.
- **A scan peaks at 157 MB** of working set, against 12 GB available.
- **The data is 319 MB and grows 0.9 MB/day** (~0.23 GB/year), against 200 GB.
- **IST does not depend on the server clock** — `scanner/calendar.py` hardcodes
  `timezone(timedelta(hours=5, minutes=30))`.
- **No case collisions** among the 3,531 history filenames, so a Windows-to-Linux
  copy loses nothing.

Measured on 18 December 2026, for the intraday recorder (section 21):

- **NSE's live market-watch API also serves datacenter IPs.**
  `www.nseindia.in/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData`
  returned **HTTP 200 and 51 real rows** from a datacenter IP outside India. This
  is a different host and a different mechanism from the bhavcopy files, so it
  needed its own check; `api/quote-equity` returns 403 to any scripted client
  and is not used.
- **Intraday storage is ~6.7 MB a session** (750 symbols, one sample a minute),
  so `[intraday].keep_days = 120` caps it near **0.8 GB** — against 200 GB.
  `deploy/run_scan.sh` prunes nightly.

Not verified: this sequence has not been run against a live Oracle instance,
Oracle's free Arm capacity in Indian regions was not checked, and the live API
was reached from a datacenter outside India rather than from Oracle Mumbai
specifically. Section 6's two checks are there to settle that in your first ten
minutes, before you automate anything.
