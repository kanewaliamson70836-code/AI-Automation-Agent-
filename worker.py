"""Background worker. It publishes ONLY posts a person has approved."""
import logging
import threading
import time

from . import connectors, db

log = logging.getLogger("socialmaster")


def media_path(post: dict):
    return db.data_dir() / "media" / str(post["brand_id"]) / post["media"] if post["media"] else None


def recover():
    """A crash mid-publish leaves the outcome unknown, so never retry blindly."""
    db.run("UPDATE posts SET status='failed', error='Interrupted while publishing. Check the platform "
           "before approving again, to avoid a duplicate.' WHERE status='publishing'")


def tell(brand_id: int, text: str):
    """Buddy's progress updates, shown in the chat."""
    db.run("INSERT INTO chat(brand_id,who,text,at) VALUES(?,?,?,?)", brand_id, "agent", text, db.now())


def publish_due() -> int:
    due = db.query("SELECT * FROM posts WHERE status='approved' AND (scheduled_at IS NULL OR scheduled_at<=?)", db.now())
    done = 0
    for post in due:
        # Claim atomically so a post cannot be sent twice.
        if not db.run("UPDATE posts SET status='publishing' WHERE id=? AND status='approved'", post["id"])[1]:
            continue
        post = db.one("SELECT * FROM posts WHERE id=?", post["id"])
        name = post["platform"].title()
        try:
            if post["platform"] == "tiktok":
                db.run("UPDATE posts SET status='ready_manual', error='' WHERE id=?", post["id"])
                tell(post["brand_id"], "TikTok: it is time. Open Uploads, download the video and post it.")
            else:
                acc = db.one("SELECT secret FROM accounts WHERE brand_id=? AND platform=?",
                             post["brand_id"], post["platform"])
                if not acc:
                    raise connectors.PlatformError(f"No {post['platform']} account is connected for this brand.")
                tell(post["brand_id"], f"{name}: uploading now…")
                remote = connectors.publish(post["platform"], db.unseal(acc["secret"]), post, media_path(post))
                db.run("UPDATE posts SET status='published', remote_id=?, published_at=?, error='' WHERE id=?",
                       remote, db.now(), post["id"])
                tell(post["brand_id"], f"{name}: done. What should I do next?")
                db.audit(post["brand_id"], "agent", f"published post {post['id']} to {post['platform']}")
            done += 1
        except Exception as e:  # one bad post must not stop the queue
            msg = str(e) if isinstance(e, connectors.PlatformError) else f"{type(e).__name__} while publishing. Check the platform before approving again."
            db.run("UPDATE posts SET status='failed', error=? WHERE id=?", msg[:400], post["id"])
            db.audit(post["brand_id"], "agent", f"post {post['id']} failed")
            tell(post["brand_id"], f"{name}: upload failed. {msg[:300]}")
            log.warning("post %s failed: %s", post["id"], msg)
    return done


def sync_comments(brand_id: int) -> tuple[int, list[str]]:
    added, errors = 0, []
    from . import agent
    for acc in db.query("SELECT * FROM accounts WHERE brand_id=?", brand_id):
        if acc["platform"] == "tiktok":
            continue
        try:
            for m in connectors.fetch_comments(acc["platform"], db.unseal(acc["secret"])):
                added += db.run("INSERT OR IGNORE INTO inbox(brand_id,platform,remote_id,author,text,flag,created_at) "
                                "VALUES(?,?,?,?,?,?,?)", brand_id, acc["platform"], m["remote_id"], m["author"],
                                m["text"], agent.flag_inbound(m["text"]), db.now())[1]
        except Exception as e:
            errors.append(f"{acc['platform']}: {e if isinstance(e, connectors.PlatformError) else type(e).__name__}")
    return added, errors


def sync_metrics(brand_id: int) -> tuple[int, list[str]]:
    updated, errors = 0, []
    posts = db.query("SELECT * FROM posts WHERE brand_id=? AND status='published' AND remote_id IS NOT NULL "
                     "ORDER BY published_at DESC LIMIT 100", brand_id)
    for p in posts:
        acc = db.one("SELECT secret FROM accounts WHERE brand_id=? AND platform=?", brand_id, p["platform"])
        if not acc or p["platform"] == "tiktok":
            continue
        try:
            save_metrics(p["id"], connectors.fetch_metrics(p["platform"], db.unseal(acc["secret"]), p["remote_id"]))
            updated += 1
        except Exception as e:
            errors.append(f"post {p['id']}: {e if isinstance(e, connectors.PlatformError) else type(e).__name__}")
    return updated, errors[:5]


def save_metrics(post_id: int, m: dict):
    db.run("INSERT INTO metrics(post_id,views,likes,comments,shares,updated_at) VALUES(?,?,?,?,?,?) "
           "ON CONFLICT(post_id) DO UPDATE SET views=excluded.views, likes=excluded.likes, "
           "comments=excluded.comments, shares=excluded.shares, updated_at=excluded.updated_at",
           post_id, m["views"], m["likes"], m["comments"], m["shares"], db.now())


def _loop():
    last_sync = 0.0
    while True:
        try:
            publish_due()
            if time.time() - last_sync > 1800:  # every 30 minutes, to stay well inside API quotas
                last_sync = time.time()
                for b in db.query("SELECT id FROM brands"):
                    sync_comments(b["id"])
                    sync_metrics(b["id"])
        except Exception:
            log.exception("worker cycle failed")
        time.sleep(30)


def start():
    recover()
    threading.Thread(target=_loop, daemon=True, name="sm-worker").start()
