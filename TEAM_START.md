# TEAM START: TOM in 15 minutes

TOM is QUEST's paper-trading agent. He trades a **₹1,00,000 virtual account** in NSE stocks.
**Virtual money only. TOM never tells any user what to trade (SEBI).** Every result is shown after costs and tax.

## 1. Run it on your laptop

Needs Python **3.11 or newer** (TOM uses `tomllib`).

```powershell
pip install -r requirements.txt
python -m tom --help
streamlit run quest_app/main.py
```

- In the app: Education → **TOM** tab (below MICHAEL).
- The tab makes its own empty paper account in `tom_data/` on first open. That folder is never committed.
- Debates need a Groq key in the `GROQ_API_KEY` environment variable or `.streamlit/secrets.toml`. Without it, TOM runs without debates.
- The forecasting "Minds" (Chronos, Granite and others) are optional. If they aren't installed, each one answers UNSURE and nothing crashes.

## 2. Run the tests

```powershell
python -m unittest discover -s tests
python -m tom.docs --check
```

Each folder has its own tests:
- `tom_bv1`: run `python -m unittest` inside that folder.
- `tom_eyes`: `python tom_eyes/test_eyes.py` and `python tom_eyes/test_notes.py`.
- `deploy/intraday`: copy the repo's root `*.py` into a temp folder, then `deploy/intraday/tom/` into `tom/` and `deploy/intraday/test_*.py` next to them. Run `python -m unittest test_intraday` (and the others) there.

No test touches the network.

## 3. What's where

| Folder | What it is |
|---|---|
| `tom/` | The live TOM engine: lenses, debate, risk guard, reviewer, coach, BV1 brain (`bv1.py`), day replay |
| `tom/docs/` | GUIDE (start here), DECISIONS, MAP, CODE_INDEX (generated: `python -m tom.docs`) |
| `tom_bv1/` | BV1 tools: meeting minutes, ranks, cockpit, exam |
| `tom_eyes/` | NSE announcements reader and notes |
| `deploy/server/` | Build your own TOM server: `README.md` explains every step |
| `deploy/intraday/` | Intraday TOM, a separate same-day copy. `tom/` is his exact running fork of TOM (own costs, own rules, own news reader). `install.sh` is the original 16 Dec installer |
| `deploy/pings/` | Phone pings (ntfy) and the rule checker. The ntfy name lives only in a root-only file on the server |
| `deploy/alerts/` | Trade alert emails (the password lives only on the server) |
| `quest_app/tabs/tom.py` | The TOM tab in QUEST |

## 4. Rules for everyone (and every AI) working on TOM

1. **Never commit secrets:** no keys, tokens, passwords, server addresses or emails. Keys go in environment variables or root-only files on the server.
2. **Never commit price data** (NSE/Yahoo/FYERS downloads). `.gitignore` blocks the common data formats. Stage files by name, never with `git add -A`.
3. **Risk limits (`RiskLimits`) are changed only by a person, in code.**
4. The live server changes only with Akshar's clear yes, after market hours (never 09:14–15:30 IST).
5. This repo is **public.** Lab results, the rules book, the bug log and TV1 are shared with the team separately and will come here only after the team approves. Never commit results, balances or trades.
6. Every bug gets a CAPS codename and a line in the team's bug log.
7. Read `R2_WARNING.md` before changing R2 files.
