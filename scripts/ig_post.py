#!/usr/bin/env python3
"""Publish today's queued Instagram post via the Instagram API (Instagram Login).

Queue layout (one folder per post, named by Korea date):
    instagram/queue/YYYY-MM-DD/
        1.jpg [2.jpg ...]   JPEG images, 4:5 (1080x1350) or 1:1. 2-10 images = carousel.
        reel.mp4            optional: published as a Reel instead of the images, which stay
                            as the fallback if Instagram rejects the video (scripts/ig_reel.js)
        caption.txt         post caption (UTF-8), at most 5 hashtags

Environment:
    IG_ACCESS_TOKEN   access token (GitHub secret). Either a Meta business system-user
                      token (never expires; used with IG_USER_ID on graph.facebook.com) or an
                      Instagram-Login user token (graph.instagram.com, no IG_USER_ID needed)
    IG_USER_ID        Instagram business account id (e.g. 17841427704312989)
    IG_LIVE           "true" to really publish; anything else = dry run
    POST_DATE         optional YYYY-MM-DD override (default: yesterday if missed,
                      else today once it is 22:00 KST)
    IMAGE_BASE_URL    public base URL where the repo files are served
                      (default: raw.githubusercontent.com/<repo>/<sha>/)
    VIDEO_BASE_URL    same for reel.mp4 (default: the GitHub Pages site, which serves
                      MP4 with a video content type; raw.githubusercontent.com is tried next)
    GITHUB_REPOSITORY, GITHUB_SHA  set by GitHub Actions

Writes instagram/posted.json (date -> media id) after a live publish.
Uses only the Python standard library.
"""
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://graph.instagram.com/v23.0"
FB_API = "https://graph.facebook.com/v23.0"
ROOT = pathlib.Path(__file__).resolve().parent.parent
QUEUE = ROOT / "instagram" / "queue"
POSTED = ROOT / "instagram" / "posted.json"
STATUS = ROOT / "instagram" / "status.json"
KST = dt.timezone(dt.timedelta(hours=9))


def status(date, result, detail=""):
    """Record the last attempt so it can be read from the repo (committed by the workflow)."""
    STATUS.write_text(json.dumps({
        "at": dt.datetime.now(KST).isoformat(timespec="seconds"), "date": date,
        "result": result, "detail": detail[:2000],
        "run": os.environ.get("GITHUB_RUN_ID", ""), "event": os.environ.get("GITHUB_EVENT_NAME", ""),
    }, indent=2, ensure_ascii=False) + "\n")


def fail(msg):
    # ::error:: makes the message show up in the run's Annotations box and failure email.
    print("::error title=Instagram post failed::" + msg.replace("\n", " ")[:1500], flush=True)
    try:
        status(os.environ.get("_IG_DATE", ""), "error", msg)
    finally:
        sys.exit(1)


def use_ig_login(token):
    """Instagram-Login tokens start with "IG" and use graph.instagram.com;
    Meta business / Facebook-Login tokens use graph.facebook.com with IG_USER_ID."""
    return token.startswith("IG") or not os.environ.get("IG_USER_ID")


class ApiError(Exception):
    pass


def call(method, path, token, soft=False, **params):
    """soft=True raises ApiError instead of ending the run."""
    params["access_token"] = token
    api = API if use_ig_login(token) else FB_API
    data = urllib.parse.urlencode(params).encode()
    url = path if path.startswith("http") else f"{api}/{path}"
    if method == "GET":
        req = urllib.request.Request(f"{url}?{data.decode()}")
    else:
        req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        msg = f"Instagram API error {e.code} on {path.split('?')[0]}: {body}"
    except urllib.error.URLError as e:
        msg = f"Network error on {path.split('?')[0]}: {e.reason}"
    if soft:
        raise ApiError(msg)
    fail(msg)


def wait_ready(container_id, token):
    for _ in range(30):
        st = call("GET", container_id, token, fields="status_code,status")
        code = st.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            fail(f"Container {container_id} failed: {st}")
        time.sleep(5)
    fail(f"Container {container_id} not ready after 150s")


def reel_container(ig_id, token, urls, caption):
    """Create a Reel container that is ready to publish, or return None if every URL fails."""
    for url in urls:
        try:
            c = call("POST", f"{ig_id}/media", token, soft=True, media_type="REELS", video_url=url,
                     caption=caption, share_to_feed="true", thumb_offset="0")
            for _ in range(60):
                st = call("GET", c["id"], token, soft=True, fields="status_code,status")
                if st.get("status_code") == "FINISHED":
                    print(f"Reel ready from {url}")
                    return c["id"]
                if st.get("status_code") in ("ERROR", "EXPIRED"):
                    raise ApiError(f"Reel container failed: {st}")
                time.sleep(5)
            raise ApiError("Reel container not ready after 300s")
        except ApiError as e:
            print(f"::warning title=Reel not accepted::{url}: {str(e)[:900]}", flush=True)
    return None


MAX_HASHTAGS = 5  # Instagram's limit per post


def limit_hashtags(caption):
    """Drop hashtags after the fifth."""
    seen = 0

    def keep(m):
        nonlocal seen
        seen += 1
        return m.group(0) if seen <= MAX_HASHTAGS else ""
    out = re.sub(r"(?<!\S)#\w+", keep, caption)
    if seen > MAX_HASHTAGS:
        print(f"::warning::{seen} hashtags in the caption, kept the first {MAX_HASHTAGS}")
        out = re.sub(r"[ \t]+(?=\n|$)|(?<=\S)[ \t]{2,}", lambda m: "" if m.end() == len(out) or out[m.end()] == "\n" else " ", out)
    return out.strip()


POST_HOUR_KST = 22  # posts go out from 22:00 KST (morning in New York)


def pick_date(posted):
    """GitHub's scheduled runs can be hours late, so the workflow runs hourly.
    Post yesterday's item if it was missed, else today's once it is 22:00 KST."""
    now = dt.datetime.now(KST)
    today = now.date()
    candidates = [today - dt.timedelta(days=1)]
    if now.hour >= POST_HOUR_KST:
        candidates.append(today)
    for d in candidates:
        d = d.isoformat()
        if (QUEUE / d).is_dir() and d not in posted:
            return d
    return None


def main():
    posted = json.loads(POSTED.read_text()) if POSTED.exists() else {}
    date = os.environ.get("POST_DATE") or pick_date(posted)
    if not date:
        print(f"Nothing due at {dt.datetime.now(KST):%Y-%m-%d %H:%M} KST.")
        return
    folder = QUEUE / date
    if not folder.is_dir():
        print(f"No post queued for {date}. Nothing to do.")
        return
    if date in posted:
        print(f"{date} already posted ({posted[date]}). Skipping.")
        return

    os.environ["_IG_DATE"] = date
    images = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    caption = limit_hashtags((folder / "caption.txt").read_text(encoding="utf-8").strip())
    reel = folder / "reel.mp4"
    if not images:
        fail(f"{folder} has no .jpg images (Instagram accepts JPEG only)")
    if len(images) > 10:
        fail("A carousel takes at most 10 images")
    if len(caption) > 2200:
        fail(f"Caption is {len(caption)} chars; Instagram allows 2200")

    repo = os.environ.get("GITHUB_REPOSITORY", "SETUP-AERO/drone-news-map-Public")
    sha = os.environ.get("GITHUB_SHA", "main")
    base = os.environ.get("IMAGE_BASE_URL") or f"https://raw.githubusercontent.com/{repo}/{sha}/"
    urls = [base + str(p.relative_to(ROOT)).replace(os.sep, "/") for p in images]

    live = os.environ.get("IG_LIVE", "").lower() == "true"
    reel_urls = []
    if reel.exists():
        owner, name = repo.split("/")
        pages = os.environ.get("VIDEO_BASE_URL") or f"https://{owner.lower()}.github.io/{name}/"
        reel_urls = [b + reel.relative_to(ROOT).as_posix() for b in (pages, base)]
    print(f"Post for {date}: {'reel, fallback ' if reel_urls else ''}{len(images)} image(s), {len(caption)} chars, live={live}")
    for u in reel_urls:
        print("  reel:", u)
    for u in urls:
        print("  image:", u)
    print("----- caption -----\n" + caption + "\n-------------------")

    token = os.environ.get("IG_ACCESS_TOKEN", "")
    if not token:
        if live:
            fail("IG_ACCESS_TOKEN secret is missing")
        print("Dry run without token: checked the queue only.")
        return

    ig_id = None if use_ig_login(token) else os.environ.get("IG_USER_ID")
    if ig_id:
        me = call("GET", ig_id, token, fields="username")
    else:
        me = call("GET", "me", token, fields="user_id,username")
        ig_id = me["user_id"]
    print(f"Account: @{me.get('username')} ({ig_id})")

    if not live:
        print("Dry run: token works, nothing published.")
        if reel_urls:  # an unpublished container expires by itself after 24 hours
            ok = reel_container(ig_id, token, reel_urls, caption)
            print("Dry run: Instagram accepted the reel." if ok else "Dry run: Instagram rejected the reel.")
        if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
            status(date, "dry_run", "Scheduled run was not live (IG_LIVE is false)")
        return

    # Guard against double posts (e.g. a run that published but failed to record it).
    # Compare the whole caption: weekly series such as the brief reuse the same first line.
    normalized = " ".join(caption.split())
    recent = call("GET", f"{ig_id}/media", token, fields="caption,permalink", limit="10").get("data", [])
    for m in recent:
        if " ".join((m.get("caption") or "").split()) == normalized:
            print(f"Already on Instagram: {m.get('permalink')}. Recording only.")
            posted[date] = {"id": m["id"], "permalink": m.get("permalink", "")}
            POSTED.write_text(json.dumps(posted, indent=2, ensure_ascii=False) + "\n")
            status(date, "already_posted", m.get("permalink", ""))
            return

    creation_id = reel_container(ig_id, token, reel_urls, caption) if reel_urls else None
    kind = "reel" if creation_id else "image"
    if reel_urls and not creation_id:
        print("::warning title=Reel fallback::Publishing the image card instead of the reel")
    if creation_id:
        pass
    elif len(urls) == 1:
        c = call("POST", f"{ig_id}/media", token, image_url=urls[0], caption=caption)
        creation_id = c["id"]
    else:
        children = []
        for u in urls:
            c = call("POST", f"{ig_id}/media", token, image_url=u, is_carousel_item="true")
            wait_ready(c["id"], token)
            children.append(c["id"])
        c = call("POST", f"{ig_id}/media", token, media_type="CAROUSEL",
                 children=",".join(children), caption=caption)
        creation_id = c["id"]
    wait_ready(creation_id, token)
    pub = call("POST", f"{ig_id}/media_publish", token, creation_id=creation_id)
    media_id = pub["id"]
    link = call("GET", media_id, token, fields="permalink").get("permalink", "")
    print(f"Published: {media_id} {link}")

    posted[date] = {"id": media_id, "permalink": link}
    status(date, "published", f"{link} ({kind}{', reel was rejected' if reel_urls and kind == 'image' else ''})")
    POSTED.write_text(json.dumps(posted, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # report unexpected crashes as annotations too
        import traceback
        traceback.print_exc()
        fail(f"Unexpected {type(e).__name__}: {e}")
