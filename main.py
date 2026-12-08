"""HTTP API and dashboard."""
import hashlib
import logging
import os
import re
import secrets
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field


def _load_env():
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


_load_env()
from . import agent, chat, connectors, db, worker  # noqa: E402  (env must load first)

STATIC = Path(__file__).parent / "static"
MEDIA_EXT = {".mp4", ".mov", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD = 500 * 1024 * 1024
SESSION_SECONDS = 12 * 3600
_failures: dict[str, list[float]] = {}
_oauth_states: dict[str, tuple[int, float]] = {}


@asynccontextmanager
async def lifespan(app):
    logging.basicConfig(level=logging.INFO)
    db.init()
    if db.ensure_owner():
        print(f"\n  Your owner access code is saved in: {db.data_dir() / 'OWNER-CODE.txt'}\n")
    if os.environ.get("SM_WORKER", "1") == "1":
        worker.start()
    yield


app = FastAPI(title="AI Automation Agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def guard(request: Request, call_next):
    # CSRF defence: browsers cannot add this header cross-site without CORS, which is not enabled.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-sm") != "1":
        return JSONResponse({"detail": "Missing request header."}, status_code=403)
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user(request: Request) -> dict:
    token = request.cookies.get("sm_session", "")
    row = db.one("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
                 _hash(token), time.time())
    if not row:
        raise HTTPException(401, "Please sign in.")
    return row


def admin(u: dict = Depends(user)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Only the owner can do this.")
    return u


def brand_for(u: dict, brand_id: int) -> dict:
    brand = db.one("SELECT * FROM brands WHERE id=?", brand_id)
    if not brand or (u["role"] != "admin" and u["brand_id"] != brand_id):
        raise HTTPException(404, "Brand not found.")
    return brand


def owned(u: dict, table: str, row_id: int) -> tuple[dict, dict]:
    assert table in ("posts", "inbox")
    row = db.one(f"SELECT * FROM {table} WHERE id=?", row_id)
    if not row:
        raise HTTPException(404, "Not found.")
    return row, brand_for(u, row["brand_id"])


class Login(BaseModel):
    code: str = Field(min_length=8, max_length=60)


def _start_session(request: Request, response: Response, user_id: int):
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM sessions WHERE expires<?", time.time())
    db.run("INSERT INTO sessions VALUES(?,?,?)", _hash(token), user_id, time.time() + SESSION_SECONDS)
    https = os.environ.get("SM_HTTPS") == "1" or request.headers.get("x-forwarded-proto") == "https"
    # Lax so the session survives the redirect back from Google sign-in.
    response.set_cookie("sm_session", token, httponly=True, samesite="lax", max_age=SESSION_SECONDS, secure=https)


@app.get("/api/state")
def state(request: Request):
    try:
        u = user(request)
    except HTTPException:
        return {"user": None}
    return {"user": {"name": u["name"], "role": u["role"], "brand_id": u["brand_id"]}}


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    # Behind a Cloudflare tunnel every connection is local, so prefer the visitor address it reports.
    who = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
    recent = [t for t in _failures.get(who, []) if t > time.time() - 900]
    if len(recent) >= 5:
        raise HTTPException(429, "Too many attempts. Please wait 15 minutes.")
    u = db.one("SELECT * FROM users WHERE code_hash=?", db.hash_code(body.code))
    if not u:
        _failures[who] = recent + [time.time()]
        raise HTTPException(401, "That access code is not valid.")
    _failures.pop(who, None)
    _start_session(request, response, u["id"])
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    db.run("DELETE FROM sessions WHERE token_hash=?", _hash(request.cookies.get("sm_session", "")))
    response.delete_cookie("sm_session")
    return {"ok": True}


# ---------- Brands (clients) ----------

class Brand(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    voice: str = Field("", max_length=1000)
    audience: str = Field("", max_length=1000)
    hashtags: str = Field("", max_length=500)
    banned_words: str = Field("", max_length=1000)
    timezone: str = "Asia/Karachi"
    region: str = Field("PK", pattern=r"^[A-Z]{2}$")
    ai_provider: str = Field("template", pattern=r"^(template|ollama|gemini)$")


def _check_tz(name: str):
    try:
        ZoneInfo(name)
    except Exception:
        raise HTTPException(422, "Unknown timezone. Use a name such as Asia/Karachi.") from None


@app.get("/api/brands")
def brands(u: dict = Depends(user)):
    if u["role"] == "admin":
        return db.query("SELECT * FROM brands ORDER BY name")
    return db.query("SELECT * FROM brands WHERE id=?", u["brand_id"])


@app.post("/api/brands")
def create_brand(body: Brand, u: dict = Depends(admin)):
    _check_tz(body.timezone)
    data = body.model_dump()
    bid = db.run(f"INSERT INTO brands({','.join(data)}) VALUES({','.join('?' * len(data))})", *data.values())[0]
    db.audit(bid, u["name"], "created brand")
    return {"id": bid}


@app.put("/api/brands/{bid}")
def update_brand(bid: int, body: Brand, u: dict = Depends(user)):
    brand_for(u, bid)
    _check_tz(body.timezone)
    data = body.model_dump()
    db.run(f"UPDATE brands SET {','.join(k + '=?' for k in data)} WHERE id=?", *data.values(), bid)
    db.audit(bid, u["name"], "updated brand settings")
    return {"ok": True}


@app.delete("/api/brands/{bid}")
def delete_brand(bid: int, u: dict = Depends(admin)):
    brand_for(u, bid)
    db.run("DELETE FROM brands WHERE id=?", bid)  # cascades to all of the client's records
    db.run("DELETE FROM audit WHERE brand_id=?", bid)
    shutil.rmtree(db.data_dir() / "media" / str(bid), ignore_errors=True)
    return {"ok": True}


class Member(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    brand_id: int


@app.get("/api/users")
def list_users(u: dict = Depends(admin)):
    return db.query("SELECT u.id, u.name, b.name AS brand FROM users u JOIN brands b ON b.id=u.brand_id "
                    "WHERE u.role='client' ORDER BY u.id")


@app.post("/api/users")
def create_user(body: Member, u: dict = Depends(admin)):
    brand_for(u, body.brand_id)
    code = db.new_code()
    db.run("INSERT INTO users(name,code_hash,role,brand_id) VALUES(?,?,'client',?)",
           body.name, db.hash_code(code), body.brand_id)
    db.audit(body.brand_id, u["name"], f"created an access code for {body.name}")
    return {"code": code}  # shown once; only its hash is stored


@app.delete("/api/users/{uid}")
def revoke_user(uid: int, u: dict = Depends(admin)):
    if not db.run("DELETE FROM users WHERE id=? AND role='client'", uid)[1]:
        raise HTTPException(404, "Not found.")
    return {"ok": True}


# ---------- Accounts ----------

class Account(BaseModel):
    platform: str = Field(pattern=r"^(facebook|instagram)$")
    account_id: str = Field(pattern=r"^\d{3,30}$")
    access_token: str = Field(min_length=20, max_length=1000)


def _save_account(bid: int, platform: str, creds: dict):
    db.run("INSERT INTO accounts(brand_id,platform,secret) VALUES(?,?,?) ON CONFLICT(brand_id,platform) "
           "DO UPDATE SET secret=excluded.secret", bid, platform, db.seal(creds))


@app.get("/api/brands/{bid}/accounts")
def accounts(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    return [r["platform"] for r in db.query("SELECT platform FROM accounts WHERE brand_id=?", bid)]


@app.post("/api/brands/{bid}/accounts")
def add_account(bid: int, body: Account, u: dict = Depends(admin)):
    brand_for(u, bid)
    key = "page_id" if body.platform == "facebook" else "ig_user_id"
    _save_account(bid, body.platform, {key: body.account_id, "access_token": body.access_token.strip()})
    db.audit(bid, u["name"], f"connected {body.platform}")
    return {"ok": True}


@app.delete("/api/brands/{bid}/accounts/{platform}")
def remove_account(bid: int, platform: str, u: dict = Depends(admin)):
    brand_for(u, bid)
    db.run("DELETE FROM accounts WHERE brand_id=? AND platform=?", bid, platform)
    db.audit(bid, u["name"], f"disconnected {platform}")
    return {"ok": True}


def _redirect_uri() -> str:
    return os.environ.get("SM_BASE_URL", "http://127.0.0.1:8000") + "/oauth/youtube/callback"


@app.get("/oauth/youtube/start")
def youtube_start(brand_id: int, u: dict = Depends(admin)):
    brand_for(u, brand_id)
    if not os.environ.get("GOOGLE_CLIENT_ID"):
        raise HTTPException(400, "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env first.")
    st = secrets.token_urlsafe(24)
    _oauth_states[st] = (brand_id, time.time() + 600)
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "redirect_uri": _redirect_uri(), "response_type": "code",
        "scope": connectors.YT_SCOPES, "access_type": "offline", "prompt": "consent", "state": st}))


@app.get("/oauth/youtube/callback")
def youtube_callback(state: str = "", code: str = "", u: dict = Depends(admin)):
    bid, expires = _oauth_states.pop(state, (0, 0))
    if expires < time.time() or not code:
        raise HTTPException(400, "Sign-in expired or was cancelled. Start again from the dashboard.")
    with connectors.client() as c:
        r = c.post(connectors.GOOGLE_TOKEN, data={
            "code": code, "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
            "redirect_uri": _redirect_uri(), "grant_type": "authorization_code"})
    if r.status_code >= 400 or "refresh_token" not in r.json():
        raise HTTPException(400, "Google did not return a refresh token. Check your OAuth settings.")
    _save_account(bid, "youtube", {"refresh_token": r.json()["refresh_token"]})
    db.audit(bid, u["name"], "connected youtube")
    return RedirectResponse("/")


# ---------- Posts and approval ----------

class Generate(BaseModel):
    topic: str = Field(min_length=3, max_length=1500)
    platforms: list[str] = Field(min_length=1, max_length=4)


class PostEdit(BaseModel):
    title: str = Field("", max_length=200)
    body: str = Field("", max_length=63206)
    media_url: str = Field("", max_length=2000, pattern=r"^(|https://\S+)$")
    scheduled_local: str = ""  # YYYY-MM-DDTHH:MM in the brand's timezone; empty means no time


def _to_utc(local: str, tz: str) -> str | None:
    if not local:
        return None
    try:
        dt = datetime.strptime(local, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo(tz))
    except ValueError:
        raise HTTPException(422, "Invalid date or time.") from None
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _view(post: dict, brand: dict) -> dict:
    when = post["scheduled_at"]
    post["scheduled_local"] = (datetime.fromisoformat(when).astimezone(ZoneInfo(brand["timezone"]))
                               .strftime("%Y-%m-%dT%H:%M")) if when else ""
    post["us_time"] = (datetime.fromisoformat(when).astimezone(ZoneInfo("America/New_York"))
                       .strftime("%a %d %b, %I:%M %p")) if when else ""
    post["check"] = agent.policy_check(post["platform"], post["title"], post["body"], post["media"],
                                       post["media_url"], brand["banned_words"])
    return post


@app.get("/api/brands/{bid}/posts")
def posts(bid: int, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    return [_view(p, brand) for p in db.query("SELECT * FROM posts WHERE brand_id=? ORDER BY id DESC LIMIT 200", bid)]


@app.post("/api/brands/{bid}/generate")
def generate(bid: int, body: Generate, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    if any(p not in agent.PLATFORMS for p in body.platforms):
        raise HTTPException(422, "Unknown platform.")
    try:
        drafts = [(p, agent.draft_post(brand, p, body.topic)) for p in dict.fromkeys(body.platforms)]
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    for p, d in drafts:
        slot = agent.best_times(brand, p)["slots"][0]
        db.run("INSERT INTO posts(brand_id,platform,title,body,scheduled_at,created_at) VALUES(?,?,?,?,?,?)",
               bid, p, d["title"], d["body"], _to_utc(slot, brand["timezone"]), db.now())
    db.audit(bid, u["name"], f"generated {len(drafts)} drafts")
    return {"created": len(drafts)}


@app.put("/api/posts/{pid}")
def edit_post(pid: int, body: PostEdit, u: dict = Depends(user)):
    post, brand = owned(u, "posts", pid)
    when = _to_utc(body.scheduled_local, brand["timezone"])
    # Any edit sends the post back to draft, so approval always matches what goes out.
    n = db.run("UPDATE posts SET title=?, body=?, media_url=?, scheduled_at=?, status='draft', error='' "
               "WHERE id=? AND status IN ('draft','approved','failed','ready_manual')",
               body.title, body.body, body.media_url, when, post["id"])[1]
    if not n:
        raise HTTPException(409, "This post can no longer be edited.")
    return {"ok": True}


@app.post("/api/posts/{pid}/media")
def upload(pid: int, file: UploadFile, u: dict = Depends(user)):
    post, _ = owned(u, "posts", pid)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in MEDIA_EXT:
        raise HTTPException(422, "Allowed files: mp4, mov, jpg, png.")
    if post["status"] in ("publishing", "published"):
        raise HTTPException(409, "This post can no longer be edited.")
    if file.size and file.size > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 500 MB.")
    folder = db.data_dir() / "media" / str(post["brand_id"])
    folder.mkdir(parents=True, exist_ok=True)
    name = uuid.uuid4().hex + ext
    with (folder / name).open("wb") as out:
        shutil.copyfileobj(file.file, out)
    if not db.run("UPDATE posts SET media=?, status='draft', error='' WHERE id=? "
                  "AND status NOT IN ('publishing','published')", name, pid)[1]:
        (folder / name).unlink(missing_ok=True)
        raise HTTPException(409, "This post can no longer be edited.")
    if post["media"]:
        (folder / post["media"]).unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/posts/{pid}/media")
def download(pid: int, u: dict = Depends(user)):
    post, _ = owned(u, "posts", pid)
    path = worker.media_path(post)
    if not path or not path.exists():
        raise HTTPException(404, "No media.")
    return FileResponse(path, filename=f"post-{pid}{path.suffix}")


@app.post("/api/posts/{pid}/approve")
def approve(pid: int, u: dict = Depends(user)):
    post, brand = owned(u, "posts", pid)
    check = _view(post, brand)["check"]
    if check["errors"]:
        raise HTTPException(422, " ".join(check["errors"]))
    if not db.run("UPDATE posts SET status='approved', error='' WHERE id=? AND status IN ('draft','failed')", pid)[1]:
        raise HTTPException(409, "Only drafts or failed posts can be approved.")
    db.audit(brand["id"], u["name"], f"approved post {pid}")
    return {"ok": True}


@app.post("/api/posts/{pid}/posted")
def mark_posted(pid: int, u: dict = Depends(user)):
    post, brand = owned(u, "posts", pid)
    if not db.run("UPDATE posts SET status='published', published_at=? WHERE id=? AND status='ready_manual'",
                  db.now(), pid)[1]:
        raise HTTPException(409, "Only posts waiting for manual publishing can be marked.")
    db.audit(brand["id"], u["name"], f"marked post {pid} as posted")
    return {"ok": True}


@app.delete("/api/posts/{pid}")
def delete_post(pid: int, u: dict = Depends(user)):
    post, _ = owned(u, "posts", pid)
    if not db.run("DELETE FROM posts WHERE id=? AND status!='publishing'", pid)[1]:
        raise HTTPException(409, "Wait until publishing finishes.")
    path = worker.media_path(post)
    if path:
        path.unlink(missing_ok=True)
    return {"ok": True}


class Metrics(BaseModel):
    views: int = Field(ge=0)
    likes: int = Field(ge=0)
    comments: int = Field(ge=0)
    shares: int = Field(ge=0)


@app.put("/api/posts/{pid}/metrics")
def set_metrics(pid: int, body: Metrics, u: dict = Depends(user)):
    post, _ = owned(u, "posts", pid)
    if post["status"] != "published":
        raise HTTPException(409, "Metrics can be added to published posts only.")
    worker.save_metrics(pid, body.model_dump())
    return {"ok": True}


@app.get("/api/brands/{bid}/times/{platform}")
def times(bid: int, platform: str, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    if platform not in agent.PLATFORMS:
        raise HTTPException(404, "Unknown platform.")
    return agent.best_times(brand, platform)


# ---------- Inbox ----------

class Inbound(BaseModel):
    platform: str = Field(pattern=r"^(youtube|tiktok|instagram|facebook)$")
    author: str = Field("", max_length=100)
    text: str = Field(min_length=1, max_length=4000)


class Reply(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.get("/api/brands/{bid}/inbox")
def inbox(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    return db.query("SELECT * FROM inbox WHERE brand_id=? AND status!='dismissed' "
                    "ORDER BY status='sent', flag='' , id DESC LIMIT 200", bid)


@app.post("/api/brands/{bid}/inbox")
def add_inbound(bid: int, body: Inbound, u: dict = Depends(user)):
    brand_for(u, bid)
    db.run("INSERT INTO inbox(brand_id,platform,author,text,flag,created_at) VALUES(?,?,?,?,?,?)",
           bid, body.platform, body.author, body.text, agent.flag_inbound(body.text), db.now())
    return {"ok": True}


@app.post("/api/brands/{bid}/sync")
def sync(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    comments, e1 = worker.sync_comments(bid)
    metrics, e2 = worker.sync_metrics(bid)
    return {"new_comments": comments, "metrics_updated": metrics, "errors": e1 + e2}


@app.post("/api/inbox/{iid}/draft")
def reply_draft(iid: int, u: dict = Depends(user)):
    item, brand = owned(u, "inbox", iid)
    if item["flag"]:
        raise HTTPException(422, "Sensitive message: please write this reply yourself.")
    try:
        text = agent.draft_reply(brand, item["platform"], item["text"])
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    db.run("UPDATE inbox SET draft=? WHERE id=?", text, iid)
    return {"draft": text}


@app.post("/api/inbox/{iid}/send")
def reply_send(iid: int, body: Reply, u: dict = Depends(user)):
    item, brand = owned(u, "inbox", iid)
    if not db.run("UPDATE inbox SET status='sending', draft=? WHERE id=? AND status='new'", body.text, iid)[1]:
        raise HTTPException(409, "This message was already handled.")
    manual = item["platform"] == "tiktok" or not item["remote_id"]
    if not manual:
        try:
            acc = db.one("SELECT secret FROM accounts WHERE brand_id=? AND platform=?", brand["id"], item["platform"])
            if not acc:
                raise connectors.PlatformError("Account is not connected.")
            connectors.send_reply(item["platform"], db.unseal(acc["secret"]), item["remote_id"], body.text)
        except Exception as e:
            db.run("UPDATE inbox SET status='new' WHERE id=?", iid)
            msg = str(e) if isinstance(e, connectors.PlatformError) else "Could not reach the platform."
            raise HTTPException(502, msg + " Check the platform before sending again.") from None
    db.run("UPDATE inbox SET status='sent' WHERE id=?", iid)
    db.audit(brand["id"], u["name"], f"replied to message {iid}")
    return {"manual": manual}


@app.post("/api/inbox/{iid}/dismiss")
def dismiss(iid: int, u: dict = Depends(user)):
    owned(u, "inbox", iid)
    db.run("UPDATE inbox SET status='dismissed' WHERE id=?", iid)
    return {"ok": True}


# ---------- Chat, notifications, bulk replies ----------

@app.get("/api/brands/{bid}/chat")
def chat_history(bid: int, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    rows = db.query("SELECT * FROM (SELECT * FROM chat WHERE brand_id=? ORDER BY id DESC LIMIT 60) ORDER BY id", bid)
    for r in rows:
        ids = [int(i) for i in r["posts"].split(",") if i]
        found = [db.one("SELECT * FROM posts WHERE id=? AND brand_id=?", i, bid) for i in ids]
        r["cards"] = [_view(p, brand) for p in found if p]
    return rows


@app.post("/api/brands/{bid}/chat")
def chat_send(bid: int, text: str = Form(min_length=1, max_length=2000), file: UploadFile | None = None,
              lang: str = Form("en", pattern=r"^(en|roman|ur)$"), u: dict = Depends(user)):
    brand = brand_for(u, bid)
    ext = Path(file.filename or "").suffix.lower() if file else ""
    if file and ext not in MEDIA_EXT:
        raise HTTPException(422, "Allowed files: mp4, mov, jpg, png.")
    if file and file.size and file.size > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 500 MB.")
    shown = text + (f"  [file: {Path(file.filename).name}]" if file else "")
    db.run("INSERT INTO chat(brand_id,who,text,at) VALUES(?,?,?,?)", bid, "you", shown, db.now())

    def attach(post_id: int, item: dict | None):
        folder = db.data_dir() / "media" / str(bid)
        folder.mkdir(parents=True, exist_ok=True)
        # One copy per post, so deleting a post or a gallery file never breaks another.
        if item:
            name = uuid.uuid4().hex + Path(item["file"]).suffix
            shutil.copyfile(folder / item["file"], folder / name)
        else:
            name = uuid.uuid4().hex + ext
            file.file.seek(0)
            with (folder / name).open("wb") as out:
                shutil.copyfileobj(file.file, out)
        db.run("UPDATE posts SET media=? WHERE id=?", name, post_id)

    attach.has_upload = bool(file)
    reply, ids = chat.handle(brand, text, attach, lang)
    db.run("INSERT INTO chat(brand_id,who,text,posts,at) VALUES(?,?,?,?,?)",
           bid, "agent", reply, ",".join(map(str, ids)), db.now())
    db.audit(bid, u["name"], "sent a chat instruction")
    return {"ok": True}


@app.get("/api/brands/{bid}/notifications")
def notifications(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    return chat.notifications(bid)


@app.post("/api/brands/{bid}/inbox/draft-all")
def draft_all(bid: int, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    try:
        return {"drafted": chat.draft_safe_replies(brand)}
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None


# ---------- Gallery ----------

@app.get("/api/brands/{bid}/gallery")
def gallery(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    return db.query("SELECT id, name, file, at FROM gallery WHERE brand_id=? ORDER BY id DESC", bid)


@app.post("/api/brands/{bid}/gallery")
def gallery_add(bid: int, file: UploadFile, u: dict = Depends(user)):
    brand_for(u, bid)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in MEDIA_EXT:
        raise HTTPException(422, "Allowed files: mp4, mov, jpg, png.")
    if file.size and file.size > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 500 MB.")
    folder = db.data_dir() / "media" / str(bid)
    folder.mkdir(parents=True, exist_ok=True)
    stored = uuid.uuid4().hex + ext
    with (folder / stored).open("wb") as out:
        shutil.copyfileobj(file.file, out)
    name = Path(file.filename).stem.strip()[:80] or "file"
    db.run("INSERT INTO gallery(brand_id,name,file,at) VALUES(?,?,?,?)", bid, name, stored, db.now())
    return {"name": name}


def _gallery_item(u: dict, gid: int) -> tuple[dict, Path]:
    item = db.one("SELECT * FROM gallery WHERE id=?", gid)
    if not item:
        raise HTTPException(404, "Not found.")
    brand_for(u, item["brand_id"])
    return item, db.data_dir() / "media" / str(item["brand_id"]) / item["file"]


@app.get("/api/gallery/{gid}")
def gallery_file(gid: int, u: dict = Depends(user)):
    item, path = _gallery_item(u, gid)
    return FileResponse(path, filename=item["name"] + path.suffix, content_disposition_type="inline")


@app.delete("/api/gallery/{gid}")
def gallery_delete(gid: int, u: dict = Depends(user)):
    _, path = _gallery_item(u, gid)
    db.run("DELETE FROM gallery WHERE id=?", gid)
    path.unlink(missing_ok=True)
    return {"ok": True}


# ---------- AI studio (prompts) ----------

class Studio(BaseModel):
    kind: str = Field(pattern=r"^(image|video)$")
    idea: str = Field(min_length=3, max_length=1000)
    count: int = Field(ge=1, le=6)


@app.post("/api/brands/{bid}/studio")
def studio(bid: int, body: Studio, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    try:
        return {"prompts": agent.media_prompts(brand, body.kind, body.idea, body.count)}
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None


# ---------- Official logos, added by the owner ----------

SERVICES = ("youtube", "tiktok", "instagram", "facebook", "gmail", "whatsapp", "sheets", "gemini", "telegram",
            "x", "linkedin", "claude", "chatgpt", "drive", "github", "manus")


def _logo_files() -> dict[str, Path]:
    found = {}
    for folder in (STATIC / "logos", db.data_dir() / "logos"):
        for p in folder.glob("*"):
            if p.stem.lower() in SERVICES and p.suffix.lower() in (".svg", ".png"):
                found[p.stem.lower()] = p
    return found


@app.get("/api/logos")
def logos():
    return {key: f"/api/logos/{key}?v={int(p.stat().st_mtime)}" for key, p in _logo_files().items()}


@app.get("/api/logos/{key}")
def logo_file(key: str):
    path = _logo_files().get(key)
    if not path:
        raise HTTPException(404, "No logo.")
    return FileResponse(path)


@app.post("/api/logos/{key}")
def logo_upload(key: str, file: UploadFile, u: dict = Depends(admin)):
    data = file.file.read(1_000_001)
    # PNG only: an uploaded SVG could carry script.
    if key not in SERVICES or len(data) > 1_000_000 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(422, "Choose a PNG logo file under 1 MB.")
    folder = db.data_dir() / "logos"
    folder.mkdir(exist_ok=True)
    (folder / f"{key}.png").write_bytes(data)
    return {"ok": True}


# ---------- Reports, trends, feedback ----------

@app.get("/api/brands/{bid}/report")
def report(bid: int, u: dict = Depends(user)):
    return agent.report(brand_for(u, bid))


@app.get("/api/brands/{bid}/report.csv")
def report_csv(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    rows = db.query("SELECT p.platform, p.published_at, p.title, p.body, m.views, m.likes, m.comments, m.shares "
                    "FROM posts p LEFT JOIN metrics m ON m.post_id=p.id WHERE p.brand_id=? AND p.status='published'", bid)

    def cell(v):
        s = "" if v is None else str(v).replace("\n", " ")
        if re.match(r"^[=+\-@\t\r]", s):  # stop spreadsheet formula injection
            s = "'" + s
        return '"' + s.replace('"', '""') + '"'

    cols = ["platform", "published_at", "title", "body", "views", "likes", "comments", "shares"]
    text = "\n".join([",".join(cols)] + [",".join(cell(r[c]) for c in cols) for r in rows])
    return Response(text, media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=report-{bid}.csv"})


@app.get("/api/brands/{bid}/trends")
def trends(bid: int, u: dict = Depends(user)):
    brand = brand_for(u, bid)
    acc = db.one("SELECT secret FROM accounts WHERE brand_id=? AND platform='youtube'", bid)
    if not acc:
        raise HTTPException(400, "Connect YouTube to see what is trending in your region.")
    try:
        return connectors.youtube_trends(db.unseal(acc["secret"]), brand["region"])
    except connectors.PlatformError as e:
        raise HTTPException(502, str(e)) from None


class Feedback(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@app.post("/api/brands/{bid}/feedback")
def add_feedback(bid: int, body: Feedback, u: dict = Depends(user)):
    brand_for(u, bid)
    db.run("INSERT INTO feedback(brand_id,actor,text,at) VALUES(?,?,?,?)", bid, u["name"], body.text, db.now())
    return {"ok": True}


@app.get("/api/brands/{bid}/activity")
def activity(bid: int, u: dict = Depends(user)):
    brand_for(u, bid)
    return {"audit": db.query("SELECT actor,action,at FROM audit WHERE brand_id=? ORDER BY id DESC LIMIT 50", bid),
            "feedback": db.query("SELECT actor,text,at FROM feedback WHERE brand_id=? ORDER BY id DESC LIMIT 50", bid)}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
