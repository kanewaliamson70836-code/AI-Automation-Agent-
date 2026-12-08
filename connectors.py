"""Official platform APIs only. No scraping, no browser bots.

TikTok is deliberately manual: unaudited API clients can only post privately.
"""
import mimetypes
import os
from datetime import datetime
from pathlib import Path

import httpx

GRAPH = "https://graph.facebook.com/" + os.environ.get("META_API_VERSION", "v26.0")
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/" + os.environ.get("META_API_VERSION", "v26.0")
YT = "https://www.googleapis.com/youtube/v3"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
YT_SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl"


class PlatformError(RuntimeError):
    pass


def client() -> httpx.Client:
    return httpx.Client(timeout=300)


def _check(r: httpx.Response) -> dict:
    if r.status_code >= 400:
        try:
            msg = r.json()["error"]
            msg = msg.get("message", str(msg)) if isinstance(msg, dict) else str(msg)
        except (ValueError, KeyError, TypeError):
            msg = r.text
        # Only the platform's message is surfaced; request URLs and tokens are not.
        raise PlatformError(f"HTTP {r.status_code}: {msg[:300]}")
    return r.json() if r.content else {}


def _graph(c, method: str, path: str, token: str, **kw) -> dict:
    return _check(c.request(method, f"{GRAPH}/{path}", headers={"Authorization": f"Bearer {token}"}, **kw))


def _yt_headers(c, creds: dict) -> dict:
    tok = _check(c.post(GOOGLE_TOKEN, data={
        "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
        "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        "refresh_token": creds["refresh_token"], "grant_type": "refresh_token"}))
    return {"Authorization": f"Bearer {tok['access_token']}"}


# ---------- Publishing ----------

def publish(platform: str, creds: dict, post: dict, media_path: Path | None) -> str:
    with client() as c:
        if platform == "youtube":
            return _publish_youtube(c, creds, post, media_path)
        if platform == "facebook":
            return _publish_facebook(c, creds, post, media_path)
        if platform == "instagram":
            return _publish_instagram(c, creds, post, media_path)
    raise PlatformError(f"{platform} does not support automatic publishing.")


def _publish_youtube(c, creds, post, media_path):
    headers = _yt_headers(c, creds)
    mime = mimetypes.guess_type(media_path.name)[0] or "video/mp4"
    start = c.post("https://www.googleapis.com/upload/youtube/v3/videos",
                   params={"uploadType": "resumable", "part": "snippet,status"},
                   headers={**headers, "X-Upload-Content-Type": mime,
                            "X-Upload-Content-Length": str(media_path.stat().st_size)},
                   json={"snippet": {"title": post["title"], "description": post["body"]},
                         "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}})
    if start.status_code >= 400:
        _check(start)
    with media_path.open("rb") as f:
        done = _check(c.put(start.headers["Location"], content=iter(lambda: f.read(1 << 20), b""),
                            headers={**headers, "Content-Type": mime,
                                     "Content-Length": str(media_path.stat().st_size)}))
    return done["id"]


def _publish_facebook(c, creds, post, media_path):
    page, token = creds["page_id"], creds["access_token"]
    if media_path:
        video = media_path.suffix.lower() in (".mp4", ".mov")
        with media_path.open("rb") as f:
            out = _graph(c, "POST", f"{page}/{'videos' if video else 'photos'}", token,
                         data={"description" if video else "caption": post["body"]},
                         files={"source": (media_path.name, f)})
    elif post["media_url"]:
        out = _graph(c, "POST", f"{page}/feed", token, data={"message": post["body"], "link": post["media_url"]})
    else:
        out = _graph(c, "POST", f"{page}/feed", token, data={"message": post["body"]})
    return out.get("post_id") or out["id"]


def _publish_instagram(c, creds, post, media_path, wait=5.0, tries=60):
    import time
    ig, token = creds["ig_user_id"], creds["access_token"]
    video = bool(media_path) and media_path.suffix.lower() in (".mp4", ".mov")
    if video:
        box = _graph(c, "POST", f"{ig}/media", token,
                     data={"media_type": "REELS", "upload_type": "resumable", "caption": post["body"]})
        data = media_path.read_bytes()
        _check(c.post(f"{RUPLOAD}/{box['id']}", content=data, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))}))
    else:
        box = _graph(c, "POST", f"{ig}/media", token, data={"image_url": post["media_url"], "caption": post["body"]})
    for _ in range(tries):
        state = _graph(c, "GET", box["id"], token, params={"fields": "status_code"}).get("status_code")
        if state == "FINISHED":
            return _graph(c, "POST", f"{ig}/media_publish", token, data={"creation_id": box["id"]})["id"]
        if state in ("ERROR", "EXPIRED"):
            raise PlatformError(f"Instagram could not process the media ({state}).")
        time.sleep(wait)
    raise PlatformError("Instagram was still processing the media after waiting. Check before retrying.")


# ---------- Comments ----------

def fetch_comments(platform: str, creds: dict) -> list[dict]:
    out = []
    with client() as c:
        if platform == "youtube":
            headers = _yt_headers(c, creds)
            mine = _check(c.get(f"{YT}/channels", params={"part": "id", "mine": "true"}, headers=headers))
            channel = mine["items"][0]["id"]
            data = _check(c.get(f"{YT}/commentThreads", headers=headers, params={
                "part": "snippet", "allThreadsRelatedToChannelId": channel, "maxResults": 50,
                "textFormat": "plainText"}))
            for t in data.get("items", []):
                s = t["snippet"]["topLevelComment"]["snippet"]
                if s.get("authorChannelId", {}).get("value") != channel and not t["snippet"].get("totalReplyCount"):
                    out.append({"remote_id": t["snippet"]["topLevelComment"]["id"],
                                "author": s.get("authorDisplayName", ""), "text": s.get("textDisplay", "")})
        elif platform in ("facebook", "instagram"):
            token = creds["access_token"]
            if platform == "facebook":
                data = _graph(c, "GET", f"{creds['page_id']}/feed", token,
                              params={"fields": "comments.limit(50){id,from,message}", "limit": 25})
            else:
                data = _graph(c, "GET", f"{creds['ig_user_id']}/media", token,
                              params={"fields": "comments.limit(50){id,username,text}", "limit": 25})
            for item in data.get("data", []):
                for m in item.get("comments", {}).get("data", []):
                    author = m.get("username") or m.get("from", {}).get("name", "")
                    if m.get("from", {}).get("id") == creds.get("page_id") and platform == "facebook":
                        continue
                    out.append({"remote_id": m["id"], "author": author,
                                "text": m.get("text") or m.get("message", "")})
    return [o for o in out if o["text"]]


def send_reply(platform: str, creds: dict, remote_id: str, text: str):
    with client() as c:
        if platform == "youtube":
            _check(c.post(f"{YT}/comments", params={"part": "snippet"}, headers=_yt_headers(c, creds),
                          json={"snippet": {"parentId": remote_id, "textOriginal": text}}))
        elif platform == "facebook":
            _graph(c, "POST", f"{remote_id}/comments", creds["access_token"], data={"message": text})
        elif platform == "instagram":
            _graph(c, "POST", f"{remote_id}/replies", creds["access_token"], data={"message": text})
        else:
            raise PlatformError(f"Reply to {platform} in its own app.")


# ---------- Metrics and trends ----------

def fetch_metrics(platform: str, creds: dict, remote_id: str) -> dict:
    with client() as c:
        if platform == "youtube":
            data = _check(c.get(f"{YT}/videos", params={"part": "statistics", "id": remote_id},
                                headers=_yt_headers(c, creds)))
            if not data.get("items"):
                raise PlatformError("Video not found.")
            s = data["items"][0]["statistics"]
            return {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                    "comments": int(s.get("commentCount", 0)), "shares": 0}
        if platform == "instagram":
            m = _graph(c, "GET", remote_id, creds["access_token"], params={"fields": "like_count,comments_count"})
            return {"views": 0, "likes": m.get("like_count", 0), "comments": m.get("comments_count", 0), "shares": 0}
        if platform == "facebook":
            fields = "likes.summary(true).limit(0),comments.summary(true).limit(0)"
            if "_" in remote_id:  # feed posts have shares; video and photo objects do not
                fields += ",shares"
            m = _graph(c, "GET", remote_id, creds["access_token"], params={"fields": fields})
            return {"views": 0, "likes": m.get("likes", {}).get("summary", {}).get("total_count", 0),
                    "comments": m.get("comments", {}).get("summary", {}).get("total_count", 0),
                    "shares": m.get("shares", {}).get("count", 0)}
    raise PlatformError("No automatic metrics for this platform.")


def youtube_trends(creds: dict, region: str) -> list[dict]:
    with client() as c:
        data = _check(c.get(f"{YT}/videos", headers=_yt_headers(c, creds), params={
            "part": "snippet", "chart": "mostPopular", "regionCode": region, "maxResults": 10}))
    return [{"title": i["snippet"]["title"], "tags": i["snippet"].get("tags", [])[:5],
             "at": datetime.now().isoformat(timespec="minutes")} for i in data.get("items", [])]
