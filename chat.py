"""Chat box instructions and notifications. The chat only prepares work; a person approves it."""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import agent, db

PLATFORM_WORDS = {"youtube": r"youtube|you tube|yt", "instagram": r"instagram|insta|ig",
                  "facebook": r"facebook|fb", "tiktok": r"tiktok|tik tok"}
US_ZONES = {"America/Los_Angeles": r"\b(pt|pst|pdt|pacific|los angeles)\b",
            "America/New_York": r"\b(et|est|edt|eastern|new york|us time|usa time)\b"}
# Buddy's own messages in the three reply languages. Post captions stay as written.
SAY = {
    "plan": {"en": "Here is the plan. Check each card, then press Approve or type approve.",
             "roman": "Yeh plan hai. Har card check karein, phir Approve dabayein ya approve likhein.",
             "ur": "یہ منصوبہ ہے۔ ہر کارڈ دیکھیں، پھر Approve دبائیں یا approve لکھیں۔"},
    "platform": {"en": "Which platform: YouTube, Instagram, Facebook, TikTok, or all platforms?",
                 "roman": "Kis platform par: YouTube, Instagram, Facebook, TikTok, ya all platforms?",
                 "ur": "کس پلیٹ فارم پر: YouTube، Instagram، Facebook، TikTok یا سب پر؟"},
    "topic": {"en": 'What is the video about? Add it in quotes, for example: about "new winter menu".',
              "roman": 'Video kis bare mein hai? Quotes mein likhein, jaise: about "new winter menu".',
              "ur": 'ویڈیو کس بارے میں ہے؟ واوین میں لکھیں، جیسے: about "new winter menu"'},
    "approved": {"en": "Approved. I will update you here as each upload goes.",
                 "roman": "Approve ho gaya. Har upload ki khabar yahin dunga.",
                 "ur": "منظوری مل گئی۔ ہر اپلوڈ کی خبر یہیں دوں گا۔"},
    "nothing": {"en": "There is no plan waiting for approval.", "roman": "Approve karne ke liye koi plan nahi hai.",
                "ur": "منظوری کے لیے کوئی منصوبہ موجود نہیں۔"},
    "which": {"en": "More than one gallery file matches. Use its exact name: ",
              "roman": "Gallery mein ek se zyada files milti hain. Poora naam likhein: ",
              "ur": "گیلری میں ایک سے زیادہ فائلیں ملتی ہیں۔ پورا نام لکھیں: "},
}
LANG_WORDS = [("roman", r"\broman\b"), ("ur", r"\burdu\b|اردو"), ("en", r"\benglish\b")]
HELP = ('I am Buddy. Try: upload to youtube and instagram at 3 AM about "my morning routine"\n'
        'Or: publish now on facebook about "weekend offer"\n'
        "Other commands: show schedule, report, draft replies.\n"
        "Add US time or PT to give the time in American time. Attach a video with the file button.\n"
        "Nothing goes out until you press Approve.")


def parse_time(text: str, default_tz: str, now: datetime | None = None) -> dict:
    """Return {'mode': 'now'|'at'|'best'|'ask', 'when': aware datetime, 'note': str}."""
    t = text.lower()
    now = now or datetime.now(timezone.utc)
    if re.search(r"\b(now|abhi|immediately|right away)\b", t):
        return {"mode": "now"}
    if re.search(r"\b(\d{1,2}(st|nd|rd|th)|jan(uary)?|feb(ruary)?|march|april|june|july|aug(ust)?|sept?(ember)?|"
                 r"oct(ober)?|nov(ember)?|dec(ember)?|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                 r"next week)\b|\d{4}-\d\d-\d\d", t):
        return {"mode": "ask", "note": "For a specific date, create the draft without a date, "
                                       "then pick the date and time on the post card."}
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\b\.?|p\.?m\b\.?|baje|bje)", t) or \
        re.search(r"\bat\s+(\d{1,2}):(\d{2})\b()", t)
    if not m:
        return {"mode": "best"}
    hour, minute, mark = int(m[1]), int(m[2] or 0), m[3].replace(".", "")
    if minute > 59 or hour > 23 or (mark in ("am", "pm") and not 1 <= hour <= 12):
        return {"mode": "ask", "note": "I could not read that time. Write it like 3 AM or 12:50 PM."}
    if mark in ("am", "pm"):
        hour = hour % 12 + (12 if mark == "pm" else 0)
    elif mark in ("baje", "bje"):
        if re.search(r"\b(raat|rat)\b", t):
            hour = hour % 12 + (12 if 6 <= hour < 12 else 0)
        elif re.search(r"\b(subah|subha|savere)\b", t):
            hour = hour % 12
        elif re.search(r"\b(dopahar|shaam|sham)\b", t):
            hour = hour % 12 + 12
        else:
            return {"mode": "ask", "note": "Is that AM or PM? Write it like 3 AM or 3 PM."}
    zone = next((z for z, rx in US_ZONES.items() if re.search(rx, t)), default_tz)
    local = now.astimezone(ZoneInfo(zone))
    when = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if re.search(r"\b(tomorrow|kal)\b", t):
        when += timedelta(days=1)
    elif when <= local:
        when += timedelta(days=1)
    return {"mode": "at", "when": when}


def parse(text: str, default_tz: str, now: datetime | None = None) -> dict:
    text = re.sub(r"^\s*(?:(?:hey|hi|hello)[\s,]+)?(?:buddy|agent)\b[\s,:!]*(?:please\s+)?", "", text, flags=re.I)
    quoted = re.search(r'["“]([^"”]{3,})["”]', text)
    about = re.search(r"\b(?:about|topic:|topic is)\s+(.{3,})$", text, re.I | re.S)
    topic_match = quoted or about
    topic = topic_match[1].strip() if topic_match else ""
    # Words inside the topic must not be read as platforms or times.
    command = text.replace(topic_match[0], " ") if topic_match else text
    low = command.lower()
    platforms = [p for p, rx in PLATFORM_WORDS.items() if re.search(rf"\b({rx})\b", low)]
    if re.search(r"\b(all platforms|everywhere|all four|charon)\b", low):
        platforms = list(PLATFORM_WORDS)
    if re.search(r"\b(upload|publish|post|schedule|draft a|create)\b", low):
        intent = "post"
    elif re.search(r"\b(repl(y|ies)|jawab)\b", low):
        intent = "replies"
    elif re.search(r"\b(report|analytics|performance)\b", low):
        intent = "report"
    elif re.search(r"\b(schedule|queue|status|pending)\b", low):
        intent = "status"
    else:
        intent = "help"
    if re.search(r"\b(show|list)\b.*\b(schedule|queue)\b", low):
        intent = "status"
    if re.search(r"\b(draft|send|write)\b.*\brepl", low):
        intent = "replies"
    return {"intent": intent, "platforms": platforms, "topic": topic, "time": parse_time(command, default_tz, now)}


def draft_safe_replies(brand: dict) -> int:
    items = db.query("SELECT * FROM inbox WHERE brand_id=? AND status='new' AND flag='' AND draft='' LIMIT 20",
                     brand["id"])
    for item in items:
        db.run("UPDATE inbox SET draft=? WHERE id=?",
               agent.draft_reply(brand, item["platform"], item["text"]), item["id"])
    return len(items)


def _fmt(dt: datetime, tz: str) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%a %d %b, %I:%M %p")


def chosen_language(text: str, current: str) -> str:
    asked = re.search(r"\b(reply|answer|explain|talk|speak|baat|jawab|samjha\w*)\b|\bmein\b|میں", text, re.I)
    return next((code for code, rx in LANG_WORDS if asked and re.search(rx, text, re.I)), current)


def gallery_matches(bid: int, text: str) -> list[dict]:
    """Gallery files whose full name appears in the instruction; the longest name wins."""
    found = [g for g in db.query("SELECT * FROM gallery WHERE brand_id=?", bid)
             if re.search(rf"(?<!\w){re.escape(g['name'])}(?!\w)", text, re.I)]
    if not found:
        return []
    longest = max(len(g["name"]) for g in found)
    return [g for g in found if len(g["name"]) == longest]


def approve_last_plan(bid: int, banned: str) -> tuple[int, list[str]]:
    row = db.one("SELECT posts FROM chat WHERE brand_id=? AND who='agent' AND posts!='' AND at>=? "
                 "ORDER BY id DESC LIMIT 1", bid, (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat())
    done, problems = 0, []
    for pid in (int(i) for i in row["posts"].split(",")) if row else []:
        p = db.one("SELECT * FROM posts WHERE id=? AND brand_id=? AND status='draft'", pid, bid)
        if not p:
            continue
        check = agent.policy_check(p["platform"], p["title"], p["body"], p["media"], p["media_url"], banned)
        if check["errors"]:
            problems.append(f"{p['platform']}: {' '.join(check['errors'])}")
        else:
            done += db.run("UPDATE posts SET status='approved' WHERE id=? AND status='draft'", pid)[1]
    return done, problems


def handle(brand: dict, text: str, attach=None, lang: str = "en") -> tuple[str, list[int]]:
    """attach(post_id, gallery_item_or_None) copies media onto a draft."""
    lang = chosen_language(text, lang)
    bid = brand["id"]
    bare = re.sub(r"^\s*(?:(?:hey|hi)[\s,]+)?buddy[\s,:!]*", "", text, flags=re.I).strip().lower().rstrip(".! ")
    if bare in ("approve", "approved", "approve all", "yes approve", "manzoor"):
        done, problems = approve_last_plan(bid, brand["banned_words"])
        if not done and not problems:
            return SAY["nothing"][lang], []
        return "\n".join(([SAY["approved"][lang]] if done else []) + problems), []
    plan = parse(text, brand["timezone"])
    if plan["intent"] == "replies":
        try:
            n = draft_safe_replies(brand)
        except RuntimeError as e:
            return str(e), []
        flagged = db.one("SELECT COUNT(*) n FROM inbox WHERE brand_id=? AND status='new' AND flag!=''", bid)["n"]
        return (f"I drafted {n} replies. Review them in Inbox, then approve. "
                f"{flagged} sensitive messages are left for you to answer yourself."), []
    if plan["intent"] == "report":
        r = agent.report(brand)
        lines = [f"{k}: {v['posts']} posts, {v['likes']} likes, {v['comments']} comments"
                 for k, v in r["platforms"].items()]
        return "\n".join(lines + r["insights"]) or "No performance data yet.", []
    if plan["intent"] == "status":
        rows = db.query("SELECT * FROM posts WHERE brand_id=? AND status!='published' ORDER BY scheduled_at LIMIT 10", bid)
        return "\n".join(f"{p['platform']}: {p['status']}, " +
                         (_fmt(datetime.fromisoformat(p['scheduled_at']), brand['timezone'])
                          if p['scheduled_at'] else "no time set") for p in rows) or "Nothing is waiting.", []
    if plan["intent"] != "post":
        return HELP, []
    if not plan["platforms"]:
        return SAY["platform"][lang], []
    item = None
    if attach is not None:
        matches = [] if attach.has_upload else gallery_matches(bid, text)
        if len(matches) > 1:
            return SAY["which"][lang] + ", ".join(g["name"] for g in matches), []
        item = matches[0] if matches else None
    if not plan["topic"] and item:
        plan["topic"] = item["name"]
    if not plan["topic"]:
        return SAY["topic"][lang], []
    time = plan["time"]
    if time["mode"] == "ask":
        return time["note"], []
    try:
        drafts = [(p, agent.draft_post(brand, p, plan["topic"])) for p in plan["platforms"]]
    except RuntimeError as e:
        return str(e), []
    ids, lines = [], []
    for platform, d in drafts:
        when = None
        if time["mode"] == "at":
            when = time["when"]
        elif time["mode"] == "best":
            slot = agent.best_times(brand, platform)["slots"][0]
            when = datetime.fromisoformat(slot).replace(tzinfo=ZoneInfo(brand["timezone"]))
        stored = when.astimezone(timezone.utc).isoformat(timespec="seconds") if when else None
        pid = db.run("INSERT INTO posts(brand_id,platform,title,body,scheduled_at,created_at) VALUES(?,?,?,?,?,?)",
                     bid, platform, d["title"], d["body"], stored, db.now())[0]
        if attach is not None and (item or attach.has_upload):
            attach(pid, item)
        ids.append(pid)
        lines.append(f"{platform}: " + ("as soon as you approve" if not when else
                     f"{_fmt(when, brand['timezone'])} your time = {_fmt(when, 'America/New_York')} New York"))
    return SAY["plan"][lang] + "\n" + "\n".join(lines), ids


def notifications(bid: int) -> list[dict]:
    now = datetime.now(timezone.utc)
    out = []
    for p in db.query("SELECT * FROM posts WHERE brand_id=? ORDER BY id DESC LIMIT 200", bid):
        name = p["platform"].title()
        when = datetime.fromisoformat(p["scheduled_at"]) if p["scheduled_at"] else None
        soon = when and timedelta(0) <= when - now <= timedelta(minutes=60)
        if p["status"] == "draft":
            if when and when < now:
                out.append(("bad", f"late-{p['id']}", f"{name}: the time passed without approval. It was not posted."))
            else:
                out.append(("warn", f"approve-{p['id']}", f"{name}: a draft is waiting for your approval."))
        elif p["status"] == "approved" and soon:
            out.append(("info", f"soon-{p['id']}", f"{name}: upload due within the hour."))
        elif p["status"] == "failed":
            out.append(("bad", f"failed-{p['id']}", f"{name}: upload failed. {p['error']}"))
        elif p["status"] == "ready_manual":
            out.append(("warn", f"manual-{p['id']}", f"{name}: it is time. Please post this one yourself."))
        elif p["status"] == "published" and p["published_at"] and \
                now - datetime.fromisoformat(p["published_at"]) < timedelta(hours=24):
            out.append(("good", f"done-{p['id']}", f"{name}: published."))
    waiting = db.one("SELECT COUNT(*) n, MAX(id) m FROM inbox WHERE brand_id=? AND status='new'", bid)
    if waiting["n"]:
        out.insert(0, ("info", f"inbox-{waiting['m']}", f"{waiting['n']} comments or messages need a reply."))
    return [{"level": a, "id": b, "text": c} for a, b, c in out[:30]]
