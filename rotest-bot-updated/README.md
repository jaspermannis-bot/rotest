# RoTest Testing Bot

A Discord bot for the RoTest project that takes Volunteer, Paid, and VIP game-testing requests through a step-by-step slash-command wizard, opens staff tickets, lists active and upcoming tests, tracks participants, and keeps an accurate pending/paid Robux ledger.

Built with Python 3.11+, [discord.py](https://github.com/Rapptz/discord.py) 2.x (slash commands, Views, buttons, and modals), and SQLite via [aiosqlite](https://github.com/omnilib/aiosqlite).

## Features

- **Request a Test** wizard: Volunteer (always free), Paid, or VIP, with Back / Edit, validation, a full summary, and confirmation before anything is created.
- Paid rules: 5–20 testers, minimum 100 Robux per tester, Instant Testing +500 Robux, Moderator List Creation +500 Robux (Paid only).
- Scheduling up to 2 days ahead, starts at least 1 hour from now, duration or end time required. Paid tests always have a start and an end.
- Ticket channel created only after the host confirms the summary.
- Volunteer and Paid announcements go to separate channels. VIP Tests (formerly Private Tests) add a **1,000 Robux** host fee, take 3–10 testers at **750+ Robux** each, are announced only in a role-locked VIP channel, and can be joined only by members with the configurable **Experienced Tester** role.
- Active and Upcoming lists edit **one message per test** (no duplicate posts). A background loop moves tests from Upcoming → Active at start time, and Active → Ended at the deadline.
- Join / leave via buttons or `/test-join` / `/test-leave`.
- `/test-edit` for the host or staff, with an audit log and participant notifications for deadline, requirements, prize, or capacity changes.
- `/test-approve`, `/test-complete`, `/test-cancel`.
- `/profile` with verified completion counts and Robux totals (pending vs paid).
- **Active Tester** role granted exactly once when a user first reaches 5 completed tests (name and threshold are configurable). Joining an unfinished test does not count.
- Weekly payouts: `/payout-list [week]` (embed + CSV of pending rewards) and `/mark-paid-batch` to flip that week's pending rewards to paid, with an audit log. `/mark-paid` remains for a single reward. Partial payments are off by default.
- Unique IDs (`RT-0001`, `RW-0001`, `PAY-0001`) and unique database constraints against duplicate participants, completions, rewards, and payments.

## Time zones (important)

Viewers never pick a time zone. Every posted start and end time uses Discord timestamps (`<t:unix:F>` and `<t:unix:R>`), so each person sees that instant in **their own** local time.

Only the *requester's typed input* needs a zone. The default is **IST** (`Asia/Kolkata`, configurable as `settings.default_timezone`). In the booking wizard, the requester may optionally choose a different IANA zone for the times they type in that request. There is no `/set-timezone` command and no one is required to set a zone before using the bot.

## Setup

### 1. Create the Discord application

1. Open the [Discord Developer Portal](https://discord.com/developers/applications) and create an application.
2. Add a Bot user and copy the token. Put it in `.env` as `DISCORD_TOKEN`. Never commit this value.
3. Under **Privileged Gateway Intents**, enable **Server Members Intent** (used to assign the Active Tester role).
4. Invite the bot with **both** scopes below and the permissions integer (or the listed permission names).

### 2. Invite URL

Scopes (required):

- `bot`
- `applications.commands`

Recommended permissions (bitfield `268561488`):

- Manage Channels (ticket channels)
- Manage Roles (Active Tester)
- View Channels
- Send Messages
- Manage Messages (clean up stale listings if a message is moved)
- Embed Links
- Attach Files
- Read Message History
- Add Reactions

Replace `CLIENT_ID`:

```
https://discord.com/api/oauth2/authorize?client_id=CLIENT_ID&permissions=268561488&scope=bot%20applications.commands
```

The bot's **Active Tester** role must sit **below** the bot's highest role or Discord will refuse the assignment. The award is still recorded in the database if the Discord grant fails, and the bot retries it.

### 3. Install and configure

```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then set DISCORD_TOKEN
```

Edit `config.yaml` (or an untracked `config.local.yaml` overlay) when you have server IDs. You can leave IDs blank; the bot starts and logs a warning for each unset value. Then:

```bash
python bot.py
```

On first start the bot syncs slash commands to `guild_id` (fast) or globally if `guild_id` is left at `0`.


### 4. Hosting on Render

This repo includes a [Render](https://render.com) Blueprint (`render.yaml`). Do **not** put the Discord token in the repo. Create the Render service from this Blueprint, then set `DISCORD_TOKEN` in the Render dashboard (it is marked `sync: false`).

1. Push this repository to GitHub (already done if you are using `MZUBAAJA/rotest-testing-bot`).
2. In Render: **New → Blueprint**, connect the repo, and apply `render.yaml`.
3. Set the `DISCORD_TOKEN` environment variable in the dashboard. Optionally set `GUILD_ID` and `DATABASE_PATH` (the Blueprint defaults `DATABASE_PATH` to `/var/data/rotest.db` on the persistent disk).
4. The process is a **web service** so Render can bind `$PORT`. A tiny HTTP endpoint serves `GET /health`, `GET /healthz`, and `GET /` with `200 ok` alongside the Discord bot.
5. After deploy, confirm the logs show a successful Discord login and a command-tree sync.

**Persistent data:** SQLite lives in a single file. The Blueprint attaches a 1 GB disk at `/var/data` and points `DATABASE_PATH` there. Persistent disks require a **paid** Render instance (the Blueprint uses the `starter` plan).

**Free-tier caveats:** A Render free web service sleeps after idle HTTP traffic and uses an **ephemeral** filesystem. If you deploy on free, remove the `disk` and `plan` entries from `render.yaml` first. The bot will go offline while asleep, and `rotest.db` will be wiped on every restart. For anything real, use a paid instance plus the disk, or move storage to a hosted Postgres (for example [Supabase](https://supabase.com)) later. This repo does not include a Postgres backend yet, and no accounts are created for you.

### 5. Values the owner must provide

| Value | Where | Notes |
| --- | --- | --- |
| Bot token | `.env` → `DISCORD_TOKEN` | Required. Never commit `.env`. |
| Guild / server ID | `config.yaml` or `config.local.yaml` → `guild_id` | Used for instant command sync. May be left blank; the bot warns and syncs globally. |
| Volunteer announcement channel ID | `channels.volunteer` | Volunteer Tests are posted here after approval. |
| Paid announcement channel ID | `channels.paid` | Paid Tests are posted here after approval. |
| Active Tests channel ID | `channels.active` | One edited message per live/ended test. |
| Upcoming Tests channel ID | `channels.upcoming` | One edited message per scheduled test. |
| Tickets category ID | `channels.tickets_category` | New ticket channels are created under this category. |
| Staff role IDs | `roles.staff` | Approve, mark paid, and (with the host) edit / complete / cancel. Administrators are also treated as staff. |
| Active Tester role | Server role + `roles.active_tester` | Create a role in Discord whose name matches this setting (default `Active Tester`). |
| Experienced Tester role | Server role + `roles.experienced_tester` | Required to join VIP Tests (default name `Experienced Tester`). |
| VIP Tests channel ID | `channels.vip` (legacy `channels.private`) | Optional. If blank and `vip_test.auto_create_channel` is true, the bot can create a role-locked `#vip-tests` channel when a VIP Test is first announced. |
| Admin / request log channel ID | `channels.logs` / `channels.request_logs` | Ticket open/accept/decline/close and deposit confirmations, plus other staff actions. |
| Live Test Board | `channels.board` | One edited message listing open tests (list of active tests). |
| Request Tests | `channels.request` | Parent for private request and deposit tickets (thread or category). |
| Spotlight | `channels.spotlight` | Monthly **Top 5 Testers of the Month** (previous calendar month, IST). Posted once on `spotlight.day` at `spotlight.time` (default 1st 10:00 IST). |

Optional environment overrides: `GUILD_ID`, `DATABASE_PATH`.

## Configuration defaults and TODOs

These are already set to the values in the requirements and can be changed in `config.yaml` without code changes:

- Paid prices: min testers 5, max 20, min payment 100, instant fee 500, mod-list fee 500.
- **VIP Tests** (renamed from Private; `vip_test.*`): 3–10 testers, **750 Robux** minimum reward per tester, instant +500, mod-list +500, plus a **1,000 Robux** VIP host fee (`vip_test.type_fee`). Default visibility is `announce_vip_channel`. Back-compat: old `private_test:` / `channels.private` config keys, `announce_private_channel`, and existing `private` rows in the database still load (rows are migrated to `vip` on startup).
- **Reward options** (`reward_options`): the wizard's reward step shows a select of 100…2000 (22 presets) plus a **Custom amount** modal; VIP only shows options ≥ 750. Every amount is validated against the type's minimum (Paid 100, VIP 750) with a clear error. They are never posted in the public Volunteer, Paid, Active, or Upcoming channels.
- `settings.auto_approve` defaults to `false`. Staff must run `/test-approve` before a test is announced or listed. Set to `true` to announce immediately after confirmation.
- **No partial payouts.** `/mark-paid` and `/mark-paid-batch` always pay a reward's full pending amount at once (the old `allow_partial_payments` setting was removed).
- **Payments / dev wallet:** devs pay through the Roblox group fund. Staff make a gamepass and send its link in the dev's ticket manually, then record the payment with `/deposit-confirm`. `/test-approve` reserves the test's total from the dev's balance (refuses if short). On `/test-complete`, unused tester budget returns to the balance; on `/test-cancel` the whole reservation returns. Balance is reusable on future tests only — there are no withdrawals. `/balance` shows it.
- **Fees** (`fees.*`): 10% of tester earnings with the Active Tester role (`roles.active_tester_id`), 20% otherwise, taken from the tester's payout. Devs pay no hosting fee (`dev_hosting_fee: 0`). Rewards store gross, fee, and net.
- **Roles:** Staff `1577302122721185943` (accept/decline), Active Tester `1577302551357821068`, Experienced Tester `1577302477559304284` (manual), Blacklisted `1577310051826143416`.
- **Blacklist** (`blacklist.*`): 30 days; only members whose top role is above Staff (or admins) can give/lift it. Blacklisted members cannot join Paid/VIP Tests but can join Volunteer Tests; each completed Volunteer Test removes 1 day. Expiry is stored in SQLite and a background loop (`settings.moderation_loop_seconds`) removes the role, so it survives restarts.
- **Volunteer Tests** (`volunteer.*`): at most 3 counted bugs per tester (`/bug-add`); the test auto-locks 24h after start (stored as `lock_unix`, enforced by the loop and on join/bug-add).
- **Instant Test fee:** 500 Robux for Paid Tests (`prices.instant_fee`, `services.instant_test`). **Free inside VIP** (`vip_test.instant_fee: 0`), since the host pays the 1,000 VIP fee. VIP hosts may choose Instant (free) or a scheduled start; the +500 mod-list add-on is unchanged.
- **DM notifications** (`notifications.*`, templates with placeholders, blank = built-in default): Active Tester granted + `active_reminder_count` reminders every `active_reminder_interval_days`; paid (amount, test, fee); blacklisted (reason, expiry); blacklist lifted/expired; request accepted/declined (to the dev); scheduled test starting soon (joined testers, `starting_soon_minutes` before start). Scheduled DMs are stored in SQLite with a unique key, so they survive restarts and never send twice. Closed DMs fail silently and are logged/audited as `dm_failed`. A welcome-on-join DM (Bloxlink verify, dev vs tester steps, Active Tester info, support) is a stub, off by default (`welcome_enabled: false`); fill `welcome_channels`.
- **UI panels** (`/panel`): Paid Services (red price buttons + View Sample), Instant Test (500, Select), Scheduled Test (slot Select + green Confirm, slots from `schedule_slots`), Scheduled Close (end-time dropdown). `/request-form` opens the request form (Looking For, Reward Amount, Reward Cap, Reward Requirements, Tester Limit, Type of Request, Mobile/Console/PC, Group Access toggle, Support/Back/Next) and hands off to the scheduling steps of the wizard. `/checkout` shows the funding wallet (Reward / Fees / Deposit, Refresh, Deposit Funds link, Submit). Emoji IDs are placeholders under `emojis:`; fill them from `/list-emojis`.
- `settings.completions_for_active_tester` defaults to 5.
- `settings.wizard_timeout_seconds` defaults to 600.
- `settings.default_timezone` defaults to `Asia/Kolkata` (IST) and is only used to interpret times the requester types, and to bound payout weeks (Monday 00:00 IST).

No live Discord run is required to develop or test the core rules. `pytest` covers pricing, scheduling, the ledger, role-award-once logic, and a token-free command-tree import check.

## Commands

| Command | Who | What it does |
| --- | --- | --- |
| `/test-request` | Above Staff | Starts the request wizard. Developers can use the public request button. |
| `/profile [user]` | Self; staff may view others | History, completions, pending and paid Robux. |
| `/test-join` / `/test-leave` | Testers | Join or leave an upcoming/active test (also available as buttons). |
| `/test-info` | Above Staff | Show a test. VIP ticket-only tests stay hidden except to the host, staff, or the ticket channel. |
| `/test-approve` | Staff | Announce and list a pending test. |
| `/test-edit` | Host or staff | Update requirements, looking for, game link, prize, deadline, or capacity. |
| `/test-complete` | Host or staff | Close a test, record completions, create pending rewards, maybe award Active Tester. |
| `/test-cancel` | Host or staff | Cancel and remove listings. Participants are notified. |
| `/payout-list [week]` | Staff | Embed + CSV of pending rewards for a payout week (default: current week, IST). |
| `/mark-paid-batch [week] [user]` | Staff | Flip that week's pending rewards (or selected users) from Pending to Paid, with an audit log. |
| `/mark-paid` | Staff | Pay one pending reward in full (no partial amounts). |
| `/test-decline` | Staff | Decline a pending request (notifies the ticket). |
| `/balance [user]` | Dev (staff may view others) | Funding-wallet balance; reusable, not withdrawable. |
| `/deposit-confirm` | Staff | Record a dev's verified group-fund/gamepass payment. |
| `/deposit-ticket` | Anyone | Open a private deposit ticket (staff paste the gamepass link, then `/deposit-confirm`). |
| `/checkout test_id` | Host or staff | Funding-wallet checkout panel. |
| `/panel kind` | Staff | Post Request / Paid Services / Instant / Scheduled / Scheduled Close panels. |
| `/request-form` | Anyone | Collage-style request form. |
| `/blacklist add/remove/status` | Above Staff (status: anyone) | 30-day blacklist with auto-expiry. |
| `/bug-add` | Host or staff | Count bugs (Volunteer: max 3 per tester, locked after 24h). |
| `/leaderboard board` | Anyone | Most Robux earned, most games tested, longest streak, most paid out (devs). |
| `/resume [user]` | Anyone | "Tester Résumé" card (Attributed tests · Paid · Voluntary) + downloadable `.md` (game, host, type, date, earnings). Also a **Resume** button on `/profile`. |
| `/list-emojis` | Anyone | Server emojis with `<:name:id>` strings for `config.yaml`. |

## Data

SQLite is created at `rotest.db` (or `DATABASE_PATH`). The file is gitignored. Restarting the bot does not lose tests, participants, profiles, rewards, or audit logs.

## Tests

```bash
pip install -r requirements.txt
pytest -q
```

## License

Private repository. All rights reserved by the owner.

### Requests, reports, and rewards

- Set `payments.group_url` to your Roblox community URL to enable the Roblox Group button. Set `roles.trial_staff_id` if the server uses a different name for Trial Staff. `roles.staff_id` is the slash-command cutoff.
- Run `/panel kind:request` as a member above Staff to post the public **Request a Test** button. Profile, balance, and leaderboard stay public. The remaining slash commands stay visible and check the Staff cutoff when run.
- The bot needs Manage Channels, Manage Roles, Create Public Threads, Manage Threads, Send Messages in Threads, and Read Message History in the testing channels. Request staff roles need to be mentionable or the bot needs permission to mention them. Discord administrators retain their built-in permission bypass.
- Each announcement links to its own discussion thread. A dedicated parent channel lets the bot apply a posting cutoff to each test independently. Paid and VIP tests allow an hour after closing for summaries. Volunteer test discussions close after 24 hours by default.
- Testers submit full reports in private tickets shared with the developer and staff. The Live Test Board counts recorded participants, including testers who open report tickets. After the summary window, the developer or staff can use **Create List** to enter eligible testers and see gross rewards, deductions, and net rewards in the thread.
