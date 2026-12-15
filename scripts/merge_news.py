#!/usr/bin/env python3
"""Merge newly collected news items into data/news.json, the list the site's database is filled from.

  python3 -I scripts/merge_news.py NEW_ITEMS.json [data/news.json]

NEW_ITEMS.json is a JSON list of items with the fields that scripts/push_supabase.py documents.
Items are checked, deduplicated by id and by URL, and items older than 45 days are pruned.
A push of data/news.json to main makes the "News to Supabase" workflow load it into the site."""
import sys, json, datetime, re

CATS = {"defense", "commercial", "uam", "policy", "business", "conflict"}
FIELDS = ["id", "category", "country", "country_en", "lang", "lat", "lon", "place", "published",
          "source", "title", "title_en", "title_ko", "url"]

def parse_time(s):
    d = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    if d.tzinfo is None: d = d.replace(tzinfo=datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc)

def url_key(u):
    u = re.sub(r"^https?://(www\.|m\.)?", "", str(u or "").strip().lower())
    base, _, query = u.split("#")[0].partition("?")
    # Keep the query (many Korean sites use articleView.html?idxno=...) but drop tracking parameters.
    query = "&".join(sorted(q for q in query.split("&") if q and not q.startswith(("utm_", "fbclid", "gclid"))))
    return base.rstrip("/") + ("?" + query if query else "")

def clean(n):
    if not isinstance(n, dict): raise ValueError("not an object")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", str(n.get("id", ""))): raise ValueError("bad id")
    if n.get("category") not in CATS: raise ValueError("bad category")
    if not str(n.get("url", "")).startswith("https://"): raise ValueError("url must be https")
    if not str(n.get("title", "")).strip(): raise ValueError("no title")
    lat, lon = float(n["lat"]), float(n["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180): raise ValueError("bad lat/lon")
    t = parse_time(n["published"])
    if t > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2): raise ValueError("published in the future")
    out = {k: n.get(k) for k in FIELDS if n.get(k) not in (None, "")}
    out.update(lat=lat, lon=lon, published=t.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return out

def main():
    if len(sys.argv) not in (2, 3): sys.exit(__doc__)
    new_path, path = sys.argv[1], (sys.argv[2] if len(sys.argv) == 3 else "data/news.json")
    try: items = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError: items = []
    new = json.load(open(new_path, encoding="utf-8"))
    if isinstance(new, dict): new = [new]
    by_id = {n["id"]: n for n in items}
    urls = {url_key(n.get("url")): n["id"] for n in items}
    added = updated = 0
    for raw in new:
        try: n = clean(raw)
        except Exception as e:
            print(f"skip {raw.get('id') if isinstance(raw, dict) else raw!r}: {e}"); continue
        other = urls.get(url_key(n["url"]))
        if other and other != n["id"]:
            print(f"skip {n['id']}: same url as {other}"); continue
        if n["id"] in by_id: updated += 1
        else: added += 1
        by_id[n["id"]] = n; urls[url_key(n["url"])] = n["id"]
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=45)
    keep = [n for n in by_id.values() if parse_time(n["published"]) >= cutoff]
    keep.sort(key=lambda n: (n["published"], n["id"]), reverse=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(n, ensure_ascii=False) for n in keep) + "\n]\n")
    print(f"added={added} updated={updated} pruned={len(by_id) - len(keep)} total={len(keep)}")

if __name__ == "__main__":
    main()
