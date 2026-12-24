# Put TOM on a server (any provider)

After this, TOM trades on his own and the laptop can be off. It's still virtual money only.

**No provider is chosen yet.** The kit works on any server that meets the needs below.

## What the server needs

| Need | Value |
|---|---|
| System | Ubuntu 24.04 (x86 or Arm) |
| Memory | 4 GB or more (setup refuses less than about 3.5 GB) |
| Processor | 2 cores or more |
| Disk | 20 GB or more |
| Access | SSH (a password or a key) |
| Network | Outgoing internet. No open ports needed except SSH |
| Stays on | All the time, with no "sleep when idle" |

## Part A: you, on the provider's website

Only you can sign up and pay. Pick the Ubuntu 24.04 image, and note the **IP address**,
**login name** (often `root` or `ubuntu`) and password or key. Keep those to yourself.
Check the **renewal** price and whether GST is added.

## Part B: send TOM to the server

Do this **after 3:45 PM**, so the day's records are complete. Replace `USER` and `SERVER_IP`.
If your server uses a key file, add `-i C:\path\to\key` after `scp` and `ssh`.

1. On the laptop, build the package. It holds only what TOM needs, plus his memory, and never any secrets:

   ```powershell
   python deploy/server/pack.py --with-data
   ```

2. Copy it:

   ```powershell
   scp deploy\server\dist\tom_server.zip USER@SERVER_IP:
   ```

3. Log in:

   ```powershell
   ssh USER@SERVER_IP
   ```

4. On the server, unpack and set up. Setup asks for your Groq key; type it there yourself:

   ```bash
   (command -v unzip || (apt-get update && apt-get install -y unzip) || sudo apt-get install -y unzip) > /dev/null; unzip -o tom_server.zip -d tom && cd tom && bash deploy/server/setup.sh
   ```

5. Check the server. Every line should say `OK`. The first command loads your Groq key into this
   window without showing it (the schedules load it by themselves):

   ```bash
   export $(sudo cat /etc/tom.env)
   .venv/bin/python deploy/server/preflight.py
   ```

6. Switch TOM on:

   ```bash
   bash deploy/server/enable.sh
   ```

7. **Switch the laptop's TOM off**, so there aren't two TOMs with two different accounts:

   ```powershell
   Get-ScheduledTask -TaskName "QUEST TOM*" | Disable-ScheduledTask
   ```

## When TOM runs on the server (India time)

| What | When |
|---|---|
| Trading session, a cycle every 15 minutes | Mon–Fri 9:14 to 15:30 (holidays: no trades) |
| Daily review and Coach note | Mon–Fri 15:45 |
| Weekly Coach review | Sat 10:00 (Sun as catch-up) |
| Backup of TOM's memory (30 days kept) | Daily 16:15 |

## Looking at him

| To see | Run on the server |
|---|---|
| **His portfolio** | `cd ~/tom && .venv/bin/python deploy/server/status.py` |
| Today's log | `tail -n 60 ~/tom/tom_data/runner.log` |
| Live log | `journalctl -u tom-session -f` |
| Next scheduled runs | `systemctl list-timers 'tom-*'` |
| Switch everything off | `bash ~/tom/deploy/server/enable.sh off` |

Copy his memory back to the laptop (also your off-server backup):

```powershell
.\deploy\server\pull_data.ps1 -Server SERVER_IP -User USER
```

## Updating the code later

Run `python deploy/server/pack.py` (**without** `--with-data`, so the server's memory isn't
overwritten), copy it, unzip it over `~/tom`, and run `setup.sh` again.

## Choosing a provider (looked at on 4 Dec 2026)

| Option | Fits? | Why |
|---|---|---|
| Indian VPS paid by UPI, 4 GB | Yes | No international card needed; costs money every month |
| Azure for Students | Yes, if eligible | Full-time students with a college email; no card; limited credit |
| Oracle Always Free (2 cores, 12 GB) | Yes | Free, but needs a Visa, Mastercard or Amex |
| Google Colab | No | Doesn't start itself; sessions end |
| Hugging Face Spaces (free) | No | Sleeps after 48 idle hours; built for web demos |
| GitHub Actions | No | Free private-repo minutes (2,000 a month) are far below a trading day's needs |

## On any server

- **FYERS is optional for live prices.** Without it, prices come from NSE or Yahoo (slightly delayed).
  To enable it: add `FYERS_APP_ID`, `FYERS_SECRET_KEY`, `FYERS_REDIRECT_URI`, `FYERS_PIN` to `/etc/tom.env`,
  log in once on the laptop (`python fyers_login.py`), and copy `.streamlit/fyers_token.json` to
  `~/tom/.streamlit/`. With the PIN set, the refresh token auto-renews for 15 days — no daily login.
- **NSE and Yahoo sometimes block cloud servers.** `preflight.py` shows this.
- **The server isn't your backup.** Pull the data back now and then.

## Tested so far

On the laptop (4 Dec): the package was unpacked into an empty folder with laptop-only
packages blocked; tests and the preflight passed on live data. **Not yet run on a real
server.** `setup.sh` and the schedules are first proven there.
