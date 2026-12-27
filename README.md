# TGA Store | API

A production-ready Telegram marketplace bot for digital accounts, social-media services, automated payments, wallet management and reseller operations.

## Highlights

- **Clone panel that actually works**: `🔑 API & Stock` opened a `KeyError: 'api_key'` screen and the key prompt refused to save whenever the store call failed, so changing the stock API key never worked. The key is now **saved first, verified second** (with a browser user agent + redirect following), the section renders with a key already saved, and three working buttons — **📦 Check Stock & Balance**, 🔍 **Test Connection** and 🗑 **Remove Key** — show `✅ verified · ₹balance`, the country/number count and when it was scanned
- **Social Media Services sells for real inside every clone**: the 🚀 button now sits **directly under ✈️ Buy Telegram**, the catalog is no longer “preview only”, and a clone buyer orders, pays from his **clone wallet** and gets status updates from **his own** clone bot. Orders live in `clone_u<owner>_smm_orders`, so the store's SMM shelf stays clean
- **Two logs for every clone sale**: the clone owner's sales/admin channels get the card first (Premium footer + `• Buy Now •` with **his** handle), then the **main bot** posts the store's copy with one extra line — `🛒 Purchased via Clone Bot` — through the same `clone_sales` queue as number purchases (nothing lost on restart, nothing posted twice)
- **Clone history, like the main bot**: `📑 History` inside a clone now counts the buyer's **SMM orders and SMM spend** next to numbers and deposits and carries a **🚀 Social Media Orders** button that opens his live order list (🔄 status refresh included); the owner's **Admin → 📊 Statistics** gained a paginated **🚀 SMM Orders · History** screen with every order of *his* clone, buyer, price, status and lifetime revenue — and a clone never messages its owner `Bot Restarted` any more (that feature was removed)
- **Static-crypto (Prime Pay USDT) deposits fixed**: the USDT screen was hidden behind three things at once — a saved webhook secret, a numeric `PORT` and the key — so a worker deployment answered “USDT deposits are currently unavailable” to every buyer on a perfectly valid key. Now **only the `pws_…` key is required**; the balance arrives by webhook (when registered), by the **~4-minute background deposit poll** (own `last_auto_check` throttle, so it never blocks the buyer's button) or by **✅ Check Payment**, all through one unique ledger entry (`prime_pay:<deposit id>`) so a deposit cannot be credited twice. Settlement no longer needs a replica set (standalone MongoDB falls back to an idempotent credit), the address screen says honestly which mode is active, and **Admin → 💳 Payment Settings** prints the key, the secret, the **exact webhook URL to register** and the credit mode
- **Every country on one screen**: there is no separate “All Countries” button any more — All-Apps OTP (Server 3) and Server 4 list the complete provider snapshot, **20 countries per page with numbered page buttons (1, 2, 3 …)** exactly like the Server 2 grid, and every country list is sorted **cheapest price first**. Country lists are **snapshot first**: the screen is rendered from the best snapshot already known (fresh, stale, or restored from MongoDB after a restart) and refreshed in the background with a cooldown plus exponential back-off, so provider throttling can never replace the country list with “Route Busy”. The scan itself fires smaller batches (8) with a pause, and tapping a country reuses the snapshot rows instead of a live provider call
- **One sales log for every server**: Server 1, Server 2, Server 3 (Telegram market and WhatsApp store), All-Apps OTP, Server 4 and SMM all post the *same* card rendered by `sales_log.py` — `✅ New Number Purchase Successful`, one blockquote with a fixed row order (Country → Application → Number → Code → Server → Password → Price → Buyer/User ID/Balance/Profit), masked numbers (`+959…****00`), masked code in the public channel, the owner's Premium tick (`4913490501279154993`) and a `• ✈️ @bot || @updates` footer. The field is always labelled **Code** (never “OTP”), and the public/admin variants differ only by the buyer rows
- **Binance Pay key + secret in the admin panel**: **Admin → 💳 Payment Settings → 🔑 Binance API Key / 🔐 Binance Secret** (store in MongoDB, masked to the last 4 characters, `panel`/`env` badge, `🗑 Clear Binance Keys`); `auto_pay.get_binance_pay_transactions()` resolves the pair on every call, so a rotated secret signs the next deposit without a redeploy and a missing pair is logged instead of calling out with an empty key
- **Developer API is live (bot ⇄ website parity)**: the screen prints only the **Base URL** (`🔗 Base URL: <code>…/api/v1</code>`) — the old quick-test link and action list were removed on request. The dashboard **API Docs** button opens a real screen — the user's key (`TGAS2` + 10 digits, exactly the website's format), a **📘 API Documentation** button to `tgastore.rulebreaker.cc/docs`, `📋 Copy API Key`, `🆕 Create API Key`, `🔄 Reset Key`, `🗑 Revoke Key` and `🧾 API Logs` (action, method, status, duration, relative time). Keys and logs live in the shared `api_keys` / `api_logs` collections (`_id` = key, `user_id`, `user_telegram`, `created_at`, `last_used_at`), so a key minted in the bot authenticates the website's `/api/v1` (`available_countries`, `country_info`, `get_balance`, `getNumber`, `getCode`) and every website request shows up in the bot's log screen; one key per user, key events are reported to the admin log with the key masked
- **Server 3 (WhatsApp / Telegram market) logs every purchase**: the number allocation posts a `🛒 Number Purchased — Server 3` card to the admin log **immediately** (before any code exists), the received code posts the shared sales card once per order plus the admin card (`Code Received Again` on a re-request), the manual **Get OTP** path logs too, and the auto-cancel timeout posts an `↩️ Order Auto-Cancelled` refund card. Orders now store a catalog snapshot (`item_id`, `category`, `service`, `country_code`, `public_logged`), so a re-created catalog row can no longer kill the OTP poller (that silent `return` was why a paid WhatsApp number could leave no trace), refunds work without the catalog row, the buy button is single-shot, and a failed sales/admin send reports `⚠️ Log Delivery Failed` instead of being swallowed. The All-Apps OTP purchase path announces its number too
- **UPI + USDT (Cwallet) gateway keys live in the admin panel too**: **Admin → 💳 Payment Settings** now has `🔑 UPI API Key`, `🌐 Set UPI API URL`, `🔑 USDT Cwallet Key` and `🌐 Set Cwallet API URL`. Values are stored in MongoDB (`settings._id="gateway_api"`), masked to the last 4 characters with a `panel` / `env` / `default` badge, the raw message is deleted from the chat, `clear` removes the panel value, and `auto_pay` resolves the key at call time so a rotation applies to the very next deposit with no redeploy — `UPI_API_KEY` / `UPI_API_URL` / `CWALLET_API_KEY` / `CWALLET_API_URL` stay the optional env fallback
- **FamPay API key lives in the admin panel**: no key is hard-coded in the repo any more — **Admin → 💳 Payment Settings → 🔑 FamPay API Key** stores it in MongoDB (masked to the last 4 characters, applied instantly, `FAMPAY_API_KEY` only as an optional env fallback) and the 🗑 button clears it; FamPay cannot be set as the active gateway without a key, a rejected key is logged for the admin, and the buyer only ever sees a normal "temporarily unavailable / try again" message
- **App rows keep the brand logos**: All-Apps and Server 4 show the owner-supplied Premium logo of every listed app (real Gmail / Instagram / Netflix artwork); only an app without a brand ID falls back to the pack-verified 📲, so the old random-glyph fallback can never appear. The sales-log application row always uses the pack-verified 📲
- **Read & Generate Session (More → 🔐)**: a self-service session desk — send a `StringSession` string, a `.session` file, a `.zip` (or a `.txt` with the string) and the bot connects to that account and returns its newest login **Code** with a **Copy Code** / **Read Again** button; or send your phone number and the bot runs the whole login (code → two-step password) and returns the same account as a **StringSession**, a Telethon **`.session`** file and a **`.zip`** of both. Nothing is stored: the read source lives in memory for the 15-minute "Read Again" window, login codes and two-step passwords are deleted from the chat right after use, temporary files are removed in a `finally` block, and the word is always **Code** (never "OTP")
- **Native Telegram Rich Messages** (Bot API 10.3) for text, edits and media blocks, with automatic classic fallback
- **Bot main Premium emoji** (`5071058265660457858`) in the dashboard, headers and log footer, with owner-set Premium brand logos for the first-page apps (Facebook, Amazon, Discord, Netflix, Snapchat, Microsoft, Apple, Uber, PayPal, Spotify, Steam, Reddit, Tinder), and a pack-verified phone icon only as the fallback for an app without a brand ID and dedicated **Next / Previous** arrow emoji IDs for pagination
- **Server 2 logs are unmissable**: a purchase + received code always posts the shared sales card to the sales channel and the full card to the admin log (the code that used to die on an undefined price is gone; a re-requested code goes to the admin log without duplicating the public post, and a delivery failure is reported to the admins instead of being swallowed)
- **One tap, one number — and a log for every purchase**: the Server 2 buy flow can no longer double-charge. A per-user in-flight lock makes `srv2_buy` single-shot (the second update of a double tap is answered with "still processing", not with a purchase), a short post-purchase cooldown swallows stale-keyboard taps on the same country, the order is written with `public_logged` from the start, and **every** purchase now posts a `🛒 Number Purchased` card to the admin log the moment the money is spent — before any login code exists. A provider that returns no number posts `⚠️ Number Not Issued` with the real reason (and confirms nothing was deducted), a failed order insert posts `⚠️ Order Save Failed`, and the crash path answers the buyer that no money was taken. **Buy Again** was removed from the purchase-success screen and now appears only after the login code arrives (and on the History order card), always reopening the country screen so the buyer confirms before another number is bought. Every failure card the buyer sees is the neutral `❌ Purchase Failed — Please contact support` (with a **Contact Support** button) — provider balance, API state and stock problems stay in the admin log
- **API debug log shows who did it**: every Server 2 provider call (buy, get-code, logout) is posted to the admin log with the buyer's @username, name, clickable user ID and a note (country, price, number, hash) next to the request, status and raw response
- **Order history everywhere**: `📦 My Orders` in All-Apps OTP (Server 3), Server 4 and Server 2 — copy the number again, or **re-receive the OTP from the number's provider session** while it is still active/refunded status per order
- **Current-page marker always visible**: the page you are on stays highlighted as **`• 2 •`** in every numbered pager (Server 1, Server 2, Server 3 Telegram market, All-Apps OTP, Server 4) — the keyboard normaliser used to strip the `• … •` wrapper and turn the highlighted page into a plain page number
- **API Docs is an admin switch**: **Admin → 📚 API Docs** (or **🎛️ Switches**) toggles the user dashboard button on/off; ON → the button is in the menu, OFF → it disappears and the callback answers "API Docs is currently unavailable". The same screen holds every other switch (SMM, WhatsApp, Store, Maintenance) and each change applies on the very next tap. The dashboard button is **never full width**: store ON → `🏪 Store | 📚 API Docs`, store OFF → `📚 API Docs | ➕ More`
- **Provider privacy on every user screen**: buyers only ever see **TGA Store** — supplier / panel names (TGPVA, TG-Lion, TemporaSMS, LZT Market, SMM panels and their env vars) are admin-only. The Server 2 order card shows `Status: Purchased · TGA Store`, user-side errors say "service is busy / temporarily unavailable" instead of naming a provider, and `tests/test_provider_privacy.py` fails the build if a brand name creeps back into a user screen
- **Every country in the world shows its flag**: `country_flags.py` now carries the complete ISO 3166-1 table (all **249** countries and territories) plus every official name, alpha-3 code, provider spelling and stock suffix (`USA Virtual Numbers`, `Central African Rep.`, `Congo (DRC)`, `Congo (Republic)`, `Türkiye`, …), so Server 1, Server 2, Server 3 (Telegram market and All-Apps OTP) and Server 4 resolve **every** row — including the 48 names that used to render without a flag (China, Dominican Republic, Greenland, Bermuda, Åland Islands …) and the five codes missing from the bundled pack (BV, HM, MF, SJ, UM). Flags are *restricted* custom emoji for bots (the id is accepted but never rendered), so a flag stays plain Unicode text — that always renders — and `PREMIUM_FLAGS=1` switches every flag to `<tg-emoji>` for a bot that owns a usable flag pack; everything else keeps its Premium emoji
- **Server 2 API keys from the admin panel**: TG-Lion (key + ID) and TGPVA keys are set from **Admin Panel → 🖥 Servers → 🔑 S2 API Keys**, stored in MongoDB and applied instantly (no redeploy); `TGLION_API_KEY` / `TGLION_ID` / `TGPVA_API_KEY` remain the fallback, only the last 4 characters are ever displayed, the raw message is deleted after saving, and the dashboard shows which source each key comes from
- **Chat commands for every screen**: `/menu`, `/s1`, `/s2`, `/s3`, `/s4`, `/allapp`, `/ws` (WhatsApp), `/smm`, `/store`, `/profile` (`/account`, `/me`), `/recharge` and `/balance` open exactly the same screen as the matching button — each command sends one placeholder and then runs the real callback handler (`command_screens.open_screen`), so there is no duplicated render logic to keep in sync; `/s4tg` keeps the old straight-to-Telegram shortcut and the whole list is registered in Telegram's command menu
- **`/ping`** reports live bot speed (Telegram API, database, event-loop lag, handler timings) with a FAST / NORMAL / SLOW badge plus the **DB cache hit-rate**
- **No event-loop blocking (speed)**: PyMongo is synchronous, so every read used to freeze *every* user for a full round-trip. Now the `users` collection is wrapped by `perf_cache` (short TTL cache, write-through invalidation, deep-copied results), the ban check runs in a worker thread, settings / force-sub / admin configs are refreshed off-loop every 2 s, all payment gateway calls (`UPI`, `FamPay`, `Binance Pay`, `OxaPay` — blocking `requests`) run in threads, the OTP and SMM background loops no longer query/`create_index` on the event loop, the Account counters and Server 2 history use `asyncio.gather(to_thread(...))`, hot-path Mongo indexes are created once at boot, the driver is pooled/timed-out, and a **Rich Message circuit breaker** stops paying two Telegram round-trips per message when the connected Bot API server rejects rich messages
- **Restart report for admins**: every boot sends one professional card to the admins and the admin log — status, restart time, boot time, session number and previous session length, PID, version, git build, runtime, host, per-service online/disabled status and how many recipients received it. A failed send never blocks startup
- **Premium custom emoji only** in message text, media captions and buttons, loaded from the bundled `EMOJI_IDS` packs — emojis without a Premium ID (flags, etc.) are automatically replaced with a Premium fallback, and callback toasts (which cannot carry custom emoji) are shown without emoji. The one exception is **country lists**: country buttons are plain country names with no per-country Premium icon (every other button keeps its Premium icon)
- **One Close / Cancel icon everywhere**: the owner-supplied Premium cancel emoji (`5240241223632954241`) replaces the pack default, so every `❌ Cancel` / `❌ Close` button and marker in every screen (Server 1–4, All-Apps, SMM, recharge, OTP, admin) renders the same icon
- Bot username is admin-configurable: set `BOT_USERNAME` in the env and it appears in every log message/footer; leave it empty and the bot automatically resolves its own username from Telegram (`get_me`) at startup. Channel usernames also come from the same env vars (`UPDATES_CHANNEL`, `SALES_LOG_CHANNEL`) everywhere. Log-channel posts use Premium custom emoji (including the branded footer)
- **$1 = ₹100** everywhere: Server 2 / Server 3 prices, wallet USD display, display-currency conversion and USDT/crypto deposits all use the same 100 rate
- **Referral Commission** (not a deposit commission): when a referred user deposits, the *referrer* earns the admin-set `refer_commission_percent` % of that deposit; the depositor receives only their own deposit. Set it from **Admin → Refer & Commission** or `/setrefercomm <percent>`
- English, Russian, Arabic (Saudi Arabia), Chinese and Indonesian onboarding
- User-selectable INR (`₹`) or USD (`$`) display currency
- Telegram and WhatsApp account marketplace, SMM reseller, product store and recharge flows
- Admin-controlled SMM and WhatsApp visibility switches
- Full **OTP Services admin panel** (`/otpadmin` or Admin → 📲 OTP Services) for the TemporaSMS All-Apps storefront: runtime API-key management, service/operator switches, markup control, provider tools and an orders/reconciliation dashboard
- SMM provider keys managed from `/smmadmin` (private-chat entry; keys are not shown in panel settings)
- Manual SMM service setup for the Telegram and Instagram customer categories, with INR pricing per 1,000 and minimum/maximum quantities
- Central `/admin` control center with live analytics and bot/SMM-monitor health checks
- API Docs entry point (coming soon)
- MongoDB persistence, environment-sourced app credentials, and database-stored SMM provider keys

## Setup

1. Install Python 3.11+ and dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Copy `example.env` to `.env` and fill in the required values.
3. Start the bot:
   ```bash
   python bot.py
   ```

### Required environment variables

- `BOT_TOKEN` — token from BotFather
- `ADMIN_IDS` — comma-separated Telegram user IDs
- `MONGO_URI` — MongoDB connection string
- `API_ID` and `API_HASH` — Telegram application credentials for Telethon flows
- `TGLION_API_KEY`, `TGLION_ID` and `TGPVA_API_KEY` — Server 2 provider credentials (previously hard-coded in source; rotate any key that was ever committed)
- `CLONE_SLOTS` / `CLONE_BOT_TOKEN1..3` — optional clone slots (see **Clone bots** below); the admin panel wins over these

Keep production credentials out of source control. Existing integrations read credentials from environment variables; SMM provider keys are stored in the bot database after being entered through `/smmadmin`. Never commit a populated `.env` file.

## Read & Generate Session (`More → 🔐 Read & Generate Session`)

`session_tools.py` adds a session desk to the main bot. **More → 🎉 Redeem → 🔐 Read & Generate Session** — one full-width button directly under Redeem. Every screen is
translated into all five interface languages (`SESSION_TEXT` in `i18n.py`) and
every label is **Code** — the word "OTP" never appears.

### 📥 Read Code

The user sends his account session in any of these shapes:

| Input | How it is handled |
| --- | --- |
| `StringSession` string | pasted text, used as-is |
| `.session` file | uploaded Telegram/Telethon SQLite session, used as-is |
| `.zip` | unpacked safely (path traversal entries are dropped), the first `.session` inside wins, otherwise a `.txt` with a StringSession |
| `.txt` | the first StringSession-shaped line inside |

The bot then connects with `API_ID` / `API_HASH`, checks
`is_user_authorized()`, reads the newest message of Telegram's own service chat
(`777000`) and answers with the login **Code**, its timestamp, **📋 Copy Code**
and **🔄 Read Again**. A session that is logged out, a chat with no code yet and a
timeout each get their own neutral message; uploads over 4 MB are refused.

### 📤 Generate Session

`phone number → login Code → two-step password (only when the account has one)`
runs on a fresh in-memory client. Success returns the same account in all three
shapes in the chat — the StringSession itself as a copyable `<code>` block,
`session.txt`, the Telethon `.session` file and a `.zip` with both files.

The card on top names the account that was logged in: **number** (exactly as
Telegram reports it), **name**, **@username** and **user ID**, so the user can
confirm it is the right account before he uses the session.

### 📱 Manage Devices

Every session screen (right after a generation and on a read result) has a
**Manage Devices** button. It reconnects with the same session and lists the
account like Telegram's own *Active Sessions* screen: one block per device with
**device name + system** (e.g. `iPhone 14 Pro · iOS 17.5`), the app, the country,
when it was last active, and which one is **this device**. The account number,
name and username sit at the top of the list. Every other device gets a
**🚪 Remove** button (`ResetAuthorizationRequest`) and the list refreshes right
after a removal.

### Privacy & cleanup

* Sessions, codes and passwords are never logged, never written to MongoDB and
  never posted to the admin log.
* The login Code and the two-step password messages are deleted from the chat as
  soon as they are used.
* A read source — and the session of a freshly generated account, for
  **Manage Devices** — is kept in memory only for the `READ_CACHE_TTL` window
  (15 minutes) and dropped when the user leaves the screen.
* Generated files and uploads live in a temporary directory that is removed in a
  `finally` block, whatever happens on Telegram's side.

`API_ID` / `API_HASH` must be set for the tools to work; without them the screen
answers "service unavailable" instead of starting a login and never shows an
internal error. Tests: `tests/test_session_tools.py` (helpers, translations,
handler wiring, a real `SQLiteSession` round-trip) and the panel harness
(`SESSION MENU OK`).

## Clone bots

A clone is a **complete second store bot** on the buyer's own token. Everything a
user sees is **English only** and styled exactly like the main bot (Rich Messages,
Premium emoji, languages, currencies).

### How a user gets one

`More → 🤖 My Own Bot` (or `/mybot`) shows the full four-step guide, then: send the
@BotFather token → the bot starts immediately and **that user becomes its
owner/admin**. The same screen has **▶️ Start · ⏸ Stop · 🚪 Disconnect**. Rules:

* **one user = one clone bot**, and one token can never run twice;
* the clone keeps its own data — `clone_u<owner>_users`, `clone_u<owner>_orders`,
  `clone_u<owner>_deposits`, `clone_u<owner>_settings`, and its own SMM shelf
  `clone_u<owner>_smm_orders` / `clone_u<owner>_smm_settings`; the main wallet is
  never touched and the store's own `smm_orders` never mixes with a clone's;
* the only link to the main bot is **HTTP**: the clone buys stock from the public
  Developer API with an API key its owner pastes inside his own panel.

### Inside the clone

Dashboard shows the **clone bot's own name** (from `getMe`) and the user's **real
first name** — the owner can rename the store any time in
`/admin → 💼 Business → 🏪 Bot Name`.

Menus (identical layout to the main bot):

```
✈️ Buy Telegram Account
🚀 Social Media Services        ← directly under Buy Telegram
💳 Recharge          | 👤 Account
🎁 Refer & Earn      | ➕ More
👨‍💻 Support
```

```
More → 💸 Balance | 🔁 Transfer Balance
       🎟 Redeem  | 📑 History
       ⚙️ Settings   (language · currency)
```

`✈️ Buy Telegram Account` opens the **server picker**, exactly like the main bot:

```
✈️ Server 1 (Main Server)      ← the accounts the store owner added with /add
✈️ Server 2 (Good Quality)     ← live numbers from the stock API
```

The picker is just those two lines plus the status — the old description lines
(`📦 Store accounts · instant login code`, `⚡ Live numbers from the stock API`)
were removed on request. Both lists are cheapest first, **20 per page in two
columns of 10** (left 10 / right 10) with the `• N •` page marker.

**One emoji per spot:** a screen never shows the same emoji twice in a row.
`rich_messages.collapse_double_emoji()` runs on every outgoing text, caption and
button label, so an icon written both in the code and in a translation collapses
to one (`✈️ ✈️ Buy Telegram Account` → `✈️ Buy Telegram Account`). Different
icons and country flags are left alone.

### Buyer language (`clone_i18n.py`)

A clone buyer picks his language once and **every** screen follows it — dashboard,
servers, stock list, order confirmation, purchase card, code, account, wallet,
history, recharge, each payment screen, alerts, support and referrals. The
catalogue (`clone_i18n.py`) holds the same keys in **en · ru · ar · zh · id**;
a missing key falls back to English, and the parity test refuses a release when
one language is short a line.

### Server 1 vs Server 2

| | Server 1 (Main Server) | Server 2 (Good Quality) |
| --- | --- | --- |
| Stock | the store's own `countries` + `numbers` collections | the public stock API |
| Price | store price **+ the clone owner's profit %** | API price + profit % |
| Delivery | one unused number is claimed atomically (never sold twice) | `getNumber` via the API |
| Login code | read from the account's own session (`777000`) | `getCode` via the API |
| On/off | **follows the main bot live** — the moment the store sets Server 1 to maintenance, every clone shows it OFF, and it comes back the second it is turned ON | always on |

Server 1 never copies anything: a number added in the main bot with `/add` shows up
in every clone instantly, and a clone can never hand out an account the main bot
already sold. When the last number for a country is taken, its stock counter hits
zero and the country disappears from the list.

#### Server 1 money flow

The store price is paid by the **clone owner's main-store wallet**, and only he
can sell:

```
store price  ₹100   →  clone profit 20%  →  buyer sees ₹120
buyer pays   ₹120   from his clone wallet
owner pays   ₹100   from his main store wallet (db.users, the same account)
owner keeps  ₹20    profit — nothing else moves
```

* the **store price is debited first** (atomic `$gte` guard): if the owner's
  main-store wallet is short, the sale is refused — **nobody is charged**, the
  number stays in stock, the owner gets an alert with his current balance, and
  the buyer only sees `❌ Purchase failed — please contact support.`;
* then the buyer's clone wallet is charged, the number is claimed atomically and
  the order is written with `server: "s1"`, `store_price` and `profit`;
* if any later step fails (sold out, wallet race) **both** wallets are restored —
  no silent loss, every sale is logged and alerted.

### Owner panel (`/admin`, sections like the main bot)

| Section | What it does |
| --- | --- |
| 💼 **Business** | bot name, support username, sales + admin log channels, public updates channel |
| 🔑 **API & Stock** | the owner's own Developer API key (`TGAS…`, stored masked) + **📦 Check Stock & Balance**, 🔍 **Test Connection** and 🗑 **Remove Key**; the endpoint is fixed and never shown |
| 💳 **Payments** | FamPay · Binance Pay · OxaPay · Manual UPI |
| 🏷 **Pricing** | **Server 1 profit %** and **Server 2 profit %** (separate), minimum deposit, referral %, gift-code creation |
| ⚙️ **Settings** | maintenance mode, gift codes, test log |
| 👥 **Users** | wallet control — **➕ Add Balance** and **✂️ Cut Balance** (two steps each: user ID → amount) |
| 📊 **Statistics** | live users, orders, sales, recharges, pending deposits, codes |

`➕ Add Balance` credits a user's wallet by hand (a payment received outside the
bot, a goodwill credit, a refund) and `✂️ Cut Balance` charges it — a cut never
goes below zero. Both notify the user in **his** language, write the new balance
to the owner's admin log, and show the owner the exact amount and what is left.

### API & Stock: a key that always saves (`clone_flows.py`)

The section is the owner's only door to stock, so it can never be a dead button:

* **the key is stored first, verified second.** A slow, redirecting or
  Cloudflare-blocked store call used to abort the save ("could not verify …
  the old key was kept"), so changing the key never worked. Now the key is
  written to the owner's settings, then the panel *reports* the result —
  `✅ verified · 💰 ₹balance` or `⚠️ saved, could not reach the store right now`;
* the API client sends a browser user agent and follows redirects
  (`/api/v1` → `/api/v1/`), and an HTTP failure now names the status code
  instead of hiding it;
* **📦 Check Stock & Balance** calls `available_countries` + `get_balance` and
  stores the answer (`api_key_status`, `api_key_balance`, `api_key_stock`), so
  the screen shows *12 countries · 340 numbers · scanned 2 min ago* without
  another call;
* **🔍 Test Connection** re-probes and shows the raw reason in a toast,
  **🗑 Remove Key** clears the key and every cached result in one tap;
* the masked value comes from one place (`clone_pay.field_value`) which no longer
  raises for a non-payment field — a saved key used to crash the whole screen
  with `KeyError: 'api_key'`, which is why the button looked broken.

### Payment QR upload (`cl_payf:`)

Every field button on a provider screen is handled by `cl_payf:{field}`. The QR
fields (`fampay_qr_file_id`, `manual_upi_qr`) open a prompt that accepts a
**photo**: the `file_id` is stored in the owner's own settings and the buyer's
payment screen sends that image. Old key spellings (`manual_upi_qr_file_id`,
`fampay_qr`) are read through one alias table, so nothing already saved is lost.

Pricing: `₹ = provider USD × 1.2 × 100 × (1 + profit%/100)`; API prices are already
marked up, so there the clone only adds `× 100 × (1 + profit%/100)`.

Each server uses **its own** profit: Server 1 → `profit_s1`, Server 2 →
`profit_s2`. A clone that never set them keeps the old single `markup` value, so
upgrading never silently changes an existing bot's prices.

### Public card branding (sales log)

Every public card carries **only this clone's own handles**:

```
• ✈️ @your_clone_bot || @your_updates_channel
```

* the bot handle comes from `getMe` — it is never the main store's handle;
* the updates channel is whatever the owner sets in
  `/admin → 💼 Business → ✈️ Updates Channel`;
* when the owner leaves it empty the card prints **his bot/store name** instead of a
  handle. A private numeric chat id (`-100…`) is never printed.

### Purchase screen, store log & history (`clone_sales.py`)

* the “number purchased” card is the buyer's own screen (code, copy number, back)
  — **no** Buy Now there: the buyer is already inside the shop;
* the **`• Buy Now •`** button sits under the card posted to the owner's **sales
  channel** (the one he sets in `/admin → 💼 Business`), exactly like the main
  bot's sales-log message. It opens **this clone's** own deep link
  (`https://t.me/<clone>?start=starting`), never the store's;
* every clone purchase is also written to the shared `clone_sales` collection and
  the **main bot** posts it to its own sales log: the identical purchase card,
  the whole card inside one `blockquote`, plus a **`🛒 Purchased via Clone Bot`**
  line (no username — the store log never names the clone bot) and the usual
  `• Buy Now •` button. The Server 2 country/price/number come from the clone's
  own API call, so nothing is re-fetched;
* the same documents are merged into the **clone owner's main-bot history**
  (`📑 History → 📂 View Purchase Logs`) next to his own orders, tagged with the
  clone handle. Sorting uses the real `created_at`, so ObjectId and string order
  ids can live in one list;
* the clone never calls the main bot: it only writes the document, and a
  background task in the main bot posts whatever is still unsent (retried on the
  next pass if Telegram hiccups — a sale is never posted twice);
* the owner also gets a **`🆕 New User Started The Bot`** card in his admin log
  for every first-time user, exactly like the main bot.

### 🚀 Social Media Services inside a clone (real purchases)

The catalog is **not a preview** any more — every clone buyer can order, and
every order shows up in his `📑 History` (🚀 Social Media Orders) and in the
owner's **Admin → 📊 Statistics → 🚀 SMM Orders · History**:

```
🚀 Social Media Services → platform → service → quantity → link → ✅ Confirm
```

* `register_smm_handlers()` now takes a clone *scope*: `orders_col` (the clone's
  own `smm_orders`), `settings_col`, `order_meta` (`clone_slot`, `clone_owner`,
  `clone_bot`, `via_clone`), `footer`, `buy_url` and `admin_log_target` /
  `public_log_target`. The store's own call passes nothing, so the main bot is
  byte-for-byte unchanged;
* the buyer's **clone wallet** is charged (`₹ = catalog rate × (1 + SMM profit %)`)
  exactly like the main shop, a failed order never charges, and canceled orders
  are refunded into the same wallet;
* order status is polled by **the clone's own bot** (`clone-smm-<slot>` task), so
  updates and refunds always arrive from the bot the buyer ordered in — the
  store's SMM checker is never involved;
* **logs:** the card goes to the clone owner's **sales channel** and the order
  details to his **admin channel** (Premium footer + `• Buy Now •` carry the
  clone's own handle), then the **main bot** posts its own copy to the store's
  sales log with one extra line — `🛒 Purchased via Clone Bot` — through the same
  `clone_sales` queue used for number sales (nothing is lost while the store bot
  restarts and nothing is posted twice);
* the SMM screens' `💳 Recharge`, `🔙 Back` and `❌ Close` buttons now resolve in a
  clone too (`recharge` → the clone's recharge screen, `back_main` → clone
  dashboard, `delete_msg` → close the card).

### Payments (owner's own accounts)

Every provider screen carries a short **English setup guide**, so the owner needs
no outside help:

* **FamPay** — API key from `fampay.rulebreaker.cc`, own UPI ID, payee name and a
  QR photo; the buyer submits the UTR/transaction id and the bot verifies it
  automatically (one UTR = one credit), exactly like the main bot.
* **Binance Pay** — API key + HMAC secret; the buyer sends the order id.
* **OxaPay** — merchant key only. OxaPay never hands out a wallet address: the bot
  creates an invoice and sends the buyer the **payment link**; he picks a coin
  (USDT, BTC, ETH, TRX, LTC …) on that page and the invoice is re-checked
  automatically.
* **Manual UPI** — no API: the owner gets an Approve / Reject card for every
  request and credits the wallet by hand.

Only configured providers appear in `💳 Recharge`; verified references are stored in
the clone's own `deposits` ledger so **nothing can be credited twice**. The old
UPI Gateway (payment-link / jackdev style) was removed on request — it is gone
from the panel, the recharge screen and the translation catalogue.

### Creation schedule — 20 November

The main bot's `More` menu button reads **`🤖 Create My Own Bot`** before the user
owns a clone and **`🤖 My Clone Bot`** after it (`clone.mybot_menu_label`).

Creating a **new** clone opens on **20 November 2026 (UTC)**:

| When | What a buyer sees | Existing clones |
| --- | --- | --- |
| before 20 Nov | a professional **🚀 Bot Clone — Available Soon** card — launch date, what is included, a `🔔 Notify Me` button and “already created a clone? it keeps running” | **keep running, untouched** |
| from 20 Nov | the normal “send your bot token” flow | unchanged |

The date lives in `clone.CLONE_LAUNCH_DEFAULT` and can be moved without a code
change with `CLONE_LAUNCH_AT=2026-11-20` (also `<code>YYYY-MM-DDTHH:MM</code>`).
Only **creation** is gated — `restore_all()` and every running clone never look at
the schedule, so nothing that already exists can be affected.

### Stop · Disconnect · data

A clone has three controls, on both sides (owner in `More → 🤖 My Clone Bot`, admin
in `Admin Panel → 🤖 Clone Bots → slot`):

| Action | What happens |
| --- | --- |
| ▶️ **Start / Restart** | the bot starts polling its token again |
| ⏸ **Stop** | the bot goes offline, **the token stays saved** — Start brings it back |
| 🚪 **Disconnect** | the bot stops **and the token is removed**, freeing the slot for a new bot |

A user only ever controls **his own** bot; the admin hub can do it for any clone.

All clone data is stored **per owner (his Telegram id)**, not per slot:
`clone_u<owner_id>_users|orders|deposits|settings`. So a stopped bot, a
disconnected bot, or a brand-new bot created later with another token all resolve
to exactly the same users, balances, orders and settings. Disconnect never wipes
anything, and one owner's data can never be read by another owner's bot. (Older
builds used `clone<slot>_*`; those documents are copied into the owner space once
on the next start.)

### API key: no borrowing

A clone **never** uses the main store's API key. Until the owner pastes his own key
in `🔑 API & Stock`, every buyer sees `⚠️ Service Busy — please try again or contact
the admin`, nothing is bought, and the owner gets an alert telling him what to fix.
The store key and the store endpoint are not visible inside a clone at all.

### Restart, crash and management

* On boot every saved clone is started — **silently**: a clone never sends a
  “Bot Restarted” message to its owner (that feature was removed; a restart is
  invisible to buyers and to the owner).
* A dead clone records the reason and only that clone stops — the main bot keeps
  running; shutdown stops all clones gracefully.
* `Admin Panel → 🤖 Clone Bots` lists every clone with its bot username, owner,
  live status and **total users, orders, sales and recharges**, plus the per-slot
  controls above; `📖 How It Works` holds the full step-by-step guide (BotFather →
  token → owner panel), and the default profit for new clones is set there too.

### Modules & env

`clone_core.py` (slots, wallet, pricing, API client) · `clone_pay.py` (gateways +
guides) · `clone_s1.py` (Server 1 — store stock, atomic claim, session codes) ·
`clone_i18n.py` (every buyer screen in en · ru · ar · zh · id) ·
`clone_ui.py` (screens) · `clone_app.py` (`CloneApp`) · `clone_flows.py` (recharge
+ owner panel) · `clone_sales.py` (clone sales → store log + owner history) ·
`clone.py` (admin hub, “My Own Bot”, lifecycle).

Slots can be pre-provisioned from env (`CLONE_SLOTS`, `CLONE_BOT_TOKEN1..3`,
optional `CLONE_OWNER1..3`) — **panel values win**.

## Admin

Use `/admin` for the consolidated dashboard. Existing specialist commands remain available from its sections so all current features continue to work.

### SMM provider setup

1. Open `/smmadmin` in a private chat.
2. Choose **Add Nice Panel** to use `https://nicesmmpanel.com/api/v2`, or **Add Other Panel** for another HTTPS API v2 provider.
3. Enter the provider API key in the bot chat. The key message is deleted after saving; keys are never displayed in panel settings.
4. Set the panel's rate currency (USD or INR). The provider currency is used only for balance checks and reference; customer prices are the INR rate entered manually for each service.
5. Add services one at a time from **Manage Platforms**: choose the category and provider panel, then enter the provider service ID, display name, an optional description, INR rate per 1,000, and minimum/maximum quantity. The description is shown to users in a blockquote on the purchase page and can hold instructions, warnings, or delivery notes; edit or remove it later with **Edit Description**. Telegram, Instagram and YouTube are the only customer-facing SMM platforms.

To sync **cheapestsmmpanels.com**, add it as **Other Panel** with the exact
HTTPS API endpoint and key shown in your provider dashboard. Set the panel's
rate currency, then open **Manage Panels → your panel → Sync Telegram /
Instagram / YouTube**. The storefront groups supported services by the provider's
category within each platform. New items start at provider cost plus 20%; sync
updates category, limits and cost while preserving existing selling prices and
manual services. Only `Default` (link + quantity) services are orderable through
this importer; special order types need their own input and are skipped.

Provider credentials are saved in the bot database and should be protected with the same care as other production secrets.

## Rich-message compatibility

The bot uses `sendRichMessage` and rich edits by default. If Telegram rejects a rich request, it automatically retries through the original classic message path. Button colors are intentionally disabled; buttons use Premium custom-emoji icons where a matching bundled emoji ID exists.

### Buy OTPs (All Apps)

The main menu now includes **Buy OTPs (All Apps)** above Social Media Services.
It loads services and operator-specific countries from TemporaSMS **once** and
reuses them: catalog reads (`getServices`, `getCountries`, `getOperators`) are
cached in memory *and* in the MongoDB `otp_catalog` collection for one hour
(`CATALOG_TTL`), warmed at startup, and reused after a restart — so browsing
apps, lines, countries, pages and search results makes **zero** provider calls.
Only pricing and allocation stay live. It promotes
Telegram/Instagram/Facebook/WhatsApp/Google/TikTok and paginates the complete
catalog. Every `getServices` call (storefront, admin catalog refresh and the
popular-app picker) passes a numeric operator resolved from the live
`getOperators` response and intersected with the admin-enabled operators;
TemporaSMS returns `BAD_OPERATOR` when that parameter is missing. Non-numeric or
unavailable operator payloads fail closed instead of sending an invalid request.
Prices and stock are fetched live before a two-minute purchase confirmation and
validated live again at the moment of purchase.

**Catalog navigation** (apps and countries) works like the Server 2 / Server 3
lists: **20 items per page laid out as a two-column grid — 10 down the left, 10
down the right** (`PER_PAGE` / `GRID_COLUMNS`), numbered page buttons (`1`, `2`,
… with `• n •` marking the current page as a dead button) plus ⬅️/➡️ step
buttons, windowed to the first page, a window around the current page and the
last page for very long catalogs. A **🔍 Search** button on both catalog screens asks for the next
message and filters server-side on the casefolded name *or* code (country lists
also match their numeric code, so `22` or `+22` finds India). Queries are
capped at 80 characters, the active query is echoed as `Search: <query>` and
survives page changes, a no-match screen offers a retry and a clear-search
button, and the search prompt belongs to the user who tapped it — another
user's message never continues that session.

**Lines: automatic routing + numeric operators.** After choosing an app the
buyer picks a line. `operator` is a *numeric direct route* only, so the four
documented automatic selection values are offered first and are sent as
`type=` — never together with `operator`:

- **🤖 Smart** (`type=smart`) — eligible operators for this exact app and
  country, picked from live and historical delivery evidence.
- **⚡ Auto** (`type=auto`) — lowest final price first, moving to the next
  operator if one is unavailable.
- **💰 Cheap** (`type=cheap`) — only the single lowest-priced eligible operator.
- **🏆 Best** (`type=best`) — highest success-rate operator first, then the next
  if unavailable.

Each is explained on the line screen before the buyer chooses; the numeric
buttons below them (1, 2, 3, 4, 7, 8, 9, 10) stay direct routes. Automatic
lines read the shared country list (`getCountries` without `operator=`), fall
back to the numeric catalog operator if a deployment rejects that, and are
stored on the order as `route` / `route_type` with `operator` left empty; the
buyer-facing screens and the admin order detail name the line
(`Line: ⚡ Auto` vs `Line: Operator 3`). Admins can switch any line — automatic
type or numeric operator — on/off from `/otpadmin → ⚙️ Settings → 📡 Lines`,
which applies to new purchases immediately and invalidates outstanding quotes.

**Operator-specific service codes.** A code from `getServices` is not routable
on every line: `getPricesV3` can answer `BAD_SERVICE` (or `BAD_OPERATOR` /
`BAD_COUNTRY` / `BAD_TYPE`) for a code that works elsewhere — for example
WhatsApp `tss` on operator 9. The storefront never shows that raw token to a
buyer. Instead it probes every other enabled line — automatic types and numeric
operators — in parallel (`asyncio.gather` over live `getPricesV3` calls), keeps
only the lines that return positive stock through `price_options`, and offers
them as buttons (automatic types price identically in most deployments, so only
the first of each distinct price/stock is offered instead of four duplicates).
Probe results, including rejections, are remembered per app+country for
`ROUTE_PROBE_TTL` so a known-dead combination is not re-probed on every tap.
Tapping a line re-prices live and shows the normal **Confirm OTP Purchase**
quote (still `retail_price` + a `settings_version` stamp, so a markup or line
change invalidates it). When no other line has stock the buyer gets a plain
message — “\<App\> is not available on \<Line\> for \<Country\>. Try another
app, operator or country.” — and **no order is created and no wallet debit
happens**. Every probe uses the shared client, so each raw provider body still
reaches the admin log (never the API key), and `/otpadmin → 🛠 Provider Tools`
explains these routing codes.

**maxPrice and buy-time validation.** Because the catalog is cached, the buy
step is the only live check — and it runs *before* any money moves:
`getPricesV3` is called once more for the exact selection, and the purchase is
refused with a plain message (no order, no debit, no `getNumber`) when the line
is no longer routable, when stock is gone, or when the provider price rose above
the quote — the buyer is told the new ₹ price and asked to confirm it. A price
that stayed equal or dropped still buys at the confirmed price. Every allocation
then sends **`maxPrice` = the quoted provider cost** (`operator=` for a numeric
route *or* `type=` for automatic routing, plus `providerIds` when the live quote
returned them), so the provider can never cut more than the buyer paid for; the
live cost at buy time is stored as `live_cost` next to `cost` and both are shown
on the admin order detail screen.

Configure the TemporaSMS API key from **`/otpadmin`** (or **Admin → 📲 OTP
Services → 🔑 API Key**) in a private chat: the key message is deleted, the key
is validated with `getBalance` before saving when possible, and only a masked
form is ever displayed. The database key takes priority over the
`TEMPORASMS_API_KEY` environment variable (which remains as a fallback, and is
still read directly by the separate Server 3 catalog module) and applies
without a restart. Like the SMM provider keys, it is stored in MongoDB and is
**not encrypted at rest by the bot** — protect database access accordingly.
`OTP_MARKUP_PERCENT` defaults to **0** (no profit markup) and can likewise be
overridden at runtime from `/otpadmin`; changing price/availability settings
invalidates outstanding quotes so buyers always re-confirm the current price.
Pricing assumes the provider account returns **USD** prices and converts at
the project's fixed ₹100/USD; verify the account currency and set a margin
before launch. Existing wallet balances are used; no new payment gateway is
required.

The OTP admin panel also provides: service ON/OFF, per-line switches (the
automatic routing types `smart` / `auto` / `cheap` / `best` and the numeric
operators 1, 2, 3, 4, 7, 8, 9, 10), popular-app ordering and per-app
visibility, provider tools (connection test / key validation, balance,
catalog-cache refresh — which drops both the memory and the MongoDB catalog
copy and refetches immediately, as does an API-key change), and a paginated
orders dashboard (waiting / completed /
cancelled-refunded / unpaid / allocating / review). Switching the service or
a line off blocks only *new* purchases — existing orders can still be
checked, cancelled and refunded. Every mutating admin action is recorded in
`otp_admin_audit` without secrets; phone numbers and OTPs appear only on the
admin-only order detail screen, never in lists, logs or audit records.

Orders live in MongoDB `otp_orders`, navigation/quotes in `otp_views` (24-hour
TTL), the cached catalog in `otp_catalog` (24-hour TTL index, one hour of
freshness), and idempotent debit/refund markers in the user document. A persistent
background checker resumes waiting orders after restarts, checks approximately
every 30 seconds (longer with many active orders), and requests cancellation after
20 minutes. Refunds require provider cancellation confirmation. OTPs are private,
not sent to public sales channels. My OTP Orders allows manual checking/cancelling
and paginated history.

**Operational safety:** Do not retry ambiguous allocations automatically. Orders
in `allocating` or `review` appear under **/otpadmin → OTP Orders → Review** for
reconciliation: either attach the provider activation (verified via `getStatus`
before anything changes) or, after confirming in the provider account that no
paid activation exists, issue a manual refund — it requires a written reason and
an explicit confirmation, and is recorded in the audit trail. A provider timeout
can mean a number was allocated even without a response. Do not manually refund
before confirming that no paid activation remains.
Wallet debits/refunds use a single-document idempotent ledger (`otp_debits` /
`otp_refunds` markers written in the same atomic user-document update as the
balance change), which is crash-safe on any MongoDB deployment — including
standalone instances without multi-document transaction support — and makes
repeated clicks, retries and restarts safe. This is deliberately not a
multi-document transaction system. Run one bot polling worker. At high volume,
migrate ledger markers to a transactional ledger and use distributed polling locks.

**Production hardenings (Oct 2026):** `getCountries` for automatic routes now uses the numeric catalog operator's list first (fully cached) and only falls back to the bare variant as an explicit last resort; a negative cache (memory + MongoDB-optional, cleared by `clear_cache()`) prevents re-trying a deployment-rejected variant per screen, and `warm_catalog()` never warms a known-unsupported variant. `price_options` now zips `price`/`count` lists index-wise, handles price-keyed stock maps (`{"0.1342":0, "12.7615":3}`), per-provider `providerIds`, and scalar prices; when stock cannot be attributed to a tier it conservatively quotes the **highest** candidate with stock (never the cheapest) — over-quoting slightly is acceptable, under-capping is not. `maxPrice` is always sent, stringified with full precision (no rounding down), and `providerIds` is only pinned when its price equals the quoted cost. `WRONG_MAX_PRICE:12.7615` / `BAD_MAX_PRICE` are parsed explicitly: the order is refunded **exactly once** via the idempotent ledger, the buyer sees the real price as a fresh confirmation (“Provider price is ₹X now — confirm to buy”), and a short-lived price correction (`PRICE_CORRECTION_TTL` 10 min) for that `(service, country, route[, providerIds])` makes the next quote use the corrected cost with zero extra failed allocations; a single automatic retry is allowed only when the reported price ≤ quoted cost (reuse same order/debit, no double charge). The admin log tags every provider call with its purpose (`catalog`, `line probe`, `quote`, `buy validation`, `allocation`, `status refresh`) and collapses a line-probe sweep into one summary card (`🔎 Line probe · esb / country 96 → Operator 3: BAD_SERVICE · …`) with the full raw bodies attached as a single `.txt`; expected routing rejections are shown as `ℹ️ expected` vs `⚠️ failed`, and `_PROVIDER_FAILURES` documents `WRONG_MAX_PRICE`/`BAD_MAX_PRICE` with cost vs live vs reported on the order detail.

### Admin Analytics — Premium Report

`/sales` & `/stats` now render a premium, detailed report via `build_admin_analytics_report()` + `summarize_analytics()`:

- **Visual:** `<h2>` title with premium header, one `<blockquote>` per section with emoji header, `•` bullets, `<b>` labels, `<code>` values, `₹` with `:,`-grouped 2-decimal amounts, counts `:,`-grouped, trend arrows (📈/📉/➖) and status dots (🟢/⚪/🔴). Follows `rich_messages` conventions; `premium_button` strips emoji from button labels only — message text keeps emoji. All user-visible values are `escape()`d.
- **Sections (each degrades to `—`/`0` and the whole report never raises):**
  1. 📈 **Overview / snapshot window** — generated at UTC **and** IST, day/week boundaries, total revenue across all verticals (accounts + SMM + OTP) with today/week split and share %.
  2. 👥 **User Growth** — total, today, week, yesterday/last-week with % delta, active buyers (≥1 paid order) and conversion %, top-up users.
  3. 💰 **Wallet (INR)** — deposits total/today/week, withdrawals paid total/today/week, pending recharges/withdrawals, net flow, avg deposit.
  4. 🛒 **Account Sales** — orders + revenue total/today/week, avg order value, refund/cancel counts, **top 3 countries**, stock counters.
  5. 📱 **SMM** — orders, open, gross/net/refunded, today/week net, avg order value, top category/service.
  6. 📲 **OTP (TemporaSMS)** — from `otp_orders`: orders + revenue total/today/week, provider cost (`cost`) vs `live_cost` vs retail `price` → **gross margin ₹ and %**, refunded/cancelled counts, statuses needing attention (`waiting`, `allocating`, `review`, `refunding`, `unpaid`), top app/country/line (`route`/`route_type`/`operator` → `Line: ⚡ Auto`), catalog-cache age + enabled lines.
  7. ⚠️ **Attention / alerts** — only when non-empty: OTP `review`/`allocating` older than 10 m, stale SMM cycle, last SMM error, price mismatches from `WRONG_MAX_PRICE` corrections, low/zero provider balance, catalog older than TTL, refund backlog.
  8. 🤖 **Bot & Provider Health** — process + uptime, Telegram API reachability, SMM monitor + last cycle, OTP worker + last catalog warm/refresh, DB collection counts. Best-effort and fast: no new paid/slow provider calls (balance only if cached, otherwise `not checked`).
  9. Footer: `Generated <UTC> · <IST> · window: today/week (UTC)` + legend for symbols.

Metrics are computed in `admin_analytics.summarize_analytics()` (keyword-only, backwards compatible; existing tests still call it) with optional `otp_orders=`, `otp_catalog=`, `otp_settings=` etc., all amount parsing via `safe_amount()`/`utc_naive()`. Formatting stays in `bot.py` (or a small helper) so it is unit-testable. Empty collections are handled gracefully.

The provider's expanded API reference and a funded account were not available
for a live end-to-end transaction during implementation. Before production,
verify actual `getServices`, `getCountries`, `getPricesV3` response shapes,
`getStatus` / `setStatus(status=8)` semantics, cancellation timing and currency
with a low-cost controlled activation. Unknown price shapes/absent stock fail
closed rather than charging guessed prices.

### USDT automatic deposits (Prime Pay Static Crypto)

**Only one thing is required: the `pws_…` API key.** The webhook is an optional
speed-up, not a gate — a missing secret, a missing `PORT` or a worker-only
deployment no longer hides the USDT screen (that combination used to answer
“USDT deposits are currently unavailable” to every buyer).

1. In Prime Wallet, create a **Static Crypto** merchant account and link your
   settlement wallet.
2. In the bot's private chat open **Admin → Payment Settings** (or
   `/paymentsettings`) and set **Prime Pay API Key** (`pws_…`). The panel shows
   the key masked, the secret, the **exact webhook URL to register** and the
   current credit mode. `PRIME_PAY_API_KEY` / `PRIME_PAY_WEBHOOK_SECRET` remain
   optional environment fallbacks. Keep the same merchant account when rotating
   keys: saved addresses are tied to that account.
3. Open **Recharge → 🪙 Crypto & USDT (Auto) → 💵 USDT — Direct Network (Auto) →
   BEP20 / Polygon**. The first selection provisions and saves one permanent
   address per Telegram user; the network must be advertised for USDT by Prime
   Pay before the bot shows payment instructions.
4. **Crediting happens in three independent ways**, so a deposit is never lost:
   * **webhook** — run the bot as a web service with `PORT` (or set
     `PUBLIC_URL` / `RENDER_EXTERNAL_URL`), register
     `https://YOUR-HOST/webhooks/prime-pay` plus the signing secret in Prime
     Wallet, and the balance arrives seconds after confirmation;
   * **background poll** — every ~4 minutes the bot fetches the deposits of up
     to 20 saved addresses (its own `last_auto_check` throttle) and credits
     them, so a buyer does not have to do anything;
   * **✅ Check Payment** — the buyer's manual button (one check per 30 s).

Every path funnels into the same ledger entry (`prime_pay:<deposit id>`), so the
same deposit can never be credited twice — the unique `_id` is the guard. On a
standalone MongoDB (no replica set) transactions are rejected; the credit then
runs without a session and the unique ledger entry still makes it exactly-once.
Successful credits appear in Deposit History and the buyer/admins get a card.
Below-minimum transfers wait until the provider releases them. The USDT switch
stops new address access, not settlement of transfers sent to previously issued
addresses. Legacy Cwallet TXID buttons still complete prior deposits. This mode
is main-bot only; other payment methods are unchanged.

#### Clone SMM (real purchases + history)

Clone buyers browse the main store's live SMM platforms, categories and service
descriptions and **really buy**: the wallet of that clone is charged (store price
+ the owner's **SMM Profit** from **Admin → Pricing**), the order lands in the
clone's own `clone_u<owner>_smm_orders` collection, the clone's own bot polls the
status, the clone's sales/admin channels get the card first, and the **store**
log then gets its copy with `🛒 Purchased via Clone Bot`. The store shelf, stock
and provider keys are untouched — a clone never shares the store's panel key.

**History:** `📑 History` in a clone shows the buyer's numbers, deposits and a
new `🚀 Social Media Orders` button (same list as the SMM center, with a 🔄 status
refresh); the history card also prints the SMM order count and total spend. The
owner gets a paginated **Admin → 📊 Statistics → 🚀 SMM Orders · History** screen
with every order, its buyer, price and status, plus lifetime revenue.
