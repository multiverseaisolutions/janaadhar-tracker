"""Daily Wikipedia page-views fetch for the JanAadhar tracker ("attention" signal).

Runs in GitHub Actions, free, with no key or account. For each key seat in wiki/seats.json
it finds the constituency's Wikipedia page and the sitting member's page (English, plus the
Hindi or Punjabi version where one exists), then reads daily page views from the Wikimedia
pageviews API. It stores counts and page titles only, never any page text.

Output: attention.json (served by GitHub Pages) and wiki/titles.json (the pages it picked,
cached so later runs are quick; edit an entry and set "manual": true to fix it by hand).

Attention is not support: a spike can follow a scandal as easily as good news, so the page
shows it apart from the prediction and it never feeds the perception score.
"""
import datetime as dt
import difflib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Generic client name, as Wikimedia's User-Agent policy asks; no personal details.
UA = "JanAadharTracker-attention/1.0 (non-profit election tracker; GitHub Actions) python-urllib"
SEATS = "wiki/seats.json"
TITLES = "wiki/titles.json"
OUT = os.environ.get("OUT_FILE") or "attention.json"
DAYS = 28
RECENT = 7
HINDI_STATES = {"uttar pradesh", "bihar", "madhya pradesh", "rajasthan", "haryana", "jharkhand",
                "chhattisgarh", "delhi", "uttarakhand", "himachal pradesh", "chandigarh"}
calls = 0


T0 = time.monotonic()
BUDGET = float(os.environ.get("BUDGET_MIN", "30")) * 60  # stop new lookups after this, then save what we have
PAUSE = float(os.environ.get("PAUSE", "1.0"))  # seconds between requests; Wikimedia limits busy clients


class Fail(Exception):
    pass


def get(url, tries=5):
    global calls
    for i in range(tries):
        calls += 1
        time.sleep(PAUSE)  # one request at a time, gently
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                try:
                    return json.load(r)
                except ValueError:
                    raise Fail("bad JSON")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                try:
                    wait = int(e.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0
                time.sleep(min(90, max(wait, 10 * 2 ** i)))
                continue
            raise Fail(f"HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError) as e:
            if i < tries - 1:
                time.sleep(10 * (i + 1))
                continue
            raise Fail(type(e).__name__)


def mw(lang, **params):
    params.update(format="json", formatversion="2")
    return get(f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)) or {}


def norm(s):
    s = s.lower().replace("&", " and ")
    s = re.sub(r"\(.*?\)", " ", s)
    return [w for w in re.findall(r"[a-z]+", s)]


HONORIFICS = {"dr", "mohd", "md", "mohammad", "shri", "smt", "sri", "kumari", "km", "adv", "er", "prof"}


def name_tokens(s):
    return [w for w in norm(s) if len(w) > 1 and w not in HONORIFICS]


def tok_match(a, b):
    return a == b or (len(a) > 3 and len(b) > 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def name_score(person, title):
    p, t = name_tokens(person), name_tokens(title)
    if not p or not t:
        return 0
    hits = sum(1 for w in p if any(tok_match(w, x) for x in t))
    joined = difflib.SequenceMatcher(None, "".join(sorted(p)), "".join(sorted(t))).ratio()
    if hits >= 2 or (hits >= 1 and len(p) == 1 and len(t) <= 2) or joined >= 0.88:
        return hits + joined
    return 0


def page_info(titles):
    """Canonical title, disambiguation flag and categories for up to a few en titles."""
    r = mw("en", action="query", titles="|".join(titles), redirects="1",
           prop="categories|pageprops", cllimit="max", ppprop="disambiguation")
    out = {}
    for p in (r.get("query") or {}).get("pages", []):
        if p.get("missing") or p.get("invalid"):
            continue
        out[p["title"]] = {"disamb": "disambiguation" in (p.get("pageprops") or {}),
                           "cats": [c["title"].lower() for c in p.get("categories", [])]}
    return out


def state_ok(info, state, el, seat=""):
    st = " ".join(norm(state))
    if seat and set(norm(seat_name(seat))) <= set(st.split()):
        # A seat that is the whole territory (Chandigarh, Lakshadweep): any constituency category will do.
        return any("constituenc" in c for c in info["cats"])
    # Words that name the state on their own ("pradesh" alone would also match Himachal or Madhya Pradesh).
    words = [w for w in st.split() if len(w) > 3 and w not in {"pradesh", "nagar", "haveli"}]
    kind = "lok" if el == "LS" else "assembly"
    for c in info["cats"]:
        c2 = " ".join(norm(c))
        if "constituenc" in c2 and kind in c2.split() and (st in c2 or any(w in c2.split() for w in words)):
            return True
    return False


def seat_name(seat):
    s = seat.replace("&", "and")
    return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in s.split())


def find_constituency(seat, state, el):
    kind = "Lok Sabha constituency" if el == "LS" else "Assembly constituency"
    name = seat_name(seat)
    guesses = [f"{name} {kind}", f"{name}, {state} {kind}", f"{name} ({state} {kind})",
               f"{name} ({kind})", f"{name.replace(' ', '')} {kind}"]
    info = page_info(guesses)
    low = [g.lower() for g in guesses]
    # Exact guesses first, in our order of preference, then pages a guess redirected to.
    order = [t for g in low for t in info if t.lower() == g] + [t for t in info if t.lower() not in low]
    for title in order:
        i = info[title]
        if not i["disamb"] and state_ok(i, state, el, seat):
            return title
    # Fall back to a search, checking the state from the page's categories.
    r = mw("en", action="query", list="search", srnamespace="0", srlimit="10",
           srsearch=f'"{name}" {state} {kind}')
    want = name.lower().replace(" ", "")
    hits = [h["title"] for h in (r.get("query") or {}).get("search", [])
            if "constituency" in h["title"].lower() and want in h["title"].lower().replace(" ", "")]
    if hits:
        info = page_info(hits[:5])
        for h in hits[:5]:
            i = info.get(h)
            if i and not i["disamb"] and state_ok(i, state, el, seat):
                return h
    return None


def find_member(member, constituency):
    if not member or not constituency:
        return None
    r = mw("en", action="parse", page=constituency, prop="links", redirects="1")
    links = [l["title"] for l in (r.get("parse") or {}).get("links", [])
             if l.get("ns") == 0 and l.get("exists", True)]
    best, score = None, 0
    for t in links:
        s = name_score(member, t)
        if s > score:
            best, score = t, s
    if not best:
        return None
    info = page_info([best])
    for title, i in info.items():
        cats = " ".join(i["cats"])
        if not i["disamb"] and ("members of" in cats or "lok sabha" in cats or "politicians" in cats
                                 or "legislative assembly" in cats):
            return title
    return None


def langlinks(title, langs):
    if not title or not langs:
        return {}
    r = mw("en", action="query", titles=title, redirects="1", prop="langlinks", lllimit="max")
    out = {}
    for p in (r.get("query") or {}).get("pages", []):
        for l in p.get("langlinks", []):
            if l.get("lang") in langs and l.get("title"):
                out[l["lang"]] = l["title"]
    return out


def views(lang, title, start, end):
    t = urllib.parse.quote(title.replace(" ", "_"), safe="")
    url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{lang}.wikipedia/"
           f"all-access/user/{t}/daily/{start:%Y%m%d}00/{end:%Y%m%d}00")
    r = get(url) or {}
    by = {}
    for it in r.get("items", []):
        by[it["timestamp"][:8]] = int(it.get("views", 0))
    return [by.get((start + dt.timedelta(days=i)).strftime("%Y%m%d"), 0) for i in range(DAYS)]


def flag(v7, base_avg, v28):
    if v28 < 50:
        return "low"  # too few views to read anything into
    if base_avg <= 0:
        return "spike" if v7 >= 70 else "low"
    ratio = (v7 / RECENT) / base_avg
    if ratio >= 2 and v7 >= 70:
        return "spike"
    if ratio >= 1.3:
        return "up"
    if ratio <= 0.7:
        return "down"
    return "steady"


def main():
    seats = json.load(open(SEATS, encoding="utf-8"))
    try:
        cache = json.load(open(TITLES, encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    cache.pop("note", None)
    today = dt.datetime.now(dt.timezone.utc).date()
    end = today - dt.timedelta(days=1)  # yesterday is the newest full day
    start = end - dt.timedelta(days=DAYS - 1)
    out = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "source": "Wikimedia pageviews API, views by people (not bots), all devices",
           "start": start.isoformat(), "end": end.isoformat(), "days": DAYS, "recent": RECENT,
           "rule": "spike: last 7 days' daily average is at least 2x the 21 days before and at least 70 views; "
                   "up: at least 1.3x; down: 0.7x or less; low: under 50 views in 28 days",
           "seats": {}}
    problems = []
    try:  # yesterday's file, so a seat whose fetch fails keeps its last numbers instead of showing zero
        prev = {f"{el}-{r['seatNo']}": r for el, rows in json.load(open(OUT, encoding="utf-8")).get("seats", {}).items()
                for r in rows}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        prev = {}
    for el in ("UP", "PB", "LS"):
        rows = []
        for s in seats.get(el, []):
            key = f"{el}-{s['seatNo']}"
            c = cache.get(key) or {}
            st = s.get("state", "")
            langs = []
            if el == "PB" or st.lower() == "punjab":
                langs.append("pa")
            if st.lower() in HINDI_STATES:
                langs.append("hi")
            late = time.monotonic() - T0 > BUDGET
            if late and not c:
                problems.append(f"{key} skipped: out of time")
            if not c.get("manual") and not late:
                try:
                    if not c.get("seat") or c.get("seatFor") != s["seat"]:
                        c["seat"] = find_constituency(s["seat"], st, el)
                        c["seatFor"] = s["seat"]
                        c.pop("other", None)
                    if c.get("member") is None or c.get("memberFor") != s.get("member"):
                        c["member"] = find_member(s.get("member"), c.get("seat"))
                        c["memberFor"] = s.get("member")
                        c.pop("other", None)
                    if "other" not in c:
                        c["other"] = {role: langlinks(c.get(role), langs) for role in ("seat", "member")}
                except Exception as e:  # keep going; one seat's lookup must not stop the run
                    problems.append(f"{key} lookup: {e if isinstance(e, Fail) else type(e).__name__}")
                cache[key] = c
            pages = []
            for role in ("seat", "member"):
                if c.get(role):
                    pages.append(("en", role, c[role]))
                for lg, tt in sorted(((c.get("other") or {}).get(role) or {}).items()):
                    pages.append((lg, role, tt))
            daily = [0] * DAYS
            prow = []
            for lg, role, tt in pages:
                if time.monotonic() - T0 > BUDGET + 600:
                    problems.append(f"{key} views: out of time")
                    break
                try:
                    v = views(lg, tt, start, end)
                except Exception as e:
                    problems.append(f"{key} views {lg}: {e if isinstance(e, Fail) else type(e).__name__}")
                    continue
                daily = [a + b for a, b in zip(daily, v)]
                prow.append({"lang": lg, "role": role, "title": tt,
                             "v7": sum(v[-RECENT:]), "v28": sum(v)})
            if pages and not prow and prev.get(key, {}).get("pages"):
                old = dict(prev[key])
                old["stale"] = True
                rows.append(old)
                continue
            v7, v28 = sum(daily[-RECENT:]), sum(daily)
            base = sum(daily[:-RECENT]) / (DAYS - RECENT)
            rows.append({"seatNo": s["seatNo"], "seat": s["seat"], "state": st,
                         "member": s.get("member", ""), "pages": prow, "v7": v7, "v28": v28,
                         "ratio": round((v7 / RECENT) / base, 2) if base > 0 else None,
                         "flag": flag(v7, base, v28) if prow else "none", "daily": daily})
        out["seats"][el] = rows
    out["calls"] = calls
    out["problems"] = problems[:50]
    out["ok"] = len(problems) < 30
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    note = ("Wikipedia pages the attention job picked for each key seat. seat = constituency page, "
            "member = sitting member's page, other = the same pages in Hindi (hi) or Punjabi (pa). "
            "To fix one, edit it and add \"manual\": true so the job leaves it alone. null = not found.")
    with open(TITLES, "w", encoding="utf-8") as f:
        f.write(json.dumps({"note": note, **dict(sorted(cache.items()))}, ensure_ascii=False, indent=1))
    found = sum(1 for el in out["seats"] for r in out["seats"][el] if r["pages"])
    print(f"seats with pages: {found}/{sum(len(v) for v in out['seats'].values())}, calls: {calls}, problems: {len(problems)}")
    for p in problems[:20]:
        print(" ", p)
    if found == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
