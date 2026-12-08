# AI Automation Agent (call it Buddy)

An agent for YouTube, TikTok, Instagram and Facebook with its own chat box.
**Nothing is published or replied to until a person approves it.**

## Start it (on your own computer)
Needs Python 3.10 or newer (on Windows tick "Add Python to PATH" while installing).

- Windows: double-click `start-windows.bat`.
- Mac or Linux: `pip install -r requirements.txt` then `python3 run.py`.

Open http://127.0.0.1:8000. Your **owner access code** is created on first start in `data/OWNER-CODE.txt`.
Paste it to open the agent. Keep it private. Lost or leaked: `python run.py --new-owner-code`.

## Your link and access code
Double-click **`START BUDDY WITH LINK.bat`**. It starts the app, shows your owner access code and prints a
`https://....trycloudflare.com` link. (It installs Cloudflare's free tool with winget the first time; if it asks,
close the window and double-click again.)

For other people: in Settings add a workspace for each, select it, create an access code with their name, and
send them the link and their code separately. Use Revoke to cut off access.

The link works only while both windows are open and **changes on every restart**. Cloudflare describes these
quick links as meant for testing, with no uptime guarantee. A permanent public service needs a server and a domain.
Connect YouTube from your own computer at 127.0.0.1, not through the link.

## Chat commands
- `upload to youtube and instagram at 3 AM about "my morning routine"` (attach the video)
- `publish now on facebook about "weekend offer"`
- `post on all platforms tomorrow at 5 PM US time about "new menu"`
- `show schedule`, `report`, `draft replies`, `approve`
- Add a file in Gallery, then use its name: `upload morning to youtube at 3 AM`
- `reply in urdu`, `reply in roman`, or use the language menu (Buddy's chat messages only)

Times are your workspace timezone unless you write US time, ET or PT. The chat understands these command
patterns, not free conversation. It can't yet listen to voice notes.

The agent publishes and syncs only while this program is running and the computer is awake.

## What it does
| | YouTube | Instagram | Facebook | TikTok |
|---|---|---|---|---|
| Draft captions | yes | yes | yes | yes |
| Publish after approval | video | Reel, or photo from a public URL | text, link, photo, video | by hand |
| Fetch comments and send approved replies | yes | yes | yes | by hand |
| Fetch metrics | views, likes, comments | likes, comments | likes, comments, shares | typed in |
| Trends | popular videos in your country | no | no | no |

Not included: making videos or images, automatic direct messages (paste them into Inbox to draft a reply),
follower analytics, automatic likes or follows.

Best posting times start as general defaults and switch to your own results after 8 posts with data.

## Writing engines (set per brand)
- `template`: no AI, works immediately, very basic. It does NOT write engaging titles.
- `ollama`: install Ollama, run `ollama pull llama3.2`. Private and free; needs a reasonably capable computer.
- `gemini`: put a free key in `.env`. Google may use free-tier content to improve its products,
  so get a client's permission first.

## Connect accounts
Copy `.env.example` to `.env` first.

**Facebook and Instagram** (developers.facebook.com)
1. Create an app. Instagram must be a Professional account linked to a Facebook Page.
2. Get a long-lived **Page access token** with: pages_show_list, pages_manage_posts, pages_read_engagement,
   pages_read_user_content, pages_manage_engagement, instagram_basic, instagram_content_publish,
   instagram_manage_comments.
3. In Settings, enter the Page ID (Facebook) or Instagram user ID, plus the token.

Accounts belonging to people without a role on your Meta app need Meta App Review (Advanced Access).

**YouTube** (console.cloud.google.com)
1. Create a project and enable "YouTube Data API v3".
2. Create an OAuth client (Web application) with redirect URI `http://127.0.0.1:8000/oauth/youtube/callback`.
3. Put the ID and secret in `.env`, restart, then press "Connect YouTube" in Settings.

## Platform limits you should know before promising clients anything
- **YouTube:** uploads from unaudited API projects are locked private until Google audits the project.
  While the OAuth screen is in "Testing" status, the connection expires after 7 days.
- **TikTok:** unaudited apps can only post privately, so this app prepares the post and you publish it.
- **Meta:** review is required to manage accounts outside your app's own roles.

## Privacy
- Access codes are stored only as hashes. Platform tokens are encrypted with `data/secret.key`.
- Back up the whole `data` folder and keep it private.
- "Delete brand" removes that workspace's records, media and access codes from this app.

## Not built yet
Gmail, WhatsApp, Telegram, Google Sheets, Drive, X, LinkedIn, Claude/ChatGPT writing, file manager.
Browser pop-up notifications appear only while the page is open.

## Tests
`pip install pytest` then `python -m pytest`. Platform calls are simulated; test each real account
with one harmless post before relying on it.
