import os
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["SM_WORKER"] = "0"
from app import agent, connectors, db, worker  # noqa: E402
from app import chat  # noqa: E402
from app.main import _failures, app  # noqa: E402

H = {"X-SM": "1"}


def sign_in(code):
    c = TestClient(app, headers=H)
    assert c.post("/api/login", json={"code": code}).status_code == 200
    return c


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv("SM_DATA", str(tmp_path))
    _failures.clear()
    with TestClient(app, headers=H) as c:
        code = (tmp_path / "OWNER-CODE.txt").read_text().strip()
        assert c.post("/api/login", json={"code": code}).status_code == 200
        yield c


def make_brand(c, name="Acme", **extra):
    return c.post("/api/brands", json={"name": name, **extra}).json()["id"]


def draft(c, bid, platform):
    c.post(f"/api/brands/{bid}/generate", json={"topic": "New opening hours", "platforms": [platform]})
    return c.get(f"/api/brands/{bid}/posts").json()[0]


def publish_now(c, post):
    c.put(f"/api/posts/{post['id']}", json={"title": post["title"], "body": post["body"]})
    return c.post(f"/api/posts/{post['id']}/approve")


def test_nothing_opens_without_a_code(owner):
    bid = make_brand(owner)
    stranger = TestClient(app, headers=H)
    for path in ("/api/brands", f"/api/brands/{bid}/posts", f"/api/brands/{bid}/chat", "/api/users"):
        assert stranger.get(path).status_code == 401
    assert TestClient(app).post("/api/login", json={"code": "AAAA-BBBB-CCCC-DDDD"}).status_code == 403
    codes = [stranger.post("/api/login", json={"code": "AAAA-BBBB-CCCC-DDDD"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_member_code_is_limited_and_revocable(owner):
    a, b = make_brand(owner, "A"), make_brand(owner, "B")
    post_b = draft(owner, b, "facebook")
    code = owner.post("/api/users", json={"name": "Ali", "brand_id": a}).json()["code"]
    assert code not in str(db.query("SELECT * FROM users"))
    c = sign_in(code)
    assert [x["id"] for x in c.get("/api/brands").json()] == [a]
    assert c.get(f"/api/brands/{b}/posts").status_code == 404
    assert c.get(f"/api/brands/{b}/chat").status_code == 404
    assert c.post(f"/api/posts/{post_b['id']}/approve").status_code == 404
    assert c.get("/api/users").status_code == 403
    assert c.delete(f"/api/brands/{a}").status_code == 403
    owner.delete(f"/api/users/{owner.get('/api/users').json()[0]['id']}")
    assert c.get("/api/brands").status_code == 401


def test_chat_times():
    now = datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc)  # 10 PM Saturday in Karachi
    def at(text):
        r = chat.parse_time(text, "Asia/Karachi", now)
        return r["when"].astimezone(timezone.utc).strftime("%d %H:%M") if r["mode"] == "at" else r["mode"]
    assert at("at 3 AM") == "05 22:00"
    assert at("at 12:50 am") == "05 19:50"
    assert at("raat 3 baje") == "05 22:00"
    assert at("at 5 PM US time") == "05 22:00"
    assert at("publish now") == "now"
    assert at("3 baje") == "ask"
    assert at("on 12 December at 3 AM") == "ask"
    assert at("at 13 PM") == "ask"
    assert at("upload it") == "best"


def test_chat_prepares_but_never_publishes(owner, monkeypatch):
    sent = []
    monkeypatch.setattr(connectors, "publish", lambda *a: sent.append(a) or "x")
    bid = make_brand(owner)
    say = lambda text, **kw: owner.post(f"/api/brands/{bid}/chat", data={"text": text}, **kw)
    assert say('upload to youtube and instagram now about "facebook tips at 5 PM"',
               files={"file": ("v.mp4", b"video")}).status_code == 200
    reply = owner.get(f"/api/brands/{bid}/chat").json()[-1]
    assert sorted(c["platform"] for c in reply["cards"]) == ["instagram", "youtube"]
    assert all(c["status"] == "draft" and c["media"] and not c["scheduled_at"] for c in reply["cards"])
    assert reply["cards"][0]["media"] != reply["cards"][1]["media"]
    assert worker.publish_due() == 0 and not sent
    say("publish it please")
    assert "Which platform" in owner.get(f"/api/brands/{bid}/chat").json()[-1]["text"]
    assert any("approval" in n["text"] for n in owner.get(f"/api/brands/{bid}/notifications").json())


def test_bulk_drafts_skip_sensitive(owner):
    bid = make_brand(owner)
    for text in ("Lovely video", "This is a scam"):
        owner.post(f"/api/brands/{bid}/inbox", json={"platform": "youtube", "text": text})
    assert owner.post(f"/api/brands/{bid}/inbox/draft-all").json() == {"drafted": 1}
    assert all(not i["draft"] for i in owner.get(f"/api/brands/{bid}/inbox").json() if i["flag"])


def test_nothing_publishes_without_approval_and_edits_reset_it(owner, monkeypatch):
    sent = []
    monkeypatch.setattr(connectors, "publish", lambda *a: sent.append(a) or "123_456")
    bid = make_brand(owner)
    owner.post(f"/api/brands/{bid}/accounts",
               json={"platform": "facebook", "account_id": "12345", "access_token": "t" * 30})
    post = draft(owner, bid, "facebook")
    db.run("UPDATE posts SET scheduled_at=NULL")
    assert worker.publish_due() == 0 and not sent
    assert publish_now(owner, post).status_code == 200
    owner.put(f"/api/posts/{post['id']}", json={"body": "changed"})
    assert worker.publish_due() == 0 and not sent
    owner.post(f"/api/posts/{post['id']}/approve")
    assert worker.publish_due() == 1 and worker.publish_due() == 0
    assert len(sent) == 1
    assert owner.get(f"/api/brands/{bid}/posts").json()[0]["status"] == "published"


def test_future_posts_wait(owner):
    bid = make_brand(owner)
    post = draft(owner, bid, "facebook")
    owner.put(f"/api/posts/{post['id']}", json={"body": "later", "scheduled_local": "2099-01-01T10:00"})
    owner.post(f"/api/posts/{post['id']}/approve")
    assert worker.publish_due() == 0


def test_failure_is_recorded_not_retried(owner):
    bid = make_brand(owner)
    post = draft(owner, bid, "facebook")  # no account connected
    publish_now(owner, post)
    worker.publish_due()
    p = owner.get(f"/api/brands/{bid}/posts").json()[0]
    assert p["status"] == "failed" and "connected" in p["error"]
    assert worker.publish_due() == 0


def test_tiktok_is_manual_and_needs_video(owner):
    bid = make_brand(owner)
    post = draft(owner, bid, "tiktok")
    assert publish_now(owner, post).status_code == 422
    assert owner.post(f"/api/posts/{post['id']}/media", files={"file": ("x.exe", b"MZ")}).status_code == 422
    assert owner.post(f"/api/posts/{post['id']}/media", files={"file": ("v.mp4", b"video")}).status_code == 200
    assert publish_now(owner, post).status_code == 200
    worker.publish_due()
    assert owner.get(f"/api/brands/{bid}/posts").json()[0]["status"] == "ready_manual"
    assert owner.post(f"/api/posts/{post['id']}/posted").status_code == 200


def test_tokens_are_encrypted_and_brand_delete_removes_data(owner):
    bid = make_brand(owner)
    owner.post(f"/api/brands/{bid}/accounts",
               json={"platform": "instagram", "account_id": "99999", "access_token": "SECRETTOKEN" * 3})
    assert "SECRETTOKEN" not in db.one("SELECT secret FROM accounts")["secret"]
    draft(owner, bid, "facebook")
    owner.delete(f"/api/brands/{bid}")
    assert not db.query("SELECT * FROM posts") and not db.query("SELECT * FROM accounts")


def test_policy_rules():
    check = lambda platform, body, **kw: agent.policy_check(
        platform, kw.get("title", ""), body, kw.get("media", ""), kw.get("url", ""), kw.get("banned", ""))
    assert check("facebook", "#a #b #c #d")["errors"]
    assert check("facebook", "buy cheap now", banned="cheap")["errors"]
    assert check("facebook", "follow for follow!")["warnings"]
    assert check("youtube", "text", media="v.mp4")["errors"]  # missing title
    assert not check("instagram", "hello", url="https://example.com/a.jpg")["errors"]


def test_sensitive_messages_are_never_drafted(owner):
    bid = make_brand(owner)
    owner.post(f"/api/brands/{bid}/inbox", json={"platform": "instagram", "text": "This is a scam, I want a refund"})
    item = owner.get(f"/api/brands/{bid}/inbox").json()[0]
    assert item["flag"]
    assert owner.post(f"/api/inbox/{item['id']}/draft").status_code == 422


def test_best_times_switch_to_real_data(owner):
    bid = make_brand(owner, timezone="UTC")
    brand = db.one("SELECT * FROM brands WHERE id=?", bid)
    now = datetime(2026, 12, 5, 1, 0, tzinfo=timezone.utc)
    assert agent.best_times(brand, "facebook", now)["basis"].startswith("general defaults")
    for i in range(8):
        hour, likes = (7, 100) if i < 4 else (16, 1)
        pid = db.run("INSERT INTO posts(brand_id,platform,status,published_at,created_at) VALUES(?,?,?,?,?)",
                     bid, "facebook", "published", f"2026-11-0{i + 1}T{hour:02}:00:00+00:00", db.now())[0]
        worker.save_metrics(pid, {"views": 0, "likes": likes, "comments": 0, "shares": 0})
    result = agent.best_times(brand, "facebook", now)
    assert result["slots"][0] == "2026-12-05T07:00" and "your own" in result["basis"]
    report = agent.report(brand)
    assert report["platforms"]["facebook"]["likes"] == 404
    assert report["platforms"]["facebook"]["engagement_rate"] is None


def test_csv_blocks_formulas(owner):
    bid = make_brand(owner)
    db.run("INSERT INTO posts(brand_id,platform,body,status,created_at) VALUES(?,?,?,?,?)",
           bid, "facebook", "=HYPERLINK(1)", "published", db.now())
    assert "\"'=HYPERLINK(1)\"" in owner.get(f"/api/brands/{bid}/report.csv").text


def fake_platform(monkeypatch, handler):
    monkeypatch.setattr(connectors, "client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))


def test_connector_requests(monkeypatch, tmp_path):
    seen = []

    def handler(req):
        seen.append((req.method, req.url.host, req.url.path))
        if req.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "a"})
        if req.url.path.endswith("/upload/youtube/v3/videos"):
            return httpx.Response(200, headers={"Location": "https://upload.example/session"})
        if req.url.path.endswith("/box"):
            return httpx.Response(200, json={"status_code": "FINISHED", "id": "box"})
        if req.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "box"})
        return httpx.Response(200, json={"id": "done"})

    fake_platform(monkeypatch, handler)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"data")
    post = {"title": "T", "body": "B", "media_url": ""}
    assert connectors.publish("youtube", {"refresh_token": "r"}, post, video) == "done"
    assert connectors.publish("facebook", {"page_id": "1", "access_token": "t"}, post, None) == "done"
    assert connectors.publish("instagram", {"ig_user_id": "2", "access_token": "t"}, post, video) == "done"
    paths = [p for _, _, p in seen]
    assert "/v26.0/1/feed" in paths and "/v26.0/2/media_publish" in paths
    assert any(host == "rupload.facebook.com" for _, host, _ in seen)


def test_platform_errors_hide_tokens(monkeypatch):
    fake_platform(monkeypatch, lambda r: httpx.Response(400, json={"error": {"message": "Invalid token"}}))
    with pytest.raises(connectors.PlatformError) as e:
        connectors.publish("facebook", {"page_id": "1", "access_token": "SECRET"},
                           {"body": "x", "media_url": ""}, None)
    assert "Invalid token" in str(e.value) and "SECRET" not in str(e.value)


def test_buddy_gallery_approve_progress_and_language(owner, monkeypatch):
    monkeypatch.setattr(connectors, "publish", lambda *a: "1_2")
    bid = make_brand(owner)
    owner.post(f"/api/brands/{bid}/accounts",
               json={"platform": "facebook", "account_id": "12345", "access_token": "t" * 30})
    assert owner.post(f"/api/brands/{bid}/gallery", files={"file": ("morning.mp4", b"v")}).status_code == 200
    say = lambda text: (owner.post(f"/api/brands/{bid}/chat", data={"text": text}),
                        owner.get(f"/api/brands/{bid}/chat").json()[-1])[1]
    plan = say("Hey Buddy, upload morning to facebook now, reply in roman")
    assert plan["text"].startswith("Yeh plan") and plan["cards"][0]["media"]
    assert worker.publish_due() == 0
    assert "Approved" in say("approve")["text"]
    assert worker.publish_due() == 1
    texts = [m["text"] for m in owner.get(f"/api/brands/{bid}/chat").json()]
    assert "Facebook: uploading now…" in texts and texts[-1].startswith("Facebook: done")
    assert "no plan" in say("approve")["text"]
    gid = owner.get(f"/api/brands/{bid}/gallery").json()[0]["id"]
    code = owner.post("/api/users", json={"name": "X", "brand_id": make_brand(owner, "other")}).json()["code"]
    assert sign_in(code).get(f"/api/gallery/{gid}").status_code == 404


def test_logo_upload_is_owner_only_png(owner):
    assert owner.post("/api/logos/youtube", files={"file": ("a.png", b"<svg/>")}).status_code == 422
    png = b"\x89PNG\r\n\x1a\n123"
    assert owner.post("/api/logos/youtube", files={"file": ("a.png", png)}).status_code == 200
    assert TestClient(app).get(owner.get("/api/logos").json()["youtube"]).content == png
