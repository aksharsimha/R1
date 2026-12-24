"""BV1 in a terminal on the laptop: refreshes every N seconds (default 60). Read-only: copies BV1's files over ssh, changes nothing.
Run with bv1.cmd in the project folder.   Ctrl-C to stop.
Same numbers as the BV1 cockpit page (tom_bv1/bv1_cockpit.py), as text.
"""
import collections
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bv1_cockpit as C  # noqa: E402

HOME = Path(os.environ["USERPROFILE"])
SSH = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin" / "ssh.exe"
G, R, Y, B, D, X, CY = "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m", "\033[0m", "\033[36m"


def ssh(cmd: str) -> bytes:
    ip = (HOME / ".ssh" / "tom_server_ip.txt").read_text().strip()
    args = [str(SSH), "-F", "/dev/null", "-i", str(HOME / ".ssh" / "tom-key.pem"), "-o", "IdentitiesOnly=yes",
            "-o", "HostKeyAlias=tom-aws", "-o", f"UserKnownHostsFile={HOME / '.ssh' / 'tom_known_hosts'}",
            "-o", "StrictHostKeyChecking=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10", f"ubuntu@{ip}", cmd]
    return subprocess.run(args, capture_output=True, timeout=60, stdin=subprocess.DEVNULL).stdout


def fetch(folder: Path) -> None:
    today = datetime.now().strftime("%Y-%m-%d")
    (folder / "bv1_meetings.jsonl").write_bytes(ssh("tail -n 3000 ~/tom/tom_data/bv1_meetings.jsonl"))
    (folder / "bv1_brain.json").write_bytes(ssh("cat ~/tom/tom_data/bv1_brain.json"))
    (folder / "journal_bv1.jsonl").write_bytes(
        ssh(f"grep '{today}' ~/tom/tom_data/journal.jsonl | grep -E 'BV1 (holds|keeps it|lifts it)'"))


def bar(v, scale, width=16):
    n = int(round(min(1.0, abs(v) / scale) * width)) if scale else 0
    half = " " * width
    return (half + "│" + G + "█" * n + X + " " * (width - n)) if v >= 0 else (" " * (width - n) + R + "█" * n + X + "│" + half)


def render(meetings, brain, flips) -> str:
    if not meetings:
        return "No BV1 meetings yet."
    day = max(m["at"][:10] for m in meetings)
    silent = sum(1 for m in meetings if m["at"][:10] == day and m.get("chance") is None)
    today = [m for m in meetings if m["at"][:10] == day and m.get("chance") is not None]
    if not today:
        return f"BV1 {day}: sat out all {silent} meetings so far (NIFTY could not be read). TOM decides alone."
    ch = [m["chance"] for m in today]
    sh = [C.shift(c) for c in ch]
    last = {}
    for m in today:
        last[m["symbol"]] = m
    ranked = sorted(last.values(), key=lambda m: -m["chance"])
    looks = sorted({m["at"][11:16] for m in today})
    seen = set()
    fl = []
    for f in flips:
        k = (f["symbol"], f["what"])
        if f["at"][:10] == day and k not in seen:
            seen.add(k); fl.append(f)
    w = brain.get("avg", {}) or brain.get("w", {})
    scale = max([abs(v) for v in w.values()] + [1e-9])
    votes = collections.defaultdict(lambda: [0, 0])
    for m in today:
        for k, v in m["voices"].items():
            votes[k][0 if v > 0 else 1] += 1

    o = [f"{B}{CY}BV1  the brain in the middle of TOM's advisors{X}   {D}{day}  last look {looks[-1] if looks else '-'}"
         f"  refreshed {datetime.now():%H:%M:%S}  paper money, read-only{X}", ""]
    o.append(f"{B}meetings{X} {len(today)} ({len(last)} stocks x {len(looks)} looks)   "
             f"{B}chance{X} {min(ch)*100:.1f}%-{max(ch)*100:.1f}%   {B}push{X} {min(sh)*100:+.1f} to {max(sh)*100:+.1f} pts   "
             f"{B}lessons{X} {brain.get('lessons', 0)} ({len(brain.get('learned', []))} from live meetings)"
             + (f"   {Y}silent in {silent} (NIFTY unknown){X}" if silent else ""))
    if fl:
        o.append(f"{Y}{B}calls he changed today: {len(fl)}{X}  " + "; ".join(f"{f['at'][11:16]} {f['symbol']} {f['what']}" for f in fl))
    else:
        o.append(f"{D}calls he changed today: none{X}")
    o += ["", f"{B}MOST HOPEFUL{X}                                {B}LEAST HOPEFUL{X}"]
    lo = ranked[::-1]
    for i in range(min(8, len(ranked))):
        a, b = ranked[i], lo[i]
        o.append(f"  {a['symbol']:<12}{a['chance']*100:5.1f}% {C.shift(a['chance'])*100:+5.1f}  {a['tom_action']:<5}"
                 f"          {b['symbol']:<12}{b['chance']*100:5.1f}% {C.shift(b['chance'])*100:+5.1f}  {b['tom_action']:<5}")
    o += ["", f"{B}WHO HE TRUSTS{X} {D}(weights he decides with; right = follows that advisor, left = leans against it){X}"]
    for k, v in sorted(w.items(), key=lambda z: -abs(z[1]))[:10]:
        name, _, side = k.partition("|")
        label = "starting lean" if k == "bias" else f"{C.NICE.get(name, name)}, NIFTY {side}"
        o.append(f"  {label:<44}{v:+.4f}  {bar(v, scale)}")
    o += ["", f"{B}ADVISORS TODAY{X} {D}(share of 'up' votes; one-way advisors tell him little){X}"]
    for k, (u, d) in sorted(votes.items(), key=lambda z: -(z[1][0] + z[1][1]))[:12]:
        share = u / (u + d) if u + d else 0
        flag = f" {D}one-way{X}" if share < 0.1 or share > 0.9 else ""
        o.append(f"  {C.NICE.get(k, k):<30}{G}{u:4d}{X} up {R}{d:4d}{X} down  {share*100:3.0f}%{flag}")
    o += ["", f"{D}push = 0.5 x 2 x (chance - 50%). TOM's call shown is before BV1. Ctrl-C to stop.{X}"]
    return "\n".join(o)


def main():
    every = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    os.system("")                                   # turn on colours in the Windows terminal
    try:
        sys.stdout.reconfigure(encoding="utf-8")    # the bars need characters the old Windows code page lacks
    except (AttributeError, ValueError):
        pass
    folder = Path(tempfile.gettempdir()) / "bv1_term"
    folder.mkdir(exist_ok=True)
    try:
        while True:
            try:
                fetch(folder)
                text = render(*C.load(folder))
            except Exception as e:                   # server unreachable or files half-written: show it, try again
                text = f"{R}Could not read BV1 this time ({type(e).__name__}). Trying again in {every}s.{X}"
            sys.stdout.write("\033[2J\033[H" + text + "\n")
            sys.stdout.flush()
            time.sleep(every)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
