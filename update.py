"""Reads the public numbers of the channels from YouTube and writes site/data.json and the logos.

Only public information, no login and no key. A channel that cannot be read keeps its last good numbers.
Run: python update.py
"""
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

CHANNELS = {  # handle: channel id
    "CosmosInMinutes": "UCo7KmzSJcSEgLfagdIF__zg",
    "TheWhatIfDay": "UCWJMI85-FDBSKG5izT1LoKA",
    "HappyTearsClub": "UC8znVW5dLB6BnClnJyUHvDA",
}
SITE = Path(__file__).parent / "site"
DATA = SITE / "data.json"
AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
CLIENT = {"client": {"clientName": "WEB", "clientVersion": "2.20261222.00.00", "hl": "en", "gl": "US"}}


def fetch(url, body=None, tries=4):
    headers = {"User-Agent": AGENT, "Accept-Language": "en-US", "Cookie": "SOCS=CAI"}
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=30) as r:
                return r.read()
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(2 ** n)


def api(name, **body):
    return json.loads(fetch(f"https://www.youtube.com/youtubei/v1/{name}?prettyPrint=false", {"context": CLIENT, **body}))


def find(node, key):
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        for v in node.values():
            yield from find(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from find(v, key)


def number(text):
    m = re.match(r"([\d.,]+)\s*([KMB]?)\b", text.strip())
    if not m:
        raise ValueError(f"not a number: {text!r}")
    return round(float(m[1].replace(",", "")) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m[2]])


def tab(cid, name):
    """The first page of a channel tab, and the ids of all long videos and Shorts listed in it."""
    for wait in (0, 3, 10):   # now and then YouTube sends the page without its data
        time.sleep(wait)
        html = fetch(f"https://www.youtube.com/channel/{cid}/{name}?hl=en&gl=US").decode()
        m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
        if m:
            break
    else:
        raise ValueError(f"no channel data in the {name} page")
    first = page = json.loads(m[1])
    long, shorts = set(), set()
    for _ in range(200):
        long |= {v["contentId"] for v in find(page, "lockupViewModel") if v.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO"}
        shorts |= {v["entityId"].removeprefix("shorts-shelf-item-") for v in find(page, "shortsLockupViewModel")}
        more = [t for c in find(page, "continuationItemRenderer") for t in find(c, "token")]
        # The first page can also hold a token for the channel's "about" panel, which is not in the grid.
        if not more:
            return first, long, shorts
        page = api("browse", continuation=more[-1])
    raise ValueError("the video list does not end")


def views(video):
    for block in find(api("updated_metadata", videoId=video), "videoViewCountRenderer"):
        text = block["viewCount"].get("simpleText") or "".join(r["text"] for r in block["viewCount"]["runs"])
        return 0 if text.lower().startswith("no ") else number(text)
    raise ValueError(f"no view count for {video}")


def read(handle, cid, old):
    first, long, shorts = tab(cid, "videos")
    _, long2, shorts2 = tab(cid, "shorts")   # without that kind of video YouTube shows the other tab instead
    long, shorts = long | long2, shorts | shorts2
    if (old.get("long_count") and not long) or (old.get("shorts_count") and not shorts):
        raise ValueError("the video list came back empty")
    header = json.dumps(first["header"], ensure_ascii=False)
    subs = re.search(r'"([\d.,]+[KMB]?|No) subscribers?\b', header)
    meta = next(find(first, "channelMetadataRenderer"))
    if not subs or meta["externalId"] != cid:
        raise ValueError("the channel page looks different")
    with ThreadPoolExecutor(4) as pool:
        long_views, shorts_views = sum(pool.map(views, sorted(long))), sum(pool.map(views, sorted(shorts)))
    logo = re.sub(r"=s\d+", "=s176", meta["avatar"]["thumbnails"][0]["url"])
    try:
        (SITE / "logos" / f"{handle}.jpg").write_bytes(fetch(logo, tries=2))
    except OSError as e:
        print(f"{handle}: logo not refreshed ({e})", file=sys.stderr)
    return {"handle": handle, "name": meta["title"], "subscribers": 0 if subs[1] == "No" else number(subs[1]),
            "long_views": long_views, "shorts_views": shorts_views, "long_count": len(long), "shorts_count": len(shorts),
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def main():
    (SITE / "logos").mkdir(parents=True, exist_ok=True)
    before = {c["handle"]: c for c in json.loads(DATA.read_text())["channels"]} if DATA.exists() else {}
    out, good = [], 0
    pool = ThreadPoolExecutor(len(CHANNELS))
    jobs = {handle: pool.submit(read, handle, cid, before.get(handle, {})) for handle, cid in CHANNELS.items()}
    for handle, job in jobs.items():
        try:
            out.append(job.result())
            good += 1
        except Exception as e:
            print(f"{handle}: not read, last numbers kept ({type(e).__name__}: {e})", file=sys.stderr)
            if handle in before:
                out.append(before[handle])
    DATA.write_text(json.dumps({"channels": out}, ensure_ascii=False, indent=1) + "\n")
    print(DATA.read_text())
    if good < len(CHANNELS):
        Path("incomplete").touch()   # the workflow still publishes, then turns red


if __name__ == "__main__":
    main()
