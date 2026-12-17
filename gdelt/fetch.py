"""Daily GDELT news count for the JanAadhar tracker (an extra "attention" signal).

Runs in GitHub Actions, free, with no key or account. GDELT (https://www.gdeltproject.org/) is an
open news archive that machine-translates news in 65 languages; its data may be used for any
purpose if GDELT is credited. For each key seat in wiki/seats.json this asks GDELT's DOC 2.0 API
how many Indian news articles from the last 7 days name the seat together with an election word
(MLA, MP, assembly, constituency, election...). It saves the count, a split by language, and up to
3 headlines with links. It stores no article text.

The count is attention, not support, and seats that share a name with another place can be
over-counted, so the page shows it beside the Wikipedia views and it never feeds the score.
GDELT asks for at most one request every 5 seconds, so the job waits 6 seconds between seats.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "JanAadharTracker-gdelt/1.0 (non-profit election tracker; GitHub Actions) python-urllib"
SEATS = "wiki/seats.json"
OUT = os.environ.get("GDELT_FILE") or "gdelt.json"
PAUSE = float(os.environ.get("PAUSE", "6"))
LIMIT = int(os.environ.get("SEAT_LIMIT", "0") or 0)
WORDS = {"UP": "(MLA OR assembly OR constituency OR election OR vidhan)",
         "PB": "(MLA OR assembly OR constituency OR election OR vidhan OR halqa)",
         "LS": "(MP OR \"Lok Sabha\" OR constituency OR election)"}


def name(s):
    s = s.split("&")[0].strip()
    return s.title() if s.isupper() else s


def ask(q, tries=4):
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
        {"query": q, "mode": "artlist", "maxrecords": "75", "format": "json", "timespan": "7d", "sort": "datedesc"})
    for i in range(tries):
        time.sleep(PAUSE * (1 + 2 * i))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read().decode("utf8", "replace").strip()
            if not body:
                return []
            if not body.startswith("{"):
                raise ValueError(body[:120])
            return json.loads(body).get("articles") or []
        except (urllib.error.URLError, ValueError, TimeoutError) as e:
            print(f"try {i + 1}: {e}", file=sys.stderr)
    return None


def main():
    seats = json.load(open(SEATS, encoding="utf8"))
    try:
        old = json.load(open(OUT, encoding="utf8"))
    except Exception:
        old = {}
    now = dt.datetime.now(dt.timezone.utc)
    out = {"generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": "GDELT Project DOC 2.0 API (https://www.gdeltproject.org/)",
           "days": 7, "rule": "Indian news articles in the last 7 days that name the seat with an election word",
           "seats": {}, "problems": [], "calls": 0}
    for el in ("UP", "PB", "LS"):
        rows = []
        for s in seats.get(el, [])[: LIMIT or None]:
            nm = name(s["seat"])
            q = f'"{nm}" {WORDS[el]} sourcecountry:india'
            arts = ask(q)
            out["calls"] += 1
            row = {"seatNo": s["seatNo"], "seat": s["seat"], "state": s.get("state", "")}
            if arts is None:
                out["problems"].append(f"{el}-{s['seatNo']}: GDELT did not answer")
                prev = next((r for r in (old.get("seats") or {}).get(el, []) if r.get("seatNo") == s["seatNo"]), None)
                if prev:
                    row.update({k: prev[k] for k in ("n", "langs", "top") if k in prev}, stale=True)
                rows.append(row)
                continue
            langs = {}
            for a in arts:
                lg = str(a.get("language") or "?")[:20]
                langs[lg] = langs.get(lg, 0) + 1
            top = [{"title": str(a.get("title") or "")[:160], "url": a.get("url"), "domain": str(a.get("domain") or "")[:60],
                    "date": str(a.get("seendate") or "")[:8], "lang": str(a.get("language") or "")[:20]}
                   for a in arts[:3] if str(a.get("url") or "").startswith("https://")]
            row.update(n=len(arts), langs=langs, top=top)
            rows.append(row)
        out["seats"][el] = rows
    with open(OUT, "w", encoding="utf8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    got = sum(1 for v in out["seats"].values() for r in v if "n" in r and not r.get("stale"))
    print(f"wrote {OUT}: {got} seats read, {out['calls']} calls, problems: {len(out['problems'])}")


if __name__ == "__main__":
    main()
