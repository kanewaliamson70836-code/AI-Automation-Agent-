"use strict";
const $ = (id) => document.getElementById(id);
const PLATFORMS = ["youtube", "tiktok", "instagram", "facebook"];
let me = null, brands = [], bid = null, tab = "Home", logos = {}, seen = null, lastChat = 0, pending = "";

// All user and platform text goes in through text nodes, never innerHTML.
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid);
  if (tag === "textarea" && attrs.value) n.value = attrs.value;
  return n;
}

async function api(path, method = "GET", body) {
  const opts = { method, headers: { "X-SM": "1" } };
  if (body instanceof FormData) opts.body = body;
  else if (body) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw new Error(Array.isArray(d) ? d.map((e) => `${e.loc.at(-1)}: ${e.msg}`).join("; ") : d || r.statusText);
  }
  return data;
}

function say(text) {
  if (!me && $("gatemsg")) return void ($("gatemsg").textContent = text);
  $("msg").textContent = text; $("msg").hidden = !text; if (text) scrollTo(0, 0);
}

function btn(label, fn, cls = "") {
  const b = el("button", { type: "button", class: cls }, label);
  b.addEventListener("click", async () => {
    b.disabled = true; say("");
    try { await fn(); } catch (e) { say(e.message); } finally { b.disabled = false; }
  });
  return b;
}

function field(label, input) { return el("div", {}, el("label", {}, label, input)); }
function input(value = "", type = "text") { const i = el("input", { type }); i.value = value; return i; }
function select(options, value) {
  const s = el("select", {}, options.map((o) => el("option", { value: o }, o)));
  if (value) s.value = value;
  return s;
}
const card = (...kids) => el("div", { class: "card" }, ...kids);
const brand = () => brands.find((b) => b.id === bid);

async function start() {
  const s = await api("/api/state");
  me = s.user;
  $("gate").hidden = !!me;
  $("shell").hidden = !me;
  if (!me) { logos = await api("/api/logos"); return gate(); }
  [brands, logos] = await Promise.all([api("/api/brands"), api("/api/logos")]);
  if (!brands.some((b) => b.id === bid)) { bid = brands[0]?.id ?? null; seen = null; }
  $("brand").replaceChildren(...brands.map((b) => el("option", { value: b.id }, b.name)));
  if (bid) $("brand").value = bid; else tab = "Settings";
  await render();
  poll();
}

function phrase(arabic, meaning, cls) {
  return el("div", { class: cls }, el("div", { class: "ar", lang: "ar" }, arabic), el("div", { class: "tr" }, meaning));
}

function orbit() {
  return el("div", { class: "orbit" }, el("img", { src: "/static/logo.svg", alt: "Buddy, the AI agent" }),
    PLATFORMS.map((p, i) => { const c = chip(p); c.classList.add(`p${i}`); c.title = p; return c; }));
}

function gate() {
  const code = el("input", { type: "password", placeholder: "Enter your access code", "aria-label": "Access code", autocomplete: "off" });
  const go = btn("Use Agent", async () => {
    await api("/api/login", "POST", { code: code.value });
    code.value = "";
    await start();
  }, "primary");
  code.addEventListener("keydown", (e) => e.key === "Enter" && go.click());
  $("gate").replaceChildren(
    el("section", { class: "hello" },
      phrase("مَا شَاءَ اللّٰهُ", "As Allah has willed", "corner left"),
      phrase("أَسْتَغْفِرُ اللّٰهَ", "I seek forgiveness from Allah", "corner right"),
      phrase("بِسْمِ اللّٰهِ الرَّحْمٰنِ الرَّحِيْمِ", "In the name of Allah, the Most Gracious, the Most Merciful", "bismillah"),
      orbit()),
    el("section", { class: "enter" }, el("h1", {}, "AI Automation Agent"),
      el("p", { class: "mute" }, "Say hello to Buddy. Plan, approve and publish from one place."),
      el("div", { class: "gatebox" }, code, go, el("div", { id: "gatemsg", class: "bad", role: "alert" }))));
}

const VIEWS = { Home: home, "Chat with Buddy": chatView, Uploads: queue, Gallery: galleryView, "AI Studio": studioView,
  Inbox: inboxView, Alerts: alerts, Reports: reports, Connectors: connectors, Settings: settings };

async function render() {
  $("tabs").replaceChildren(...Object.keys(VIEWS).map((n) => {
    const b = el("button", { type: "button", "aria-current": n === tab ? "page" : false }, n);
    b.onclick = () => go(n);
    return b;
  }));
  $("heading").textContent = tab;
  if (!bid && tab !== "Settings") return $("main").replaceChildren(card("Add a workspace in Settings first."));
  const wanted = tab, nodes = await VIEWS[tab]();
  if (wanted === tab) $("main").replaceChildren(...nodes);
  const log = document.querySelector(".log");
  if (log) log.scrollTop = log.scrollHeight;
}

function go(name) { tab = name; say(""); render().catch((e) => say(e.message)); }

async function poll() {
  if (!me || !bid) return;
  const asked = bid;
  const items = await api(`/api/brands/${asked}/notifications`).catch(() => null);
  if (!items || asked !== bid) return;
  $("count").textContent = items.length;
  if (seen && "Notification" in window && Notification.permission === "granted") {
    items.filter((i) => !seen.has(i.id)).slice(0, 3)
      .forEach((i) => new Notification("AI Automation Agent", { body: i.text, icon: "/static/logo.svg" }));
  }
  seen = new Set(items.map((i) => i.id));
}

// Official logo file if the owner added one, otherwise a plain initial (no imitation colors).
function chip(key) {
  if (logos[key]) return el("img", { class: "chip", src: logos[key], alt: key });
  return el("span", { class: "chip", "aria-label": key }, key[0].toUpperCase());
}

const SERVICES = [
  ["youtube", "YouTube", "Upload videos, read and answer comments, statistics.", "Social"],
  ["instagram", "Instagram", "Reels and photos, comments and replies.", "Social"],
  ["facebook", "Facebook Pages", "Posts, comments and replies.", "Social"],
  ["tiktok", "TikTok", "Buddy prepares the post and reminds you. You press post.", "Social"],
  ["gemini", "Google Gemini", "Writing engine. Add the key to the .env file, then choose it in Settings.", "AI"],
  ["claude", "Claude", "Send Buddy instructions from Claude.", "Planned"],
  ["chatgpt", "ChatGPT", "Writing and image generation.", "Planned"],
  ["manus", "Manus", "Hand over larger tasks.", "Planned"],
  ["whatsapp", "WhatsApp", "Text and voice-note instructions and replies.", "Planned"],
  ["gmail", "Gmail", "Draft email replies for your approval.", "Planned"],
  ["telegram", "Telegram", "Instruct Buddy from a bot.", "Planned"],
  ["sheets", "Google Sheets", "Save titles, captions and notes.", "Planned"],
  ["drive", "Google Drive", "Pick videos from Drive.", "Planned"],
  ["github", "GitHub", "Project files and updates.", "Planned"],
  ["x", "X (Twitter)", "Write and schedule posts.", "Planned"],
  ["linkedin", "LinkedIn", "Write and schedule posts.", "Planned"],
];

async function connectors() {
  const owner = me.role === "admin";
  const connected = owner ? await api(`/api/brands/${bid}/accounts`) : [];
  const serviceCard = ([key, name, detail, group]) => {
    const on = connected.includes(key);
    const status = group === "Planned" ? ["Not built yet", "warn"] : on ? ["Connected", "good"] : ["Available", "info"];
    const actions = el("div", { class: "row" });
    if (owner && key === "youtube") actions.append(el("a", { class: "btn primary", href: `/oauth/youtube/start?brand_id=${bid}` }, on ? "Reconnect" : "Connect"));
    if (owner && (key === "facebook" || key === "instagram")) {
      const id = input(), token = input("", "password");
      actions.append(el("details", {}, el("summary", {}, on ? "Update connection" : "Connect"),
        field(key === "facebook" ? "Page ID" : "Instagram user ID", id), field("Page access token", token),
        el("div", { class: "row" }, btn("Save", async () => {
          await api(`/api/brands/${bid}/accounts`, "POST", { platform: key, account_id: id.value, access_token: token.value });
          await render(); say("Connected. The token is stored encrypted.");
        }, "primary"))));
    }
    if (on) actions.append(btn("Disconnect", async () => { await api(`/api/brands/${bid}/accounts/${key}`, "DELETE"); await render(); }));
    if (owner) {
      const file = el("input", { type: "file", accept: "image/png", "aria-label": `Official ${name} logo` });
      file.addEventListener("change", async () => {
        const fd = new FormData(); fd.append("file", file.files[0]);
        try { await api(`/api/logos/${key}`, "POST", fd); logos = await api("/api/logos"); await render(); }
        catch (e) { say(e.message); }
      });
      actions.append(el("details", {}, el("summary", {}, "Add official logo"), file));
    }
    return card(el("div", { class: "tile" }, chip(key), el("div", {}, el("h3", {}, name), el("span", { class: `pill ${status[1]}` }, status[0]))),
      el("p", { class: "mute" }, detail), actions);
  };
  const out = [el("p", { class: "mute" }, "To show an official logo, download the PNG from that company's brand page and add it on its card.")];
  for (const [group, title] of [["Social", "Social platforms"], ["AI", "AI engines"], ["Planned", "Coming later"]]) {
    out.push(el("h2", {}, title), el("div", { class: "grid" }, SERVICES.filter((s) => s[3] === group).map(serviceCard)));
  }
  return out;
}

async function galleryView() {
  const items = await api(`/api/brands/${bid}/gallery`);
  const file = el("input", { type: "file", accept: ".mp4,.mov,.jpg,.jpeg,.png", multiple: true, "aria-label": "Choose from your gallery" });
  const add = btn("Add to Buddy's gallery", async () => {
    if (!file.files.length) return say("Choose one or more files first.");
    for (const f of file.files) {
      const fd = new FormData(); fd.append("file", f);
      say(`Uploading ${f.name}…`);
      await api(`/api/brands/${bid}/gallery`, "POST", fd);
    }
    await render(); say("Added. In chat, use the file name to post it.");
  }, "primary");
  const tiles = items.map((g) => {
    const video = /\.(mp4|mov)$/.test(g.file);
    return card(el(video ? "video" : "img", { class: "thumb", src: `/api/gallery/${g.id}`, controls: video, preload: "metadata", alt: g.name }),
      el("h3", {}, g.name), el("div", { class: "row" }, btn("Post this", async () => {
        pending = `upload "${g.name}" to youtube and instagram at 3 AM about "${g.name}"`; go("Chat with Buddy");
      }), btn("Delete", async () => { await api(`/api/gallery/${g.id}`, "DELETE"); await render(); })));
  });
  return [card(el("h2", {}, "Add videos and images"), el("p", { class: "mute" }, "Your phone or computer opens its gallery and you pick the files. Buddy sees only what you add here."), file, el("div", { class: "row" }, add)),
    el("div", { class: "grid" }, tiles)];
}

async function studioView() {
  const results = el("div");
  const maker = (kind, title) => {
    const idea = el("textarea", { placeholder: `Describe the ${kind} you want`, "aria-label": `${title} idea` });
    const count = select(["1", "2", "3", "4", "5", "6"], "3");
    return card(el("h2", {}, title), idea, field("How many", count), el("div", { class: "row" }, btn("Write prompts", async () => {
      const r = await api(`/api/brands/${bid}/studio`, "POST", { kind, idea: idea.value, count: Number(count.value) });
      results.replaceChildren(...r.prompts.map((p, i) => card(el("h3", {}, `${title}: prompt ${i + 1}`), el("p", {}, p),
        btn("Copy prompt", async () => { await navigator.clipboard.writeText(p); say("Copied."); }))));
    }, "primary")));
  };
  const tools = [["ChatGPT", "https://chatgpt.com"], ["Gemini", "https://gemini.google.com"], ["Claude", "https://claude.ai"], ["Manus", "https://manus.im"]];
  return [el("div", { class: "grid" }, maker("image", "Make AI Images"), maker("video", "Make AI Videos")),
    card(el("h2", {}, "Create it in your AI tool"), el("p", { class: "mute" }, "Buddy writes the prompts. Paste them into a tool that makes that kind of media, then add the result to Gallery. Buddy does not generate media itself."),
      el("div", { class: "row" }, tools.map(([n, u]) => el("a", { class: "btn", href: u, target: "_blank", rel: "noopener noreferrer" }, `Open ${n}`)))),
    results];
}

async function home() {
  const [posts, notes] = await Promise.all([api(`/api/brands/${bid}/posts`), api(`/api/brands/${bid}/notifications`)]);
  const n = (status) => posts.filter((p) => p.status === status).length;
  const ask = el("input", { placeholder: 'Hey Buddy, upload to youtube at 3 AM about "…"', "aria-label": "Ask Buddy" });
  const send = btn("Ask Buddy", async () => { pending = ask.value; go("Chat with Buddy"); }, "primary");
  ask.addEventListener("keydown", (e) => e.key === "Enter" && send.click());
  const plan = [["YouTube Shorts", "3 to 5 a week"], ["TikTok", "1 a day"], ["Instagram Reels", "3 to 5 a week"], ["Facebook", "3 to 5 a week"]];
  return [el("div", { class: "card command" }, el("img", { src: "/static/logo.svg", alt: "", width: 96, height: 96 }),
      el("div", {}, el("h2", {}, `Welcome, ${me.name}. What should Buddy do?`), el("div", { class: "row" }, ask, send))),
    el("div", { class: "stats" }, [["Needs approval", n("draft")], ["Scheduled", n("approved")], ["Published", n("published")], ["Failed", n("failed")]]
      .map(([label, v]) => el("div", { class: "card stat" }, el("span", { class: "mute" }, label), el("b", {}, String(v))))),
    el("div", { class: "cols" },
      el("div", {}, card(el("h2", {}, "Activity and alerts"), notes.length ? notes.slice(0, 6).map((i) => el("div", { class: `line ${i.level}` }, i.text)) : el("p", { class: "mute" }, "Nothing needs your attention.")),
        card(el("h2", {}, "Quick actions"), el("div", { class: "row" }, ["Gallery", "AI Studio", "Uploads", "Inbox", "Connectors"].map((t) => btn(t, async () => go(t)))))),
      card(el("h2", {}, "Starting posting plan"), el("table", {}, plan.map(([a, b]) => el("tr", {}, el("td", {}, a), el("td", {}, b)))),
        el("p", { class: "mute" }, "A general starting point, not a guarantee. Adjust it using your Reports.")))];
}

async function chatView() {
  const history = await api(`/api/brands/${bid}/chat`);
  lastChat = history.at(-1)?.id ?? 0;
  const text = el("textarea", { placeholder: 'Hey Buddy, upload to youtube and instagram at 3 AM about "my morning routine"', "aria-label": "Instruction" });
  text.value = pending; pending = "";
  const file = el("input", { type: "file", accept: ".mp4,.mov,.jpg,.jpeg,.png", "aria-label": "Attach video or image" });
  let saved = "en";
  try { saved = localStorage.getItem("lang") || "en"; } catch { /* private window */ }
  const lang = el("select", { "aria-label": "Reply language" }, [["en", "English"], ["roman", "Roman Urdu"], ["ur", "اردو"]].map(([v, t]) => el("option", { value: v }, t)));
  lang.value = saved;
  lang.onchange = () => { try { localStorage.setItem("lang", lang.value); } catch { /* ignore */ } };
  const send = btn("Send", async () => {
    if (!text.value.trim()) return;
    const fd = new FormData();
    fd.append("text", text.value.trim());
    fd.append("lang", lang.value);
    if (file.files[0]) fd.append("file", file.files[0]);
    await api(`/api/brands/${bid}/chat`, "POST", fd);
    await render();
  }, "primary");
  text.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send.click(); } });
  const log = el("div", { class: "log" },
    el("div", { class: "bubble agent" }, "Hi, I am Buddy. Tell me what to post, where and when. Type approve to approve my last plan."),
    history.map((m) => el("div", { class: `bubble ${m.who}` }, m.text, m.cards.map(postCard))));
  const note = brand().ai_provider === "template"
    ? el("p", { class: "warn" }, "Basic writing mode is on. For engaging titles and hashtags, choose Gemini or Ollama in Settings.") : null;
  return [note, card(log, text, el("div", { class: "row" }, file), el("div", { class: "row" }, send, el("div", {}, lang)))].filter(Boolean);
}

// Show Buddy's progress updates, but never wipe something the person is writing.
async function refreshChat() {
  if (!me || !bid || tab !== "Chat with Buddy") return;
  const box = $("main").querySelector('textarea[aria-label="Instruction"]');
  const busy = !box || box.value || $("main").contains(document.activeElement) ||
    [...$("main").querySelectorAll("input[type=file]")].some((n) => n.files.length);
  if (busy) return;
  const history = await api(`/api/brands/${bid}/chat`).catch(() => null);
  if (history && (history.at(-1)?.id ?? 0) > lastChat) await render();
}

async function alerts() {
  const items = await api(`/api/brands/${bid}/notifications`);
  const enable = "Notification" in window && Notification.permission !== "granted"
    ? btn("Turn on browser notifications", async () => { await Notification.requestPermission(); await render(); }, "primary") : null;
  return [card(el("p", { class: "mute" }, "Pop-up notifications work while this page is open in your browser."), enable),
    ...(items.length ? items.map((i) => card(el("div", { class: i.level }, i.text))) : [card("Nothing needs your attention.")])];
}

async function queue() {
  const posts = await api(`/api/brands/${bid}/posts`);
  const make = card(el("h2", {}, "New posts"), el("p", { class: "mute" }, "Use the chat box, or draft here."), ...draftForm());
  return [make, ...posts.map(postCard)];
}

function postCard(p) {
  const locked = p.status === "published" || p.status === "publishing";
  const title = input(p.title), body = el("textarea", { value: p.body });
  const url = input(p.media_url), when = input(p.scheduled_local, "datetime-local");
  const file = el("input", { type: "file", accept: ".mp4,.mov,.jpg,.jpeg,.png" });
  const save = () => api(`/api/posts/${p.id}`, "PUT",
    { title: title.value, body: body.value, media_url: url.value, scheduled_local: when.value });
  const saveAll = async () => {
    await save();
    if (file.files[0]) {
      const fd = new FormData(); fd.append("file", file.files[0]);
      say("Uploading…"); await api(`/api/posts/${p.id}/media`, "POST", fd); say("");
    }
  };
  const label = { draft: "Draft: needs approval", approved: "Approved: scheduled", publishing: "Publishing",
    published: "Published", failed: "Failed", ready_manual: "Post by hand now" }[p.status];
  const kids = [el("div", { class: "tile" }, chip(p.platform), el("div", {}, el("h3", {}, p.platform), el("span", { class: "pill info" }, label)))];
  if (p.us_time) kids.push(el("p", { class: "mute" }, "New York time: " + p.us_time));
  if (p.error) kids.push(el("p", { class: "bad" }, p.error));
  if (locked) {
    kids.push(el("p", {}, p.title), el("p", {}, p.body));
    if (p.status === "published") kids.push(metricsRow(p));
  } else {
    if (p.platform === "youtube") kids.push(field("Title", title));
    kids.push(field("Caption / description", body),
      field(`Publish time (${brand().timezone}). Empty means as soon as approved.`, when),
      field(p.media ? "Media attached. Choose a file to replace it." : "Media file", file));
    if (p.platform === "instagram" || p.platform === "facebook") kids.push(field("Public https image or link URL (optional)", url));
    for (const e of p.check.errors) kids.push(el("div", { class: "bad" }, "Fix: " + e));
    for (const w of p.check.warnings) kids.push(el("div", { class: "warn" }, "Warning: " + w));
  }
  const row = el("div", { class: "row" });
  if (p.status === "draft" || p.status === "failed") {
    row.append(btn("Save and approve", async () => {
      await saveAll(); await api(`/api/posts/${p.id}/approve`, "POST"); await render();
    }, "primary"));
  }
  if (!locked) {
    row.append(btn("Save draft", async () => { await saveAll(); await render(); }),
      btn("Suggest time", async () => {
        const t = await api(`/api/brands/${bid}/times/${p.platform}`);
        when.value = t.slots[0]; say(`Suggested from ${t.basis}. Save to keep it.`);
      }));
  }
  if (p.media) row.append(el("a", { class: "btn", href: `/api/posts/${p.id}/media` }, "Download media"));
  if (p.status === "ready_manual") {
    row.append(btn("Copy caption", () => navigator.clipboard.writeText(p.body)),
      btn("Mark as posted", async () => { await api(`/api/posts/${p.id}/posted`, "POST"); await render(); }, "primary"));
  }
  if (p.status !== "publishing") row.append(btn("Delete", async () => {
    if (confirm("Delete this post from SocialMaster? It stays on the platform if already published.")) {
      await api(`/api/posts/${p.id}`, "DELETE"); await render();
    }
  }));
  kids.push(row);
  return card(...kids);
}

function metricsRow(p) {
  const inputs = ["views", "likes", "comments", "shares"].map((k) => [k, input("0", "number")]);
  return el("details", {}, el("summary", {}, "Enter metrics by hand (needed for TikTok)"),
    inputs.map(([k, i]) => field(k, i)),
    btn("Save metrics", async () => {
      await api(`/api/posts/${p.id}/metrics`, "PUT", Object.fromEntries(inputs.map(([k, i]) => [k, Number(i.value)])));
      say("Saved.");
    }));
}

function draftForm() {
  const topic = el("textarea", { placeholder: "What is the post about? Include real facts, prices and dates.", "aria-label": "Topic" });
  const boxes = PLATFORMS.map((p) => el("input", { type: "checkbox", value: p, checked: true }));
  const trendList = el("div");
  return [topic, el("div", { class: "row" }, boxes.map((b) => el("label", {}, b, " " + b.value))),
    el("div", { class: "row" }, btn("Draft posts", async () => {
      await api(`/api/brands/${bid}/generate`, "POST",
        { topic: topic.value, platforms: boxes.filter((b) => b.checked).map((b) => b.value) });
      await render(); say("Drafts created. Nothing is published until you approve it.");
    }, "primary"), btn("YouTube trends", async () => {
      const t = await api(`/api/brands/${bid}/trends`);
      trendList.replaceChildren(...t.map((x) => el("div", { class: "row" }, x.title,
        btn("Use as idea", () => { topic.value = `Our own original take related to: ${x.title}`; }))));
    })), trendList];
}

async function inboxView() {
  const items = await api(`/api/brands/${bid}/inbox`);
  const platform = select(PLATFORMS), author = input(), text = el("textarea");
  const boxes = new Map();
  const bulk = el("div", { class: "row" }, btn("Draft all safe replies", async () => {
    const r = await api(`/api/brands/${bid}/inbox/draft-all`, "POST");
    await render(); say(`${r.drafted} replies drafted. Read them before approving.`);
  }), btn("Approve and send all drafted", async () => {
    const ready = items.filter((m) => m.status === "new" && !m.flag && m.remote_id && m.platform !== "tiktok" && boxes.get(m.id)?.value.trim());
    if (!ready.length) return say("No drafted replies can be sent automatically.");
    if (!confirm(`Send these ${ready.length} replies exactly as shown on screen?`)) return;
    let failed = 0;
    for (const m of ready) await api(`/api/inbox/${m.id}/send`, "POST", { text: boxes.get(m.id).value }).catch(() => failed++);
    await render(); say(`${ready.length - failed} sent, ${failed} failed.`);
  }, "primary"));
  const out = [card(bulk, el("div", { class: "row" }, btn("Check for new comments", async () => {
    const r = await api(`/api/brands/${bid}/sync`, "POST");
    await render(); say(`${r.new_comments} new comments. ${r.errors.join(" ")}`);
  }, "primary")),
  el("details", {}, el("summary", {}, "Add a message or comment by hand (DMs, TikTok)"),
    field("Platform", platform), field("From", author), field("Message", text),
    btn("Add", async () => {
      await api(`/api/brands/${bid}/inbox`, "POST", { platform: platform.value, author: author.value, text: text.value });
      await render();
    })))];
  for (const m of items) {
    const reply = el("textarea", { value: m.draft, "aria-label": "Your reply" });
    boxes.set(m.id, reply);
    const kids = [el("h3", {}, `${m.platform}: ${m.author || "unknown"} `,
      el("span", { class: "pill" }, m.status === "sent" ? "Handled" : "Waiting")), el("p", {}, m.text)];
    if (m.flag) kids.push(el("p", { class: "bad" }, "Needs you: " + m.flag));
    if (m.status === "new") {
      const manual = m.platform === "tiktok" || !m.remote_id;
      kids.push(field("Your reply", reply), el("div", { class: "row" },
        !m.flag && btn("Draft with agent", async () => {
          reply.value = (await api(`/api/inbox/${m.id}/draft`, "POST")).draft;
        }),
        btn(manual ? "Copy and mark handled" : "Approve and send", async () => {
          if (manual) await navigator.clipboard.writeText(reply.value);
          await api(`/api/inbox/${m.id}/send`, "POST", { text: reply.value });
          await render();
        }, "primary"),
        btn("Dismiss", async () => { await api(`/api/inbox/${m.id}/dismiss`, "POST"); await render(); })));
    } else kids.push(el("p", { class: "mute" }, "Reply: " + m.draft));
    out.push(card(...kids));
  }
  return out;
}

async function reports() {
  const r = await api(`/api/brands/${bid}/report`);
  const a = await api(`/api/brands/${bid}/activity`);
  const cols = ["posts", "views", "likes", "comments", "shares", "engagement_rate"];
  const table = el("table", {}, el("tr", {}, el("th", {}, "platform"), cols.map((c) => el("th", {}, c.replace("_", " ")))),
    Object.entries(r.platforms).map(([k, v]) => el("tr", {}, el("td", {}, k),
      cols.map((c) => el("td", {}, v[c] == null ? "n/a" : String(v[c]))))));
  const note = el("textarea");
  return [card(el("h2", {}, "Performance"), el("div", { class: "scroll" }, table),
    el("p", { class: "mute" }, "Facebook and Instagram views are not collected, so their engagement rate shows n/a."),
    el("div", { class: "row" }, el("a", { class: "btn", href: `/api/brands/${bid}/report.csv` }, "Download CSV"),
      btn("Refresh numbers", async () => { const s = await api(`/api/brands/${bid}/sync`, "POST"); await render(); say(`Updated ${s.metrics_updated} posts. ${s.errors.join(" ")}`); }))),
  card(el("h2", {}, "Suggested actions"), el("ul", {}, r.insights.map((i) => el("li", {}, i)))),
  card(el("h2", {}, "Top posts"), r.top.length ? el("ol", {}, r.top.map((t) => el("li", {}, `${t.platform}: ${t.text} (score ${t.score})`))) : "No data yet."),
  card(el("h2", {}, "Feedback"), field("Tell us what should change", note),
    btn("Send feedback", async () => { await api(`/api/brands/${bid}/feedback`, "POST", { text: note.value }); await render(); say("Thank you. Saved."); }),
    a.feedback.map((f) => el("p", {}, `${f.actor}: ${f.text}`))),
  card(el("h2", {}, "Activity log"), a.audit.map((x) => el("div", { class: "mute" }, `${x.at.slice(0, 16).replace("T", " ")} UTC  ${x.actor}: ${x.action}`)))];
}

function brandForm(b) {
  const f = {
    name: input(b?.name), voice: el("textarea", { value: b?.voice }), audience: input(b?.audience),
    hashtags: input(b?.hashtags), banned_words: input(b?.banned_words),
    timezone: input(b?.timezone ?? "Asia/Karachi"), region: input(b?.region ?? "PK"),
    ai_provider: select(["template", "ollama", "gemini"], b?.ai_provider),
  };
  const labels = { name: "Workspace or brand name", voice: "Brand voice", audience: "Audience", hashtags: "Preferred hashtags",
    banned_words: "Banned words (comma separated)", timezone: "Timezone", region: "Country code for trends",
    ai_provider: "Writing engine: template (no AI), ollama (private, on this computer), gemini (Google may use free-tier content)" };
  return card(el("h2", {}, b ? "Brand settings" : "Add a workspace (brand or client)"),
    Object.entries(f).map(([k, i]) => field(labels[k], i)),
    el("div", { class: "row" }, btn(b ? "Save" : "Add workspace", async () => {
      const body = Object.fromEntries(Object.entries(f).map(([k, i]) => [k, i.value]));
      const r = await api(b ? `/api/brands/${b.id}` : "/api/brands", b ? "PUT" : "POST", body);
      if (!b) bid = r.id;
      await start(); say("Saved.");
    }, "primary")));
}

async function settings() {
  const out = [];
  if (bid) out.push(brandForm(brand()));
  if (me.role !== "admin") return out;
  if (bid) {
    const person = input();
    const people = await api("/api/users");
    out.push(card(el("h2", {}, "Access codes (share with your team or clients)"),
      el("p", { class: "mute" }, "Each person gets their own code and sees only the workspace you choose in the top menu."),
      field(`Person's name (workspace: ${brand().name})`, person), el("div", { class: "row" }, btn("Create access code", async () => {
        const r = await api("/api/users", "POST", { name: person.value, brand_id: bid });
        await render(); say(`Access code for ${person.value}: ${r.code}\nCopy it now. It will not be shown again.`);
      }, "primary")),
      people.map((u) => el("div", { class: "row" }, `${u.name} (${u.brand})`,
        btn("Revoke", async () => { await api(`/api/users/${u.id}`, "DELETE"); await render(); })))));
  }
  out.push(brandForm(null));
  if (bid) out.push(card(el("h2", {}, "Delete this brand"), btn("Delete brand and all its data", async () => {
    if (prompt(`Type the brand name to delete it: ${brand().name}`) !== brand().name) return;
    await api(`/api/brands/${bid}`, "DELETE"); bid = null; await start();
  })));
  return out;
}

$("brand").addEventListener("change", (e) => { bid = Number(e.target.value); seen = null; say(""); render().then(poll).catch((x) => say(x.message)); });
$("bell").addEventListener("click", () => go("Alerts"));
$("logout").addEventListener("click", async () => { await api("/api/logout", "POST"); me = null; bid = null; tab = "Home"; $("main").replaceChildren(); say(""); await start(); });
setInterval(poll, 30000);
setInterval(refreshChat, 10000);
start().catch((e) => say(e.message));
