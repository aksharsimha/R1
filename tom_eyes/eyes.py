"""TOM'S 500 EYES: every official company announcement on NSE, saved with its time and sorted by whether it matters.
Only reads NSE's own public feed, at most every 5 minutes (what the feed asks for). No FYERS, no Google News, no AI, no trading; TOM doesn't read it yet.

  eyes.py look            one look: save what is new
  eyes.py watch [hours]   a look every 5 minutes
  eyes.py show [n]        the latest ones that matter
Saved in ~/TOM_eyes (laptop only, not OneDrive), one file a day: ann_YYYY-MM-DD.jsonl"""
import csv, hashlib, html, json, os, re, sys, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
IST = timezone(timedelta(hours=5, minutes=30)); HOME = os.environ.get("EYES_HOME", os.path.expanduser("~/TOM_eyes")); EVERY = 300
FEED = "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"; LIST = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"

# First match wins. (kind, does it matter?, words in the subject or the text)
KINDS = [("strange move", True, r"price movement|spurt in volume|significant movement in price|increase in volume"),
         ("fund price", False, r"declaration of nav|net asset value"),
         ("paperwork", False, r"trading window|newspaper|record date|certificate|esop|esos|noc/|redemption|payment of interest|shareholders? meeting|postal ballot|scrutin|srutin|voting result|regulation 74|security cover|loss of share|duplicate share|closure of|investor (meet|call)|institutional investor|con\. ?call|investor presentation|allotment of|book closure|commercial paper"),
         ("results", True, r"financial result|unaudited|audited|quarterly result"),
         ("order won", True, r"bagging|receiving of orders|awarded|letter of (award|acceptance|intent)|work order|new order|receipt of order|contract"),
         ("trouble", True, r"action\(?s?\)? (initiated|taken)|orders? passed|penalt|fraud|default|insolvency|show cause|raid|search and seizure|litigation|dispute|demand order|resignation.*auditor|suspen|strike|fire |accident|disruption|downgrad"),
         ("deal", True, r"acqui|merger|amalgamation|demerger|restructuring|joint venture|takeover|scheme of arrangement|slump sale|divest|sale of|stake|agreement|mou|tie-?up|partnership"),
         ("money", True, r"dividend|bonus|split|sub-?division|buy-?back|fund ?raising|raising of funds|preferential|rights issue|qip|credit rating|upgrad"),
         ("growth", True, r"capacity|commencement|launch|commission|expansion|new (plant|product|facility)|approval|patent|usfda|drug"),
         ("board", True, r"outcome of board meeting"), ("people", False, r"director|kmp|smp|management|appointment|resignation|demise|auditor"), ("clarification", True, r"clarification"), ("press release", True, r"press release|media release")]


def kind(subject, text):
    for where in (subject, text):
        for k, big, words in KINDS:
            if re.search(words, where, re.I): return k, big
    return "other", False


def plain(name): return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(limited|ltd|the|company|co|corporation|corp|india|\(i\))\b", "", name.lower().replace("&", "and")))


def names(path=None):
    """Company name -> symbol, from NSE's own list (saved once a week)."""
    path = path or os.path.join(HOME, "EQUITY_L.csv")
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > 7 * 86400: open(path, "wb").write(ask(LIST)[0])
    out, twice = {}, set()
    for r in csv.reader(open(path, encoding="utf-8")):
        if len(r) > 2 and r[0] != "SYMBOL":
            for k in (plain(r[1]),):
                if k in out and out[k] != r[0]: twice.add(k)
                out[k] = r[0].strip()
    return {k: v for k, v in out.items() if k and k not in twice}, set(out.values())


def ask(url, tag=""):
    """GET url; returns (body, tag). ETAGWASTE (22 Dec): NSE ignores the ETag alone, so the tag now holds the ETag AND the
    Last-Modified date ("etag\\nlast-modified"; an old one-line etag.txt still works) and both are sent back. 304 = no change."""
    etag, _, since = (tag or "").partition("\n")
    headers = {"User-Agent": "Mozilla/5.0", **({"If-None-Match": etag} if etag else {}), **({"If-Modified-Since": since} if since else {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
            new_etag, new_since = r.headers.get("ETag", ""), r.headers.get("Last-Modified", "")
            return r.read(), (f"{new_etag}\n{new_since}" if new_since else new_etag)
    except urllib.error.HTTPError as e:
        if e.code == 304: return b"", tag                                # nothing new since the last look
        raise


def read(xml, by_name, symbols, seen_at):
    out = []
    for i in ET.fromstring(xml).iter("item"):
        g = {c.tag: html.unescape((c.text or "").strip()) for c in i}; text, _, subject = g.get("description", "").rpartition("|SUBJECT:")
        try: at = datetime.strptime(g["pubDate"], "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except (KeyError, ValueError): continue
        text = re.sub(r"\s+", " ", text or g.get("description", "")).strip(" |"); subject = subject.strip(); company = g.get("title", ""); link = g.get("link", ""); m = re.search(r"/corporate/([^/]+?)_\d{8,}", link); sym = m[1].upper() if m and m[1].upper() in symbols else by_name.get(plain(company), "")
        k, big = kind(re.sub(r"-XBRL$", "", subject), text); out.append(dict(id=hashlib.sha1(f"{g['pubDate']}|{company}|{subject}|{link}".encode()).hexdigest()[:16], at=at.isoformat(), seen=seen_at.isoformat(timespec="seconds"), symbol=sym, company=company, kind=k, matters=bool(big and sym), subject=subject, text=text[:600], link=link))
    return out


def book(day): return os.path.join(HOME, f"ann_{day}.jsonl")


def saved(day):
    try: return [json.loads(l) for l in open(book(day), encoding="utf-8")]
    except FileNotFoundError: return []


def look(now=None, fetch=ask):
    """One look. Returns the new announcements."""
    os.makedirs(HOME, exist_ok=True); now = now or datetime.now(IST); tagf = os.path.join(HOME, "etag.txt"); tag = open(tagf).read() if os.path.exists(tagf) else ""; xml, new_tag = fetch(FEED, tag)
    looked(now)
    if not xml: return []
    by, sy = names(); rows = read(xml, by, sy, now); fresh = []
    for day in sorted({r["at"][:10] for r in rows}):
        have = {r["id"] for r in saved(day)}; add = []
        for r in sorted((r for r in rows if r["at"][:10] == day), key=lambda r: r["at"]):
            if r["id"] not in have: have.add(r["id"]); add.append(r)
        if add:
            with open(book(day), "a", encoding="utf-8") as fh: fh.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in add))
            fresh += add
    open(tagf, "w").write(new_tag or ""); return fresh                    # only after everything is saved: a crash means one more read, never a gap


def looked(now=None):
    """The last look of each day. Given a time, remembers it. The feed holds the whole day, so one look covers the day up to then."""
    path = os.path.join(HOME, "looks.json")
    try:
        with open(path) as fh: L = json.load(fh)
    except (OSError, ValueError): L = {}
    if now:
        L[now.date().isoformat()] = now.isoformat(timespec="seconds")
        with open(path + ".new", "w") as fh: json.dump(L, fh)
        os.replace(path + ".new", path)
    return L


def why_moved(symbol, day):
    """Official reasons for a move: announcements that matter from the last close to that day's close."""
    d = datetime.fromisoformat(day).replace(tzinfo=IST); back = {0: 3, 6: 2}.get(d.weekday(), 1); a = d + timedelta(hours=15.5) - timedelta(days=back)      # on a Monday: since Friday's close
    return [r for n in range(back, -1, -1) for r in saved((d - timedelta(days=n)).date().isoformat()) if r["symbol"] == symbol and r["matters"] and a <= datetime.fromisoformat(r["at"]) <= d + timedelta(hours=15.5)]


def main(a):
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")
    if a[:1] == ["show"]:
        for r in [r for r in saved(datetime.now(IST).date().isoformat()) if r["matters"]][-int(a[1]) if len(a) > 1 else -15:]: print(f"{r['at'][11:16]} {r['symbol']:12} {r['kind']:13} {r['text'][:110]}")
        return
    end = time.time() + (float(a[1]) if len(a) > 1 else 12) * 3600 if a[:1] == ["watch"] else 0
    while True:
        try: n = look(); print(f"{datetime.now(IST):%H:%M} {len(n)} new, {sum(r['matters'] for r in n)} matter", flush=True)
        except (OSError, ET.ParseError) as e: print(f"{datetime.now(IST):%H:%M} feed not readable ({type(e).__name__}), next look in 5 minutes", flush=True)
        if time.time() + EVERY > end: return
        time.sleep(EVERY)


if __name__ == "__main__": main(sys.argv[1:] or ["look"])
