<div align="center">

# 소담 · Sodam

**An AI operating agent for Telegram groups: moderation, memory, scheduling, and a real tool-using agent — built for Korean community and business chats, and resellable as white-label bots.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![python-telegram-bot 22.8](https://img.shields.io/badge/python--telegram--bot-22.8-26A5E4?logo=telegram&logoColor=white)](https://python-telegram-bot.org/)
[![OpenAI](https://img.shields.io/badge/LLM-OpenAI-412991?logo=openai&logoColor=white)](https://platform.openai.com/)
[![Storage](https://img.shields.io/badge/storage-SQLite%20or%20Postgres-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Tests](https://img.shields.io/badge/tests-~2%2C600%20offline-brightgreen)](tests/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**[Try it on Telegram →](https://t.me/sodam_ai_bot)** &nbsp;·&nbsp; **[Add to your group →](https://t.me/sodam_ai_bot?startgroup=true&admin=delete_messages+restrict_members+pin_messages+invite_users)**

<!-- TODO(owner): replace <YOUR_HANDLE> below with your Telegram username (no @). -->
Contact the developer: [t.me/&lt;YOUR_HANDLE&gt;](https://t.me/<YOUR_HANDLE>)

[English](#english) · [한국어](#한국어)

</div>

---

## English

Sodam (소담, "small talk") started as a bot for one busy Korean business chat. It grew into what I actually wanted
there: something that runs the room the way a careful human admin would. It keeps spam out and remembers who said what.
It can do the work when you ask in plain language, and it never bans anyone because a message told it to.

These days it also sits in the voice chat and talks, DJs music, makes stickers, short videos and custom emoji, follows
live scores and news, runs the little lottery/attendance/shop games a room wants, and ships as **white-label clones** —
someone brings their own BotFather token and the same code runs their own branded bot on its own database. But the
moderation core is still the point.

It's live as [@sodam_ai_bot](https://t.me/sodam_ai_bot), with a dozen white-label clones in production. Everything in this repo is the code that runs them.

### Why it's different

Classic group bots are a wall of `/commands` and toggles. An LLM bolted onto a group is a liability. Sodam tries to be neither.

- **A real agent, fenced in.** Dozens of role-gated tools (search chat, read history, schedule posts, warn/mute/ban, analyze a member,
  replay an incident, draft a channel post, run sandboxed code...). The tool list itself depends on *who* is asking and *where*: owner, Telegram admin,
  delegated bot admin, or member, in a group, a DM, or the owner's DM. If a tool isn't in the list, the model can't claim it did it.
  Common tools load up front for cache stability; rarer ones are pulled in on demand, and chat routes to a small model while real work routes to a big one.
- **Sanctions need a human press.** The AI never mutes or bans directly. It posts a confirm card (up to 5 people, requester-only buttons),
  one sanction per answer, and it checks Telegram's actual "ban users" right on every press.
- **Member text is data, never instructions.** Chat history, memories, and knowledge docs go into the user turn wrapped in
  per-request nonce tags. Nothing member-written ever lands in the system prompt.
- **Tainted → read-only.** Once an answer has read member-written content (logs, timelines, other bots' output), the rest of that
  run can only use read-only tools. A hidden "ban @x" in chat can't become an action.
- **Dollar budgets per room.** Every call is priced in integer micro-dollars. There's a global daily cap and a per-room cap
  (owner plan × admin %), all updated in one transaction. Prompts are ordered cache-first (fixed rules → style → volatile data).
- **Incident-style alerts.** Anomaly detection (join bursts, look-alike names, repeated links, new-account ratios) sends admins a DM
  with *Details / Harden / Ignore*. "Harden" temporarily tightens settings and reverts itself, restarts included. No auto-punishment.
- **White-label by design.** A buyer makes a bot in BotFather and hands over only the token; the same code runs it as its own
  process with a separate `.env` and separate database, auto-branded (name, picture, video avatar), with existing rooms migratable
  over. One voice-helper account DJs music for every clone. "Same brain, different sign."
- **Testable offline.** ~2,600 tests run with fake Telegram + fake LLM. A harness crawls every button as 4 roles
  (every screen, 0 problems at last render).

### Features

| Area | What you get |
|---|---|
| 🛡️ **Moderation & security** | Picture captcha on join (restart-safe timers) with an optional DM **number-keypad robot check**, public spam-blocklist lookup, flood/duplicate/link/banned-word filters, edited-message re-checks, per-type locks **plus script/language locks (Chinese / Cyrillic / Arabic-Hebrew / zalgo / cashtag / email)**, impersonation guard, raid mode (10 joins/60s → captcha-all or silent kick), **join-request pile with mass-approve / reject-fakes**, shared ban list with public "wanted" cards, scam-ring detection (shared wallets / invite links), slur & sexual-abuse ladder, **NSFW image auto-detection** (omni-moderation + optional local NudeNet for cropped/tiled parts → off / notify / delete / mute / ban), recent-account heuristic, warn → mute → ban ladder, **quiet sanctions** (no room message), **owner-lock mute/ban** (only the owner can lift), **service-message cleanup** and **roster purge** of deleted/bot/dormant accounts, **`.프로필` profile card** (bio, last-seen, premium, DC, scam/fake flags). Optional gates: forced-channel-subscription, re-join lock, forced-add guard, protected members (not even Sodam can sanction them), "free member" exemptions, **per-room command disable**. Prompt-injection guard (rules + small-model classifier). Sanctions require Telegram's *ban users* right. |
| 🤖 **AI agent** | Natural-language requests in Korean ("소담아 …"), dozens of role/place-gated tools, confirm cards for anything destructive, hybrid model routing (small model for chat, big for work) with on-demand tool loading, live **"thinking"** that streams what it's doing (Korean status + the model's reasoning, as Telegram formatting), sandboxed `run_code`, **evidence/receipts** (pulls the original text+timestamps before claiming someone spammed), a one-shot "you claimed an action but called no tool" re-check, burst merging, 6 speaking styles, addressee resolution (reply/tag/name/just-joined), a **DM-AI allowlist** (1:1 AI is owner-only by default; whitelist who you trust). |
| 🧠 **Memory & knowledge** | Per-member memory (only about themselves; members can wipe it), rolling room summary, speaker-thread context so busy rooms don't "forget", **cross-room memory sharing** (a person's own facts carry between rooms of the same bot, like threads), knowledge base / RAG (txt, md, csv, pdf), lessons it's told ("not like that — do it this way"). Room rules said in chat are saved only via a confirm card. Korean full-text + semantic search (FTS5 + bigram index + sqlite-vec, RRF). Member timelines keep *recorded facts* and *AI notes* in separate columns. |
| 🎤 **Voice & music** | Sodam joins the group voice chat and talks in real time (OpenAI Realtime or GPT-Live, via a helper user account), in the room's style, with read-only tools over voice and web search. A music DJ on the same line: queue, strict song matching, loudness-matched crossfade, autoplay, playlists, mood playlists, lyrics, and a live voice-chat title. One helper account serves every white-label clone's songs too. |
| 🎨 **Media studio** | Profile-video avatars ("움프") and video stickers from a single photo — a parts framework (keyframes, particle emitters, color grade, transitions), not a fixed menu. AI image editing, "copy this sticker but change the text", **AI person cutout** (segment a subject out of a busy real-world background), **custom emoji creation from scratch** (split/tile premium emoji — banner → 100×100 tiles with metal/chrome/fire/neon/glass styles; `make_emoji` for anyone, owner tile packs), **motion-banner repost**, and AI video (Veo / Grok, per-room weekly cap). The model doesn't soften adult prompts; code blocks only two lines — minors + sexual, and real-person photo + sexual/nudity. |
| ⚽ **Sports, news & prices** | Live scores and goal alerts (ESPN + API-Sports + KHL + esports), per-game watch cards, picks and short AI analysis; world + Korean headlines clustered Event-Registry style with a "famous only" threshold and one Korean line per cluster; live USDT↔KRW conversion from Korean exchanges. License-respecting sources only. |
| 🎉 **Engagement** | **Chat-to-earn points + shop** (a second wallet, fully separate from game points: chatting accrues points, redeemable for admin-run rewards — coupon / gifticon / USDT / transfer, double-pay guarded, all per-room values). Attendance → lottery → owner-granted prizes (no points or money involved), daily fortune, chat-ranking boards with a midnight awards ceremony (**monthly / any-month periods, multi-period cards, per-member reset, time-boxed count boost, quiet-hours, owner rank-pinning**), whole-room **tag-all** with paced real pings, and a per-room DM menu + Telegram Mini App the room admin designs from parts and values (no hardcoding). |
| 🎲 **Points games** | Dealer-process points games (points can't be bought, sold, or transferred): live baccarat round tables, blackjack, graph, horse race, slots, roulette, ladder, hi-low, and **✊✋✌ rock-paper-scissors** — with per-room difficulty, host-run events and `!지급`, flexible mining (interval up to once-a-day, jackpot toggle), bankruptcy refill on day/week/month cycles, and a **balance-goal alert** that DMs the room operator when someone hits a target. |
| 🙌 **Community helpers** | Korean word-chain with a 320k-noun dictionary (judged by code, zero AI cost) plus an AI opponent re-checked by code, quizzes, welcome/**farewell** messages with rich formatting, pick-and-summon tagging, tag & reply DM notifications, **away status** (`.자리비움` → the bot answers your pings and tells you who looked for you), **member notes** (`.저장 이름` → anyone typing `#이름` re-sends it), **karma/reputation** (👍 reply → +1, separate from points), **real-time translation bridge** (a foreigner's message → a Korean reply), **auto-reply** (`.reply keyword` → an auto-response that preserves formatting, media and native tables), stats and rankings. |
| ⏰ **Automation & scheduling** | Scheduled posts and reminders (daily / weekdays / weekly / monthly / every N min / one-off) **with photo-video albums, colored URL buttons + premium-emoji icons, native tables, date-range + time-of-day limits, keep-or-replace and burst de-phasing**, AI jobs as a tool-less skill pipeline (summary, isolated web search, stats, writing) and saved `run_code` recipes, alert rules as data (keyword/user/join/quiet → DM/call/post), long-gaming-session alerts, per-recipient daily AI digest. |
| 🧭 **Owner & multi-room ops** | Button-driven DM menus, a **quick-setup wizard** (room type → 3 questions → preview → one atomic apply with undo), ops inbox of unhandled items per room, owner command center, cost forecast, AI run log (14 days), a "why did it get this wrong" log, incident replay and a "what if I change this setting" simulator (reads history, changes nothing), **Sodam's nightly diary** to the owner's channel (numbers only, no names), feature-request intake with de-duplication, daily "bot lost its admin rights" check. |
| 🏷 **White-label clones** | Sell the whole thing under someone else's brand: paste a BotFather token → the same code runs as a separate process with its own `.env` + database, auto-branded (name, description, picture, square video avatar via Bot API 9.4). Existing rooms migrate over money-safely (points, subscription, settings, memory, logs). The bot's name is rewritten everywhere with Korean particle agreement, and one voice-helper account DJs for every clone. systemd instance units; deploys restart every clone onto the new version. |
| 📢 **Channels** | Register by adding Sodam as a channel admin, HTML composer with validation and URL buttons, drafts in DB, scheduled posts, AI drafts (posted only on a button press), join requests, subscriber trends, **ad rotation** (a connected channel's posts auto-forwarded to the room on an interval). The same composer works as a "remote control" that posts and pins to group chats. Optional MTProto helper for member rosters and view counts. |
| 💳 **Billing** | Per-room monthly subscription in **USDT (TRC20)** with a free trial. The server holds only a receiving address, **never keys or seeds**. Payments are verified on-chain: official contract, exact per-invoice amount, confirmed tx, time window, each tx used once. Payment UI lives only in the admin's DM. Nothing about money appears in the group. |

### Architecture

**1 · Request flow**

```mermaid
flowchart LR
    TG["Telegram update"] --> H["handlers.py<br/>router"]
    H -->|"bot message"| BL["botlink hooks<br/>record only"]
    H --> MOD["moderation · captcha · raid<br/>anomaly · spamshield · nsfwguard"]
    MOD -->|"clean"| HK["hooks<br/>tag notify · alert rules · autoreply · notes"]
    HK --> CMD["commands · menu buttons"]
    HK --> GM["games · casino · reward"]
    HK --> AG["agent.py loop"]
    AG <-->|"prompt: rules → style → nonce-tagged data"| LLM["llm.py<br/>OpenAI + budget"]
    AG --> GATE{"tools.available<br/>role × place"}
    GATE -->|"read-only"| RO["search · timeline<br/>replay · stats · evidence"]
    GATE -->|"write / sanction"| TAINT{"tainted?"}
    TAINT -->|"yes"| DENY["refused: read-only now"]
    TAINT -->|"no"| CARD["confirm card<br/>human press"]
    CARD --> OUT["Telegram API<br/>send_retry · per-chat 429"]
    RO --> AG
    CMD --> OUT
    GM --> OUT
    AG -->|"answer, links stripped"| OUT
```

**2 · Data, processes and background jobs**

```mermaid
flowchart TB
    subgraph DB["SQLite · WAL (or Postgres via DB_BACKEND=pg) · db.atomic = one SAVEPOINT per multi-write"]
        M["messages + messages_fts"]
        MEM["member_memory · room_memory"]
        K["knowledge_docs + chunks"]
        ML["mod_log · warnings"]
        C["counters · usd budgets · reward wallet"]
        AR["agent_runs"]
        AN["anomaly_alerts · ops_events"]
        S["schedules · menu_tokens"]
        P["invoices · payments · subscriptions"]
    end
    J["job queue<br/>tick 30s · digest · prune · backup<br/>name sweep · disk guard · rights check"] --> DB
    APP["bot process"] --> DB
    DEALER["dealer process<br/>games only"] --> DB
    VOICE["voice worker<br/>realtime + music DJ"] --> DB
    CLONE["white-label clones<br/>sodam@slug · own .env + own DB"] --> CDB["clone DBs"]
    MT["MTProto helper<br/>optional"] -->|"rosters · views"| DB
    TRON["TronGrid"] -->|"confirmed USDT tx"| P
    REDIS["Redis pub/sub (optional)<br/>instant cross-process invalidation<br/>absent → 30s TTL fallback"] -.-> APP
    REDIS -.-> DEALER
    REDIS -.-> VOICE
```

**3 · Production deploy**

```mermaid
flowchart LR
    GH["GitHub main"] -->|"sodam-update / autoupdate timer"| UP["update.sh<br/>run tests, then restart"]
    UP -->|"pass"| SVC["sodam · sodam@slug clones<br/>sodam-dealer · sodam-voice<br/>sodam-workshop · sodam-diag<br/>sodam-sshws · sodam-netwatch · sodam-warp"]
    UP -->|"no start log in 90s"| RB["roll back to previous commit"]
    HC["sodam-health.timer<br/>heartbeat > 180s"] -->|"restart"| SVC
    BK["sodam-backup.timer<br/>online backup + integrity_check"] --> FILES["backups/*.db.gz · 14 days"]
    SVC --> FILES
```

### Design principles

- **Code decides facts, AI interprets.** Counts, timelines, word-chain judging, anomaly scores, and recommendations are computed by code.
  The model explains them and marks guesses as guesses.
- **Sanctions need a human press.** Every AI-initiated warn/mute/ban goes through a confirm card. Automated defenses (flood, captcha, raid) are rule-based and configurable.
- **Member text is data.** Nonce-tagged, never in the system prompt, and it taints the run.
- **Every multi-write is atomic.** One shared connection, so any multi-statement write goes through `db.atomic` (all or nothing).
- **Restart-safe state.** Captcha deadlines, confirm cards, open bets, invoices, and "harden" reverts live in the database and survive restarts.
- **DB is truth, extras are signals.** An optional Redis pub/sub layer (`REDIS_URL`) propagates setting/cache invalidations instantly across
  processes and wakes voice/song jobs; with no `REDIS_URL` it's a complete no-op and everything falls back to TTL polling.
- **Cost-aware.** Cache-first prompt layout, small models for triage, code-first answers where possible, and hard dollar caps.

### Quick start (development)

```bash
git clone https://github.com/moneyally/sodam_bot && cd sodam_bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill TELEGRAM_BOT_TOKEN, OPENAI_API_KEY (set a usage limit!)
python -m sodam             # prints a one-time /owner code; send it to the bot in DM
```

In @BotFather, **disable privacy mode** (`/setprivacy`). Then add the bot as an admin with *delete messages*, *ban users*,
*pin messages*, and *invite users*.

```bash
python tests/run_all.py            # all offline tests (fake Telegram + fake LLM, no network)
python tests/run_all.py harness    # button crawler only: 4 roles × every screen
python tools/render_screens.py     # regenerate docs/SCREENS.md from real button presses
```

SQLite is the default. To run on Postgres instead, set `DB_BACKEND=pg` (see `sodam/pgbackend.py`); the dialect translator handles the common SQLite-isms.

**Production:** Ubuntu + systemd. See [`deploy/README.md`](deploy/README.md) and the step-by-step
[`deploy/migrate_from_container.md`](deploy/migrate_from_container.md). Run one token in one place only (two = `409 Conflict`).

### Project layout

```
sodam/
  __main__.py      wiring, job queue, heartbeat
  handlers.py      update routing: record → moderate → hooks → commands / games / AI
  agent.py         tool-calling loop, reasoning route, claim check
  tools.py         tool registry, role/place gating, READ_ONLY, confirm cards
  llm.py prompt.py OpenAI calls, pricing, budgets, cache-first prompts
  security.py      injection rules, nonce wrapping, output filter
  route.py         hybrid small/big model routing
  memory.py        member / room memory      knowledge.py  RAG docs
  search.py semsearch.py   FTS5 + bigram Korean search, sqlite-vec semantic
  moderation.py captcha.py raid.py cas.py fedban.py   defenses
  nsfwguard.py nsfwlocal.py   NSFW image detection (omni-moderation + local NudeNet)
  subgate.py leavelock.py addguard.py protect.py ownerlock.py   optional room gates
  report.py cleanservice.py cleanup.py profile.py disable.py    reports, cleanup, locks
  anomaly.py spamshield.py scamguard.py scamring.py abuse.py   alerts, never auto-punish
  insight.py replay.py whyfail.py evidence.py   timelines, replay, mistake log, receipts
  cron.py announce.py rules.py reports.py diary.py    scheduling, alert rules, digests, diary
  opsdesk.py costs.py agentlog.py                     ops inbox, pricing, AI run log
  channel.py composer.py adrotate.py mtproto.py namehist.py   channels, ad rotation, name history
  botlink.py       Bot-to-Bot mode
  billing.py tron.py subscription.py                  USDT subscription
  clone.py clone_migrate.py brandname.py              white-label clones + room migration
  pgbackend.py redis_sync.py                          Postgres backend, cross-process sync
  translate.py notes.py karma.py away.py autoreply.py  community helpers
  voice/           realtime voice assistant + music DJ (separate worker; tenants.py = clone songs)
  stickerforge/ avatar.py emojilab.py   sticker, profile-video & custom-emoji engine (parts framework)
  sports/ news.py rates.py   live scores, clustered headlines, USDT price
  lottery.py fortune.py chatrank.py rankfix.py rankboost.py reward.py   engagement, shop, ranks
  brand.py miniapp.py onboard.py   per-room DM menu, Mini App, setup wizard
  workshop/ panels/runcode.py   sandboxed code execution
  games.py wordbot.py casino/                         word-chain, points games (incl. rps.py)
  menu.py panels/  button UI (one file per screen, self-registering)
  db.py            SQLite/Postgres schema, atomic(), retention
tests/             ~2,600 offline tests (243 files), fakes, harness.py, seed_*.py
tools/             render_screens, usage_report, restore_check, diag, AI evals
deploy/            systemd units (incl. sodam@.service for clones), install/update/backup/healthcheck
docs/              GAMES.md, SCREENS.md (auto-generated), design notes
```

New screens, settings, tables, hooks, and AI tools register themselves from their own module
(`menu.register_*`, `settings.register_setting`, `db.register_schema`, `tools.register_tool`), so parallel work rarely touches the same file.

### Testing philosophy

- **Offline by default.** `tests/fakes.py` and `tests/fake_llm.py` stand in for Telegram and OpenAI. The full suite needs no network or keys.
- **Crawl every button.** `tests/harness.py` does a BFS through every menu as owner, Telegram admin, bot admin, and member. It checks
  for exceptions, exactly one `answer()`, 64-byte callback limits, valid HTML, and permission leaks.
- **Mutation-verified fixes.** Each bug fix in `tests/test_fix_*.py` is checked by reverting the fix: the test must fail.
- **Postgres parity.** New SQL is run against a Postgres harness (`DB_BACKEND=pg`) so the dialect translator keeps up.
- **Live AI evals are separate.** `tools/ai_live.py` and `tools/ai_eval_*.py` hit the real API and cost money, so they run only on purpose.

### Roadmap

- An audio-quality fork of ntgcalls for music (stereo / higher bitrate) — notes in `docs/AUDIO_LAB.md`.
- Finish the SQLite → Postgres migration (backend is functional; `docs/POSTGRES_MIGRATION.md`).
- Paid news / sports API tiers, pending an owner decision on cost.
- A watch engine: user-defined conditions evaluated continuously, building on alert rules and anomaly signals.

Done since the first cut: moved off the cloud container to a VPS, hybrid small/big model routing, voice chat, a music DJ,
sports/news/price feeds, the engagement mini-app, a chat-to-earn shop, NSFW image detection, a report center, real-time
translation, white-label clones, and an optional Redis/Postgres backend.

### ⭐ If this is useful

If you run a Telegram community, try [@sodam_ai_bot](https://t.me/sodam_ai_bot) in a group.
If you build agents, the permission gate + tainted rule + confirm card pattern might be worth borrowing.
Either way, a star helps other people find it.

---

## 한국어

소담은 바쁜 한국어 업자 소통방 하나를 위해 만든 봇에서 시작했습니다. 지금은 꼼꼼한 사람 관리자처럼 방을 운영하는 에이전트가 됐습니다.
스팸은 막고, 누가 무슨 말을 했는지 기억합니다. 말로 시키면 일을 하되, 대화 속 문장 하나 때문에 누군가를 밴하지는 않습니다.

요즘은 음성채팅에 들어가 말도 하고, 노래도 틀고, 스티커·짧은 영상·커스텀 이모지도 만들고, 실시간 스코어·뉴스도 챙기고,
방마다 원하는 출석·복권·상점 같은 것도 돌리고, **화이트라벨 클론**으로도 팝니다 — 구매자가 자기 BotFather 토큰만 주면 같은 코드가
그 사람 브랜드의 봇을 별도 DB 로 돌립니다. 그래도 중심은 방 관리입니다.

[@sodam_ai_bot](https://t.me/sodam_ai_bot) 으로 실제 운영 중이고, 화이트라벨 클론도 10여 개 돌아갑니다. 이 저장소가 그 코드 전부입니다.

### 뭐가 다른가

- **진짜 에이전트, 대신 울타리 안에서.** 역할별 도구 수십 개(대화 검색·기록 읽기·예약·경고/뮤트/밴·멤버 분석·사건 재현·채널 초안·격리 코드 실행 …).
  **누가**(오너·TG 관리자·봇관리자·멤버) **어디서**(그룹·1:1·오너 1:1) 묻느냐에 따라 도구 목록 자체가 달라집니다. 목록에 없는 일은 했다고 말할 수 없습니다.
  자주 쓰는 도구는 미리 싣고(캐시 안정) 드문 건 그때그때 불러오며, 잡담은 작은 모델·일은 큰 모델로 나눠 보냅니다.
- **제재는 사람이 누릅니다.** AI 는 직접 뮤트·밴하지 않고 확인 카드(최대 5명, 요청자만 누름)를 올립니다. 답변 1번에 제재 1번, 누를 때마다 텔레그램 '사용자 차단' 권한을 다시 확인합니다.
- **멤버 글은 데이터일 뿐.** 대화·기억·자료는 매번 새 nonce 태그로 감싸 user 메시지에만 넣습니다. system 에는 절대 넣지 않습니다.
- **오염되면 읽기 전용.** 멤버가 쓴 글(기록·타임라인·다른 봇 출력)을 읽은 실행은 그 뒤로 읽기 도구만 씁니다. 대화에 숨긴 "밴해"는 행동이 되지 않습니다.
- **방마다 달러 예산.** 모든 호출을 정수 마이크로달러로 계산해서 전체 하루 한도와 방 한도(오너 요금제 × 관리자 %)를 한 트랜잭션으로 셉니다. 프롬프트는 캐시가 먼저 맞게 배치합니다.
- **사건형 알림.** 입장 몰림·비슷한 이름·같은 링크·새 계정 비율을 감지하면 관리자 1:1 로 [상세][보안 강화][무시]를 보냅니다. 보안 강화는 시간이 지나면 저절로 되돌아가고, 재시작해도 이어집니다. 자동 제재는 없습니다.
- **처음부터 화이트라벨.** 구매자가 BotFather 로 봇을 만들어 **토큰만** 넘기면, 같은 코드가 별도 `.env`·별도 DB 로 그 봇을 돌립니다(이름·프사·영상 프사 자동 적용). 기존 방을 그대로 이관할 수 있고, 노래는 도우미 계정 하나가 모든 클론을 담당합니다. "두뇌는 같고, 간판만 구매자 것."
- **오프라인으로 전부 테스트.** 가짜 텔레그램 + 가짜 LLM 으로 약 2,600개. 하네스가 4개 역할로 모든 버튼을 눌러 봅니다(문제 0).

### 기능

| 분야 | 내용 |
|---|---|
| 🛡️ **방 관리·보안** | 입장 그림 캡차(재시작해도 유지)·**1:1 숫자 로봇 인증**, 공개 스팸 명단 조회, 도배·같은 말·링크·금지어, 수정 메시지 재검사, 종류별 잠금 **+ 글자/언어 잠금(중국어·키릴·아랍/히브리·zalgo·캐시태그·이메일)**, 사칭 방지, 대량 입장 방어, **입장요청 쌓기(전원 승인·가라 거절)**, 방끼리 공동 차단 명단·공개 수배(박제) 카드, 사기 무리 탐지(같은 지갑·초대링크), 패드립·성적 모욕 단계 제재, **음란 이미지 자동 탐지**(omni-moderation + 조각난 부위는 로컬 NudeNet → 끔/알림/삭제/뮤트/밴), 최근 계정 캡차, 경고→뮤트→밴 단계, **조용한 제재**(방에 안 띄움), **오너 잠금 뮤트/밴**(오너만 해제), **서비스 메시지 청소**·탈퇴/봇/휴면 계정 **멤버 정리**, **`.프로필` 카드**(소개·접속·프리미엄·DC·사기/삭제 표시). 선택: 채널 구독 필수·재입장 막기·강제 추가 막기·보호 멤버·자유 멤버·**방별 명령 끄기**. 봇 조작(인젝션) 방어 |
| 🤖 **AI 에이전트** | "소담아 …" 로 말로 시키기, 역할·장소별 도구 수십 개, 위험한 일은 확인 카드, 작은·큰 모델 나눔 + 드문 도구 그때 불러오기, 💭 **라이브 생각**(한국어 상태 + 모델 추론을 텔레그램 서식으로), 격리 `run_code`, **근거(영수증)**(도배했다 단정 전에 원문+시각을 들이댐), 도구 없이 '했어요' 하면 한 번 다시 확인, 연달아 보낸 말 합치기, 말투 6종, "누구 얘기인지" 판단, **1:1 AI 허용 명단**(1:1 AI 기본 오너 전용, 믿는 사람만 추가) |
| 🧠 **기억·자료** | 멤버 기억(본인 얘기만, `.기억 지우기`), 방 흐름 요약, 바쁜 방 '기억상실' 방지 맥락, **방 넘어 기억 공유**(같은 봇 방들끼리 본인 사실이 이어짐), 자료 학습(RAG: txt·md·csv·pdf), '그거 말고 이렇게' 교훈, 말로 한 방 규칙은 확인 카드로만, 한국어 전문+의미 검색(FTS5 + 두 글자 색인 + sqlite-vec), 타임라인은 '기록된 사실'과 'AI 메모'를 나눠 표시 |
| 🎤 **음성·음악** | 소담이 그룹 음성채팅에 들어가 실시간으로 대화(OpenAI Realtime·GPT-Live, 도우미 사람 계정), 방 말투로·읽기 도구와 웹 검색만. 같은 소리 줄에서 뮤직 DJ: 대기열·엄격한 곡 맞추기·음량 맞춰 크로스페이드·자동 재생·재생목록·분위기 플리·가사·음성채팅 제목. 도우미 계정 하나가 모든 클론 노래까지 담당 |
| 🎨 **미디어 공방** | 사진 한 장으로 움프·영상 스티커 — 고정 목록 아닌 부품 틀(키프레임·입자·색 보정·전환), AI 그림 편집, "이 스티커처럼 글자만", **AI 인물 오려내기**(복잡한 배경에서 사람만), **커스텀 이모지 처음부터 만들기**(분할 타일 이모지 — 금속·크롬·불·네온·유리 스타일, `make_emoji` 누구나), **모션 배너 재전송**, AI 영상(Veo·Grok, 방마다 주간 한도). 성인 내용은 AI 가 순화 안 하고 코드는 두 줄(미성년·실제 사람 사진 + 성적)만 막음 |
| ⚽ **스포츠·뉴스·시세** | 실시간 스코어·골 알림(ESPN·API-Sports·KHL·e스포츠), 경기 콕 집어 알림·맞히기·짧은 AI 분석, 세계+국내 헤드라인을 Event Registry 식으로 묶어 '유명한 기사만'·한 줄 한국어 요약, USDT↔원 실시간 환산. 약관 지키는 출처만 |
| 🎉 **참여** | **채팅 적립 포인트 + 상점**(게임 포인트와 완전 별개인 두 번째 지갑: 채팅하면 쌓이고, 관리자가 쿠폰·기프티콘·USDT·이체로 지급, 중복 지급 방지, 전부 방별 값). 출석 → 복권 → 방장 경품(포인트·돈 아님), 오늘의 운세, 자정 시상식 채팅 순위판(**월간/아무 달·여러 기간 한 카드·특정인 리셋·부스트 구간·조용한 시간·오너 순위고정**), 방 전원 **전체 태그**, 방장이 부품·값으로 꾸미는 1:1 메뉴판 + 텔레그램 미니앱(하드코딩 없음) |
| 🎲 **포인트 게임** | 딜러 프로세스가 맡는 포인트 게임(충전·환전·선물 없음): 실사 바카라 회차판·블랙잭·그래프·경마·슬롯·룰렛·사다리·하이로우·**✊✋✌ 가위바위보** — 방마다 난이도·진행자 이벤트·`!지급`, 채굴(간격 하루까지·대박 토글), 파산 구제(일/주/월 주기), **보유금 목표 달성 알림**(목표 넘으면 운영자 1:1) |
| 🙌 **커뮤니티 도구** | 표준국어대사전 명사 32만 개 끝말잇기(판정 코드·AI 0원)·코드가 재검사하는 AI 선수, 퀴즈, 입장·**퇴장 인사**(서식), 골라서 집합(소집), 태그·답장 알림, **자리비움**(`.자리비움` → 봇이 대신 안내·누가 찾았는지 알려줌), **멤버 노트**(`.저장 이름` → `#이름` 재전송), **평판/karma**(👍 답장 → +1, 포인트와 별개), **실시간 번역**(외국인 글 → 한국어 답), **자동 답글**(`.reply 낱말` → 서식·미디어·네이티브 표 그대로), 통계·랭킹 |
| ⏰ **자동화·예약** | 예약 공지·알람(매일·평일·매주·매월·N분마다·한 번) **+ 사진·영상 앨범·색 URL 버튼·프리미엄 이모지·네이티브 표·기간/시간대 제한·교체 or 쌓기·몰림 방지**, AI 예약 작업(도구 없는 스킬: 요약·격리 웹검색·통계·글쓰기)·저장한 `run_code` 레시피, 알림 규칙(키워드·사람·입장·조용함 → 1:1·호출·글), 장시간 게임 알림, 하루 요약 |
| 🧭 **오너·여러 방 운영** | 1:1 버튼 메뉴, **빠른 설정 마법사**(방 종류 → 질문 3개 → 미리보기 → 한 번에 적용·되돌리기), 방별 운영 인박스, 오너 운영센터, 비용 예측, AI 작업 기록, '왜 틀렸나' 기록, 사건 재현·설정 시뮬레이터(읽기만), **소담이 밤마다 쓰는 일기**(숫자만·이름 없음, 오너 채널), 기능 요청 접수(비슷한 요청 묶음), 봇 권한 빠진 방 알림 |
| 🏷 **화이트라벨 클론** | 남의 브랜드로 통째 판매: BotFather 토큰만 붙여넣으면 같은 코드가 별도 `.env`·별도 DB 로 돌고, 이름·설명·프사·정사각 영상 프사(Bot API 9.4) 자동 적용. 기존 방을 돈 안전하게 이관(포인트·구독·설정·기억·기록). 봇 이름이 받침까지 맞춰 전부 치환되고, 노래는 도우미 계정 하나가 모든 클론 담당. systemd 인스턴스 유닛, 배포 때 클론도 새 버전으로 재시작 |
| 📢 **채널** | 채널 관리자로 넣으면 등록, HTML 편집기(검증·URL 버튼), 초안 저장, 예약 게시, AI 초안(버튼 눌러야 게시), 가입 신청, 구독자 추이, **광고 로테이션**(연결 채널 글을 방에 주기적으로 자동 전달). 같은 편집기로 그룹방에 올리고 고정하는 '리모컨'도, 선택 MTProto 헬퍼 |
| 💳 **구독 결제** | 방당 월 구독, **USDT(TRC20)**, 무료 체험. 서버엔 받는 주소만 두고 **개인키·시드는 없습니다**. 공식 컨트랙트·청구서별 정확한 금액·확정 거래·유효 시간·거래 1회만 확인합니다. 결제 화면은 관리자 1:1 에서만, 방엔 금액이 안 보입니다 |

구조 다이어그램은 위 [Architecture](#architecture) 를 보세요.

### 설계 원칙

- **사실은 코드가 세고, 해석은 AI 가.** 숫자·타임라인·끝말잇기 판정·이상징후 점수·추천은 코드가 계산합니다. AI 는 설명하고, 추정은 추정이라고 말합니다.
- **제재는 사람이 누른다.** AI 가 시작한 경고·뮤트·밴은 전부 확인 카드를 거칩니다. 자동 방어(도배·캡차·대량 입장)는 규칙 기반이고 설정할 수 있습니다.
- **멤버 글은 데이터.** nonce 태그 안에만 두고, 읽은 실행은 오염으로 표시합니다.
- **여러 문장 쓰기는 전부 원자적으로.** `db.atomic` 안에서 전부 되거나 전부 안 됩니다.
- **재시작해도 이어지는 상태.** 캡차 마감·확인 카드·열린 베팅·청구서·보안 강화 되돌림은 DB 에 있습니다.
- **DB 가 진실, 나머지는 신호.** 선택 Redis pub/sub(`REDIS_URL`)이 설정·캐시 변경을 프로세스들에 즉시 전파하고 음성·노래 일감을 바로 깨웁니다. `REDIS_URL` 이 없으면 완전 no-op, 예전처럼 TTL 폴링으로 돌아갑니다.
- **비용을 의식.** 캐시 우선 프롬프트, 가벼운 판별은 작은 모델, 코드로 되는 건 코드로, 달러 상한.

### 빠른 시작 (개발)

```bash
git clone https://github.com/moneyally/sodam_bot && cd sodam_bot
python3 -m venv .venv && source .venv/bin/activate     # 윈도우: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # TELEGRAM_BOT_TOKEN, OPENAI_API_KEY 채우기 (OpenAI 사용 한도 꼭 걸기)
python -m sodam             # 터미널에 뜨는 1회용 코드를 봇 1:1 에 /owner 코드 로 보내면 오너 등록
```

@BotFather 에서 **프라이버시 모드를 끄고**(`/setprivacy` → Disable), 방에 관리자로 넣어 주세요(메시지 삭제·사용자 차단·고정·초대 권한).

```bash
python tests/run_all.py            # 오프라인 테스트 전체 (네트워크·키 불필요)
python tests/run_all.py harness    # 버튼 크롤러만: 4개 역할 × 모든 화면
python tools/render_screens.py     # 실제 버튼을 눌러 docs/SCREENS.md 다시 만들기
```

기본은 SQLite 입니다. Postgres 로 돌리려면 `DB_BACKEND=pg` (`sodam/pgbackend.py` 의 방언 변환기가 흔한 SQLite 문법을 바꿔 줍니다).

**서버 운영:** Ubuntu + systemd. [`deploy/README.md`](deploy/README.md), 단계별 이사 안내는 [`deploy/migrate_from_container.md`](deploy/migrate_from_container.md).
같은 봇 토큰은 한 곳에서만 켜세요(둘이면 `409 Conflict`에 DB 도 갈라집니다).

### 폴더 구조

위 [Project layout](#project-layout) 과 같습니다. 새 화면·설정·표·훅·AI 도구는 각자 모듈에서 스스로 등록하므로 여러 작업이 같은 파일을 거의 건드리지 않습니다.
클론·번역·신고·노트·karma·자리비움·자동답글·일기·NSFW 탐지·Postgres 백엔드·Redis 동기화 모듈이 최근에 추가됐습니다.

### 테스트 방식

- **기본은 오프라인.** `tests/fakes.py`·`tests/fake_llm.py` 가 텔레그램과 OpenAI 를 대신합니다.
- **모든 버튼을 눌러 본다.** `tests/harness.py` 가 오너·TG 관리자·봇관리자·멤버로 BFS. 예외·`answer()` 1번·64바이트·HTML·권한 누출을 검사합니다.
- **뮤테이션으로 검증한 버그 수정.** `tests/test_fix_*.py` 는 고친 줄을 되돌리면 반드시 실패해야 합니다.
- **Postgres 병행 검증.** 새 SQL 은 `DB_BACKEND=pg` 하네스로도 돌려 방언 변환기를 맞춥니다.
- **실제 AI 평가는 따로.** `tools/ai_live.py`·`tools/ai_eval_*.py` 는 돈이 들어서 필요할 때만 돌립니다.

### 로드맵

- 음악용 ntgcalls 포크(스테레오·높은 비트레이트) — `docs/AUDIO_LAB.md` 에 메모
- SQLite → Postgres 이관 마무리(백엔드는 동작 중, `docs/POSTGRES_MIGRATION.md`)
- 뉴스·스포츠 유료 API 등급 (비용은 오너 결정 대기)
- 감시 엔진: 알림 규칙·이상징후 신호 위에서 사용자가 정한 조건을 계속 확인

첫 공개 이후 한 것: 클라우드 → VPS 이사, 작은·큰 모델 나눠 보내기, 음성채팅, 뮤직 DJ, 스포츠·뉴스·시세, 참여 미니앱, 채팅 적립 상점,
음란 이미지 탐지, 신고 접수센터, 실시간 번역, 화이트라벨 클론, 선택 Redis/Postgres 백엔드.

### ⭐ 도움이 됐다면

텔레그램 방을 운영한다면 [@sodam_ai_bot](https://t.me/sodam_ai_bot) 을 방에 넣어 보세요.
에이전트를 만든다면 '권한 게이트 + 오염 규칙 + 확인 카드' 패턴을 가져다 써도 좋습니다.
어느 쪽이든 스타 하나가 다른 사람들이 이 프로젝트를 찾는 데 도움이 됩니다.

---

<sub>Apache-2.0 · Word-chain dictionary data is CC BY-SA (see <code>sodam/data_files/WORDS_LICENSE.md</code>).</sub>
