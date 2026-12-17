"""Daily published-polls fetch for the JanAadhar tracker.

Runs in GitHub Actions, free, with no key or account. It reads the opinion-poll tables on three
English Wikipedia pages (UP 2027, Punjab 2027, the next Lok Sabha election) through Wikipedia's
REST API and saves them, as listed there, to polls.json. It keeps the poll figures, the agency,
the date, the sample size and the margin of error only, never any other page text.

Polls are shown apart from the prediction and never feed the perception score. They are state
level only, many give no sample size, and Wikipedia marks some as linked to a party, so the
page flags each of those. Text from Wikipedia is shared under CC BY-SA 4.0; the page credits it.
Run locally on saved pages with: python3 wiki/polls.py --local DIR (files UP.html, PB.html, LS.html).
"""
import datetime as dt
import html.parser
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = "JanAadharTracker-polls/1.0 (non-profit election tracker; GitHub Actions) python-urllib"
OUT = os.environ.get("POLLS_FILE") or "polls.json"
PAGES = {
    "UP": ("2027 Uttar Pradesh Legislative Assembly election", {"Opinion_polls": "Uttar Pradesh"}),
    "PB": ("2027 Punjab Legislative Assembly election", {"Opinion_polls": "Punjab"}),
    "LS": ("Opinion polling for the next Indian general election",
           {"Seats_and_vote_share_projections": "India", "Uttar_Pradesh": "Uttar Pradesh", "Punjab": "Punjab"}),
}
MAXROWS = 15
MONTHS = "january february march april may june july august september october november december"
SKIP_ROW = re.compile(r"election result|previous election|^average$|^result", re.I)


class Tables(html.parser.HTMLParser):
    """Collects every table with the id of the heading it sits under, and its cells with spans."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sec, self.head, self.skip, self.cell = None, None, 0, None
        self.stack, self.tables = [], []

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag in ("h2", "h3", "h4"):
            self.head = a.get("id", "")
        if tag in ("sup", "style", "script"):
            self.skip += 1
        if tag == "table":
            self.stack.append({"sec": self.sec, "rows": []})
        elif self.stack:
            t = self.stack[-1]
            if tag == "tr":
                t["rows"].append([])
            elif tag in ("td", "th"):
                if not t["rows"]:
                    t["rows"].append([])
                n = lambda k: max(1, min(50, int(re.sub(r"\D", "", a.get(k) or "1") or 1)))
                self.cell = {"t": "", "h": tag == "th", "rs": n("rowspan"), "cs": n("colspan")}
                t["rows"][-1].append(self.cell)
            elif tag == "br" and self.cell is not None:
                self.cell["t"] += " "

    def handle_endtag(self, tag):
        if tag in ("sup", "style", "script") and self.skip:
            self.skip -= 1
        if tag in ("h2", "h3", "h4") and self.head is not None:
            self.sec, self.head = self.head, None
        if tag in ("td", "th"):
            self.cell = None
        if tag == "table" and self.stack:
            self.tables.append(self.stack.pop())
            self.cell = None

    def handle_data(self, d):
        if not self.skip and self.cell is not None:
            self.cell["t"] += d


def grid(rows):
    out, span = [], {}
    for r, row in enumerate(rows):
        line, c, i = [], 0, 0
        while i < len(row) or (r, c) in span:
            if (r, c) in span:
                line.append(span.pop((r, c)))
                c += 1
                continue
            x = row[i]
            i += 1
            v = {"t": re.sub(r"\s+", " ", x["t"]).strip(), "h": x["h"]}
            for _ in range(x["cs"]):
                line.append(v)
                for dr in range(1, x["rs"]):
                    span[(r + dr, c)] = v
                c += 1
        out.append(line)
    return out


def num(s):
    """Midpoint of a figure such as '44', '42.13%' or '66-79'; None if not a number."""
    s = (s or "").replace(",", "").replace("%", "").replace("±", "").strip()
    m = re.findall(r"\d+(?:\.\d+)?", s)
    if not m or re.search(r"[a-zA-Z]", s):
        return None
    v = [float(x) for x in m[:2]]
    return sum(v) / len(v)


def clip(s, n):
    return (s or "").strip()[:n]


def parse_table(g, region):
    heads = [r for r in g if r and all(c["h"] or not c["t"] for c in r) and any(c["t"] for c in r)]
    if not heads:
        return None
    best = max(heads, key=lambda r: len({c["t"] for c in r if c["t"]}))
    names = [c["t"] for c in best]
    low = [n.lower() for n in names]
    find = lambda *ws: next((i for i, n in enumerate(low) if any(w in n for w in ws)), None)
    di, ai = find("date"), find("agency", "pollster")
    si, mi, li = find("sample"), find("margin"), find("lead")
    if di is None or ai is None:
        return None
    fixed = {di, ai, si, mi, li} | {i for i, n in enumerate(low) if n in ("ref", "refs", "")}
    cols = [i for i in range(len(names)) if i not in fixed]
    if not cols:
        return None
    rows = []
    for r in g:
        if r is best or r in heads or len(r) < len(names):
            continue
        texts = [c["t"] for c in r]
        top = max(texts.count(x) for x in set(texts) if x) if any(texts) else 0
        if top * 2 >= len(texts):  # a note spanning the whole row
            continue
        date, agency = texts[di], texts[ai]
        if not agency or SKIP_ROW.search(agency) or SKIP_ROW.search(date):
            continue
        if not (re.search(r"\b(19|20)\d\d\b", date) or any(m in date.lower() for m in MONTHS.split())):
            continue
        sample = texts[si] if si is not None else ""
        flags = []
        if not re.search(r"\d", sample):
            flags.append("noSample")
            sample = ""
        if re.search(r"affiliat", agency, re.I):
            flags.append("affiliated")
        if re.search(r"poll of polls", agency, re.I):
            flags.append("pollOfPolls")
        rows.append({
            "date": clip(date, 30), "agency": clip(agency, 90), "sample": clip(sample, 30),
            "moe": clip(texts[mi], 20) if mi is not None and re.search(r"\d", texts[mi]) else "",
            "v": [clip(texts[i], 20) for i in cols], "lead": clip(texts[li], 20) if li is not None else "",
            "flags": flags,
        })
        if len(rows) >= MAXROWS:
            break
    if not rows:
        return None
    pct = sum(1 for x in rows for v in x["v"] if "%" in v)
    sums = [sum(n for n in (num(v) for v in x["v"]) if n is not None) for x in rows]
    mid = sorted(sums)[len(sums) // 2] if sums else 0
    vote = pct > 0 or 90 <= mid <= 105
    return {"region": region, "kind": "vote" if vote else "seats", "cols": [clip(names[i], 30) for i in cols], "rows": rows}


def fetch(title):
    url = "https://en.wikipedia.org/api/rest_v1/page/html/" + urllib.parse.quote(title.replace(" ", "_"), safe="")
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf8")
        except Exception as e:  # network or rate limit: wait and try again
            print(f"{title}: try {i + 1} failed: {e}", file=sys.stderr)
            time.sleep(10 * (i + 1))
    return None


def main():
    local = sys.argv[sys.argv.index("--local") + 1] if "--local" in sys.argv else None
    try:
        old = json.load(open(OUT, encoding="utf8"))
    except Exception:
        old = {}
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "source": "English Wikipedia, opinion poll tables as listed there",
           "license": "CC BY-SA 4.0", "pages": {}, "polls": {}, "problems": []}
    for el, (title, secs) in PAGES.items():
        out["pages"][el] = {"title": title, "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))}
        html_ = open(os.path.join(local, el + ".html"), encoding="utf8").read() if local else fetch(title)
        tabs = []
        if html_:
            p = Tables()
            p.feed(html_)
            for t in p.tables:
                if t["sec"] in secs:
                    x = parse_table(grid(t["rows"]), secs[t["sec"]])
                    if x:
                        tabs.append(x)
        if tabs:
            out["polls"][el] = tabs
        else:  # keep yesterday's tables rather than show nothing
            out["problems"].append(f"{el}: no poll tables read today")
            if isinstance(old.get("polls"), dict) and old["polls"].get(el):
                out["polls"][el] = old["polls"][el]
        if not local:
            time.sleep(2)
    with open(OUT, "w", encoding="utf8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    n = sum(len(t["rows"]) for v in out["polls"].values() for t in v)
    print(f"wrote {OUT}: {n} poll rows; problems: {out['problems'] or 'none'}")


if __name__ == "__main__":
    main()
