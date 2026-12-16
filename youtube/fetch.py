"""Daily YouTube fetch for the JanAadhar tracker.

Runs in GitHub Actions with the YOUTUBE_API_KEY repo secret. For each key seat in
youtube/seats.json it does one YouTube search (100 quota units), one stats lookup
(1 unit) and top comments for up to 5 videos, those naming the seat first (1 unit each).
A full run is about 6,400 of the free 10,000 units a day. It writes youtube/data.json.
A full run also keeps a research record: the day's raw file as youtube/raw/<date>.json.gz
(raw text, never edited; kept 30 days, as YouTube's policies require) and one row per seat in
youtube/collection-log.csv (counts and queries only, no YouTube text).
It never prints the key. Scoring is done later by the daily Claude run.
"""
import csv
import datetime as dt
import gzip
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://www.googleapis.com/youtube/v3/"
KEY = os.environ.get("YOUTUBE_API_KEY", "")
LIMIT = int(os.environ.get("SEAT_LIMIT", "0") or 0)  # seats per election, 0 = all
OUT = os.environ.get("OUT_FILE") or "youtube/data.json"  # push tests write youtube/test.json
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
units = 0


class ApiError(Exception):
    pass


def call(endpoint, cost, **params):
    global units
    params["key"] = KEY
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    units += cost
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e)["error"]
            reason = (err.get("errors") or [{}])[0].get("reason", "")
            msg = reason or str(err.get("message", ""))[:120]
        except Exception:
            msg = "http %s" % e.code
        raise ApiError(msg) from None


def short(s, n):
    return (s or "").replace("\n", " ").strip()[:n]


def seat(q, since, names=()):
    s = call("search", 100, part="snippet", q=q, type="video", maxResults=25,
             regionCode="IN", publishedAfter=since, order="relevance")
    ids = [i["id"]["videoId"] for i in s.get("items", []) if i.get("id", {}).get("videoId")]
    if not ids:
        return []
    v = call("videos", 1, part="snippet,statistics", id=",".join(ids), maxResults=50)
    vids = []
    for it in v.get("items", []):
        sn, st = it.get("snippet", {}), it.get("statistics", {})
        vids.append({
            "t": short(sn.get("title"), 140),
            "u": "https://www.youtube.com/watch?v=" + it["id"],
            "c": short(sn.get("channelTitle"), 60),
            "v": int(st.get("viewCount", 0) or 0),
            "p": (sn.get("publishedAt") or "")[:10],
            "cc": int(st.get("commentCount", 0) or 0),
            "d": short(sn.get("description"), 150),
        })
    # Videos that name the seat come first, so popular off-topic videos (songs etc.)
    # do not push the relevant ones out of the 15 kept.
    low = [n.lower() for n in names]
    named = lambda x: any(n in (x["t"] + " " + x["d"]).lower() for n in low)
    vids.sort(key=lambda x: (not named(x), -x["v"]))
    vids = vids[:15]
    # Comments: up to 5 videos with 3+ comments, videos that name the seat first, then by comment count,
    # so a popular off-topic video does not take a comment slot from a video about the seat.
    for x in sorted([x for x in vids if x["cc"] >= 3], key=lambda x: (not named(x), -x["cc"]))[:5]:
        try:
            c = call("commentThreads", 1, part="snippet", videoId=x["u"].split("=")[-1],
                     order="relevance", maxResults=50, textFormat="plainText")
            x["comments"] = [{
                "c": short(t["snippet"]["topLevelComment"]["snippet"].get("textDisplay"), 200),
                "l": int(t["snippet"]["topLevelComment"]["snippet"].get("likeCount", 0) or 0),
            } for t in c.get("items", [])]
        except ApiError as e:
            x["commentsError"] = str(e)
    return vids


def main():
    now = dt.datetime.now(dt.timezone.utc)
    out = {"date": now.astimezone(IST).date().isoformat(), "fetchedAt": now.isoformat(timespec="seconds"),
           "window": "last 30 days", "seatLimit": LIMIT or None}
    if not KEY:
        out.update(ok=False, status="The YOUTUBE_API_KEY secret is missing or empty.")
        json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
        print(out["status"])
        return
    since = (now - dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cfg = json.load(open("youtube/seats.json", encoding="utf-8"))
    seats, errors, stop = {}, 0, None
    for el in ("UP", "PB", "LS"):
        for s in cfg.get(el, [])[: LIMIT or None]:
            k = "%s-%s" % (el, s["seatNo"])
            if stop:
                seats[k] = {"el": el, "seatNo": s["seatNo"], "error": stop}
                continue
            try:
                seats[k] = {"el": el, "seatNo": s["seatNo"], "q": s["q"], "videos": seat(s["q"], since, s.get("names", []))}
            except ApiError as e:
                errors += 1
                seats[k] = {"el": el, "seatNo": s["seatNo"], "error": str(e)}
                if str(e) in ("quotaExceeded", "dailyLimitExceeded", "keyInvalid", "forbidden",
                              "accessNotConfigured", "badRequest", "API_KEY_INVALID"):
                    stop = str(e)
    ok = errors == 0
    out.update(ok=ok, unitsUsed=units, seats=seats,
               status="ok" if ok else "%d seat searches failed; first stop reason: %s" % (errors, stop or "see seats"))
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if OUT == "youtube/data.json":
        try:
            log_run(out)
        except Exception as e:  # the day's data.json must still be saved
            print("research log not written:", type(e).__name__)
    print("seats:", len(seats), "errors:", errors, "units:", units, "status:", out["status"])


LOG = "youtube/collection-log.csv"
LOG_COLS = ["fetched_at_utc", "date_ist", "source", "api_version", "client", "search_params", "seat",
            "query", "videos_kept", "videos_naming_seat", "comment_videos", "comments", "error",
            "run_units", "raw_file"]


def log_run(out):
    """Research record of a full run: raw archive plus one log row per seat."""
    os.makedirs("youtube/raw", exist_ok=True)
    raw = "youtube/raw/%s.json.gz" % out["date"]
    with gzip.open(raw, "wt", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    # YouTube API Developer Policies (III.E.4): stored API data must be deleted or refreshed
    # within 30 days, so raw files older than 30 days are removed. The log keeps no YouTube text.
    cut = (dt.date.fromisoformat(out["date"]) - dt.timedelta(days=30)).isoformat()
    for name in os.listdir("youtube/raw"):
        if name.endswith(".json.gz") and name[:10] < cut:
            os.remove(os.path.join("youtube/raw", name))
    cfg = json.load(open("youtube/seats.json", encoding="utf-8"))
    names = {"%s-%s" % (el, s["seatNo"]): [n.lower() for n in s.get("names", [])]
             for el in ("UP", "PB", "LS") for s in cfg.get(el, [])}
    new = not os.path.exists(LOG)
    with open(LOG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(LOG_COLS)
        for k, s in out.get("seats", {}).items():
            vids = s.get("videos", [])
            low = names.get(k, [])
            w.writerow([out["fetchedAt"], out["date"], "YouTube", "Data API v3", "Python urllib (no client library)",
                        "search.list type=video regionCode=IN order=relevance maxResults=25 publishedAfter=-30d; "
                        "videos.list; commentThreads.list order=relevance maxResults=50 textFormat=plainText",
                        k, s.get("q", ""), len(vids),
                        sum(any(n in (v["t"] + " " + v["d"]).lower() for n in low) for v in vids),
                        sum("comments" in v for v in vids), sum(len(v.get("comments", [])) for v in vids),
                        s.get("error", ""), out.get("unitsUsed", ""), raw])


if __name__ == "__main__":
    sys.exit(main())
