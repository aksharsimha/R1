"""BV1 cockpit: one page that shows what BV1 (the brain in the middle of the advisors) did.

Reads copies of the live files (it never touches the server itself):
    bv1_meetings.jsonl  one line per stock per look: each advisor's vote, BV1's chance, TOM's action
    bv1_brain.json      BV1's weights, lessons and memory
Usage:  python tom_bv1/bv1_cockpit.py <folder with the two files> <out.html>
bv1_cockpit.cmd fetches the files over ssh and runs this. Read-only: it changes nothing.
"""
import collections
import html
import json
import sys
from pathlib import Path

FULL = 0.5  # same as BV1: shift = FULL * 2 * (chance - 0.5)
FLIP_TAGS = {"BV1 holds": "a BUY became HOLD", "BV1 keeps it": "a SELL became HOLD", "BV1 lifts it": "a refused BUY became BUY"}

NICE = {
    "Classical view": "Classical lens (trend rules)",
    "Mood view": "Mood lens (behavioural)",
    "News readers": "News readers",
    "Overheated (RSI>70)": "Overheated check (RSI>70)",
}


def load(folder):
    folder = Path(folder)
    meetings = [json.loads(l) for l in open(folder / "bv1_meetings.jsonl", encoding="utf-8") if l.strip()]
    brain = json.load(open(folder / "bv1_brain.json", encoding="utf-8"))
    flips = []
    f = folder / "journal_bv1.jsonl"        # journal lines where BV1 changed TOM's call (optional)
    if f.exists():
        for line in open(f, encoding="utf-8"):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            r = d.get("decision", {}).get("reason", "")
            for tag, what in FLIP_TAGS.items():
                if tag in r:
                    flips.append({"at": d.get("decided_at", ""), "symbol": d.get("symbol", ""), "what": what})
    return meetings, brain, flips


def shift(chance):
    return FULL * 2 * (chance - 0.5)


def bar(value, scale, pos="#2f9e6e", neg="#d0533f"):
    w = min(100, abs(value) / scale * 100) if scale else 0
    side = "left:50%" if value >= 0 else f"right:50%"
    col = pos if value >= 0 else neg
    return (f'<div class="bar"><div class="mid"></div>'
            f'<div class="fill" style="{side};width:{w/2:.1f}%;background:{col}"></div></div>')


def build(meetings, brain, flips=()):
    day = max(m["at"][:10] for m in meetings) if meetings else "-"
    silent = sum(1 for m in meetings if m["at"][:10] == day and m.get("chance") is None)   # NIFTY unknown: BV1 sat out
    today = [m for m in meetings if m["at"][:10] == day and m.get("chance") is not None]
    chances = [m["chance"] for m in today] or [0.5]
    shifts = [shift(c) for c in chances]
    looks = sorted({m["at"][11:16] for m in today})
    stocks = sorted({m["symbol"] for m in today})
    actions = collections.Counter(m["tom_action"] for m in today)

    # each advisor's votes today
    votes = collections.defaultdict(lambda: [0, 0])
    for m in today:
        for k, v in m["voices"].items():
            votes[k][0 if v > 0 else 1] += 1

    # per stock: last chance of the day
    last = {}
    for m in today:
        last[m["symbol"]] = m
    ranked = sorted(last.values(), key=lambda m: -m["chance"])

    w = brain.get("avg", {}) or brain.get("w", {})      # BV1 decides with the averaged weights
    wscale = max([abs(x) for x in w.values()] + [1e-9])
    lessons = brain.get("lessons", 0)
    learned_live = len(brain.get("learned", []))
    looks_of = collections.Counter((f["symbol"], f["what"]) for f in flips if f["at"][:10] == day)
    flips_today = []                                     # one entry per stock and kind a day, with how many looks it covered
    for f in flips:
        k = (f["symbol"], f["what"])
        if f["at"][:10] == day and k in looks_of:
            flips_today.append({**f, "looks": looks_of.pop(k)})

    css = """
    body{font-family:Segoe UI,system-ui,sans-serif;background:#0d1117;color:#e6edf3;margin:0;padding:24px;max-width:1100px;margin:auto}
    h1{margin:0;font-size:26px;letter-spacing:.5px} h2{font-size:17px;margin:28px 0 8px;color:#9fb3c8;text-transform:uppercase;letter-spacing:1px}
    .sub{color:#8b949e;margin-top:4px}
    .tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-top:18px}
    .tile{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px}
    .tile .n{font-size:26px;font-weight:600} .tile .l{color:#8b949e;font-size:13px}
    .note{background:#161b22;border-left:4px solid #d4a72c;padding:12px 16px;border-radius:6px;line-height:1.5}
    table{border-collapse:collapse;width:100%;font-size:14px} td,th{padding:6px 8px;border-bottom:1px solid #21262d;text-align:left}
    th{color:#8b949e;font-weight:500}
    .bar{position:relative;height:12px;background:#21262d;border-radius:6px;min-width:160px}
    .bar .fill{position:absolute;top:0;height:12px;border-radius:6px} .bar .mid{position:absolute;left:50%;top:-2px;width:1px;height:16px;background:#8b949e}
    .up{color:#3fb950} .dn{color:#f85149} .dim{color:#8b949e}
    .cols{display:grid;grid-template-columns:1fr 1fr;gap:20px}
    *{box-sizing:border-box}
    @media (max-width:700px){.cols{grid-template-columns:1fr} .bar{min-width:70px} body{padding:12px} td,th{padding:4px}}
    """
    out = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>BV1 cockpit {day}</title><style>{css}</style></head><body>"]
    out.append(f"<h1>BV1 COCKPIT</h1><div class='sub'>The brain in the middle of TOM's advisors. Day: {day}. "
               "Paper money only. This page only reads, it changes nothing.</div>")

    out.append("<div class='tiles'>")
    for n, l in [
        (f"{len(today)}", f"meetings held ({len(stocks)} stocks x {len(looks)} looks)"
                          + (f"; silent in {silent} (NIFTY unknown)" if silent else "")),
        (f"{min(chances)*100:.1f}% to {max(chances)*100:.1f}%", "BV1's chance a stock beats the average (50% = no view)"),
        (f"{min(shifts)*100:+.1f} to {max(shifts)*100:+.1f} pts", "how far he moved TOM's confidence"),
        (f"{lessons}", f"lessons in all ({learned_live} from live meetings so far)"),
        (f"{len(flips_today)}", "stocks whose call BV1 changed today (before the guards)"),
        (f"{actions.get('BUY',0)} / {actions.get('HOLD',0)} / {actions.get('SELL',0)}", "TOM's calls before BV1: buy / hold / sell"),
    ]:
        out.append(f"<div class='tile'><div class='n'>{n}</div><div class='l'>{l}</div></div>")
    out.append("</div>")

    biggest = max(abs(s) for s in shifts)
    out.append("<h2>In one line</h2><div class='note'>")
    changed = (f"He changed the call on {len(flips_today)} stock(s): " + "; ".join(
               f"{f['at'][11:16]} {html.escape(f['symbol'])}: {f['what']}" + (f" ({f['looks']} looks)" if f["looks"] > 1 else "")
               for f in flips_today) + ". ") if flips_today else "He changed no call. "
    small = ("A push that small only matters when TOM's call sits right at his bar. " if biggest < 0.02 else
             f"A push of {biggest*100:.1f} points can move calls that are near TOM's bar. ")
    out.append(f"BV1 listened to every meeting; his biggest push was {biggest*100:.1f} points of confidence. {changed}"
               f"{small}He learns from a live meeting only "
               "after 5 trading days, when he can see how each stock did; until then his lessons are the back-fill ones.</div>")

    out.append("<h2>Who BV1 trusts (his weights)</h2><div class='sub'>He keeps two sets of weights: one for looks when NIFTY "
               "is up, one for when it is down. Right of the line: he follows that advisor (agrees with its up or down). "
               "Left: he leans against it. Small numbers = little trust either way.</div><table>"
               "<tr><th>advisor, on looks when</th><th>weight</th><th></th></tr>")
    for k, x in sorted(w.items(), key=lambda z: -abs(z[1])):
        name, _, dirn = k.partition("|")
        label = "starting lean (bias)" if k == "bias" else f"{NICE.get(name, name)}, NIFTY <b>{dirn}</b>"
        out.append(f"<tr><td>{label}</td><td>{x:+.4f}</td><td>{bar(x, wscale)}</td></tr>")
    out.append("</table>")

    out.append("<h2>How each advisor voted today</h2><div class='sub'>An advisor that says the same thing every time "
               "tells BV1 nothing new.</div><table><tr><th>advisor</th><th class='up'>up</th><th class='dn'>down</th><th>share up</th><th></th></tr>")
    for k, (u, d) in sorted(votes.items(), key=lambda z: -(z[1][0] + z[1][1])):
        share = u / (u + d) if u + d else 0
        flag = " <span class='dim'>(almost always one way)</span>" if share < 0.1 or share > 0.9 else ""
        out.append(f"<tr><td>{html.escape(NICE.get(k, k))}{flag}</td><td class='up'>{u}</td><td class='dn'>{d}</td>"
                   f"<td>{share*100:.0f}%</td><td>{bar(share-0.5, 0.5)}</td></tr>")
    out.append("</table>")

    out.append("<h2>His view of each stock at the last look</h2><div class='cols'>")
    for title, rows in [("Most hopeful", ranked[:10]), ("Least hopeful", ranked[::-1][:10])]:
        out.append(f"<div><b>{title}</b><table><tr><th>stock</th><th>chance</th><th>push</th><th>TOM's call before BV1</th></tr>")
        for m in rows:
            out.append(f"<tr><td>{html.escape(m['symbol'])}</td><td>{m['chance']*100:.1f}%</td>"
                       f"<td>{shift(m['chance'])*100:+.1f}</td><td>{m['tom_action']}</td></tr>")
        out.append("</table></div>")
    out.append("</div>")

    out.append("<h2>Through the day</h2><table><tr><th>look</th><th>meetings</th><th>avg chance</th><th>widest push</th></tr>")
    by_look = collections.defaultdict(list)
    for m in today:
        by_look[m["at"][11:16]].append(m["chance"])
    for t in looks:
        c = by_look[t]
        out.append(f"<tr><td>{t}</td><td>{len(c)}</td><td>{sum(c)/len(c)*100:.1f}%</td>"
                   f"<td>{max(abs(shift(x)) for x in c)*100:.1f} pts</td></tr>")
    out.append("</table>")
    out.append("<p class='dim'>BV1 rules: push = 0.5 x 2 x (chance - 50%). Learning rate 0.01, fade 0.0002, "
               "looks at the 100 most similar past meetings, memory of 3,000. Made by tom_bv1/bv1_cockpit.py.</p>")
    out.append("</body></html>")
    return "\n".join(out)


if __name__ == "__main__":
    meetings, brain, flips = load(sys.argv[1])
    Path(sys.argv[2]).write_text(build(meetings, brain, flips), encoding="utf-8")
    print("wrote", sys.argv[2])
