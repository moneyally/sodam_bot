"""🧹 그룹 메시지 청소 (방 비우기): 정한 시각마다 그 방 글을 싹 지운다 + 지금 한 번 비우기. 화면·명령·AI 도구는 panels/roomclean.py.

2026-12-26 오너 '그룹 메시지 청소 — 시간 설정하고 그룹방 비울 수 있게, 소담·모든 클론봇에'.

왜 직접 연결(MTProto)로 지우나 — Bot API 의 '48시간 지난 글은 못 지움'은 봇용 중간 프로그램 안의 규칙이고
(tdlib MessagesManager::can_delete_channel_message: "bots can't delete messages older than 2 days"),
channels.deleteMessages 문서는 봇도 쓸 수 있고 시간 제한 얘기가 없다. 게다가 지우기 전에 channels.getMessages 로
글마다 날짜·고정 여부·쓴 사람을 볼 수 있어서 고정 글을 정확히 남기고, AffectedMessages.pts_count 로 진짜 지워진 개수를 안다.
직접 연결이 없거나 끊기면 Bot API deleteMessages 로 (48시간 안 글만, 개수는 모름).

흐름: 시각이 됨(tick) 또는 [지금 비우기] → start() 가 일감 한 줄(room_clean_job)을 만들고 '비우는 중' 글을 올림 → run() 이 그 글 바로 위
번호부터 아래로 100개씩. 100개마다 어디까지 했는지 적어서 봇이 재시작돼도 tick 이 이어서 한다. 한 방에 일감은 하나.
슈퍼그룹만 (일반 그룹은 글 번호가 방끼리 섞여 있어서 번호로 지우면 안 됨).
우리 기록(채팅 순위·AI 기억·검색)은 안 건드린다 — 텔레그램 방에서만 사라짐.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import replace

from telegram import Bot
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError

from . import hooks, persist
from .announce import describe_when, is_due, parse_when
from .db import register_schema
from .permissions import may

log = logging.getLogger(__name__)

register_schema("""
CREATE TABLE IF NOT EXISTS room_clean (
    chat_id    INTEGER PRIMARY KEY,
    enabled    INTEGER NOT NULL DEFAULT 0,
    whens      TEXT NOT NULL DEFAULT '[]',   -- [[kind, at_time, interval_min, 마지막 실행], …] (announce.is_due 와 같은 뜻)
    keep_pin   INTEGER NOT NULL DEFAULT 1,   -- 고정 글 남기기
    keep_admin INTEGER NOT NULL DEFAULT 0,   -- 관리자(사람)·채널 글 남기기
    keep_min   INTEGER NOT NULL DEFAULT 0,   -- 최근 N분 글 남기기
    warn       INTEGER NOT NULL DEFAULT 1,   -- 5분 전 예고
    notice     INTEGER NOT NULL DEFAULT 1,   -- 끝나면 한 줄
    floor      INTEGER NOT NULL DEFAULT 0,   -- 지난번에 여기까지 지움 (다음엔 그 위만)
    created_by INTEGER,
    warned     INTEGER NOT NULL DEFAULT 0,
    result     TEXT                          -- 마지막 결과 JSON {ts, deleted, left, why}
);
CREATE TABLE IF NOT EXISTS room_clean_job (
    chat_id INTEGER PRIMARY KEY,
    top     INTEGER NOT NULL,    -- 여기부터 (이 번호 포함)
    low     INTEGER NOT NULL,    -- 이 번호까지는 안 내려감
    since   INTEGER NOT NULL,    -- 이보다 오래된 글이면 거기서 멈춤 (0 = 끝까지)
    until   INTEGER NOT NULL,    -- 이보다 새 글은 남김 (0 = 전부)
    cur     INTEGER NOT NULL,    -- 다음에 볼 번호
    floor   INTEGER NOT NULL,    -- 끝나면 room_clean.floor 가 될 번호
    deleted INTEGER NOT NULL DEFAULT 0,
    left_n  INTEGER NOT NULL DEFAULT 0,      -- 못 지운 글
    exact   INTEGER NOT NULL DEFAULT 1,      -- 개수를 정확히 앎 (직접 연결로만 지움)
    msg_id  INTEGER NOT NULL,    -- '비우는 중' 글
    by      INTEGER,
    started INTEGER NOT NULL,
    stop    INTEGER NOT NULL DEFAULT 0
);
""", migrate={"room_clean": "composite", "room_clean_job": "drop"})

MAX_WHENS = 4
MIN_EVERY = 60                 # 반복은 1시간부터 (분)
WARN_SEC = 5 * 60
BOT_LIMIT = 48 * 3600          # Bot API 로 지울 수 있는 나이
CHUNK = 100                    # 한 번에 (텔레그램 최대)
SPLIT_BUDGET = 30              # 한 묶음 안에서 '못 지우는 글' 하나를 찾느라 나눠 부르는 최대 횟수
SUPERGROUP = -1_000_000_000_000
RUNNING: dict[int, asyncio.Task | None] = {}     # 이 프로세스가 지금 하는 방
_LENT: dict[int, object] = {}                    # 클론: 청소하는 동안만 여는 직접 연결 (id(svc) → MTProto)
_sleep = asyncio.sleep                           # 시험이 바꿔 끼움

DEFAULTS = {"enabled": 0, "whens": [], "keep_pin": 1, "keep_admin": 0, "keep_min": 0, "warn": 1, "notice": 1,
            "floor": 0, "created_by": None, "warned": 0, "result": None}


# ── 설정 ──────────────────────────────────────────────────
async def get(db, cid: int) -> dict:
    row = await db._one("SELECT * FROM room_clean WHERE chat_id=?", (cid,))
    if row is None:
        return {**DEFAULTS, "whens": []}
    out = {k: row[k] for k in DEFAULTS}
    out["whens"] = json.loads(row["whens"] or "[]")
    out["result"] = json.loads(row["result"]) if row["result"] else None
    return out


async def save(db, cid: int, **kw) -> None:
    """바꿀 칸만. 없던 방이면 줄을 만든다."""
    bad = set(kw) - set(DEFAULTS)
    if bad:
        raise KeyError(bad)
    vals = {k: json.dumps(v, ensure_ascii=False) if k in ("whens", "result") and v is not None else v
            for k, v in kw.items()}

    def run(c):
        c.execute("INSERT OR IGNORE INTO room_clean(chat_id) VALUES(?)", (cid,))
        c.execute(f"UPDATE room_clean SET {', '.join(f'{k}=?' for k in vals)} WHERE chat_id=?", (*vals.values(), cid))
    await db.atomic(run)


_CLOCK = re.compile(r"(오전|새벽|아침|오후|저녁|밤|낮)?\s*(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분|\s*(반))?")
_HHMM = re.compile(r"\b\d{1,2}:\d{2}\b")


def _clock(m) -> str:
    half, h, mm = m.group(1) or "", int(m.group(2)), 30 if m.group(4) else int(m.group(3) or 0)
    if h < 12 and (half in ("오후", "저녁") or (half == "밤" and h >= 6) or (half == "낮" and h <= 6)):
        h += 12
    elif h == 12 and half in ("오전", "새벽", "아침", "밤"):
        h = 0
    return f"{0 if h == 24 else h:02d}:{mm:02d}"


def parse_times(text: str) -> list[list]:
    """'매일 06:00' '새벽 6시 반' '자정' '아침 6시, 저녁 6시' '매주 월 05:00' '12시간마다' → [[kind, at_time, interval_min], …].
    못 읽으면 ValueError (보여 줄 안내문)."""
    t = " ".join((text or "").split()).replace("자정", "00:00").replace("정오", "12:00")
    t = _CLOCK.sub(_clock, t)
    t = re.sub(r"(\d:\d\d)\s*(?:정각|에|마다)", r"\1", t).strip()
    clocks = _HHMM.findall(t)
    if len(clocks) > 1 and not re.sub(r"매일|그리고|하고|[,·/와과및\s]", "", _HHMM.sub("", t)):   # 시각만 여러 개
        return [_one_time(f"매일 {c}") for c in dict.fromkeys(clocks)]
    return [_one_time(t)]


TIME_HELP = ("이렇게 보내 주세요:\n"
             "• <code>매일 06:00</code> · <code>아침 6시, 저녁 6시</code>\n"
             "• <code>매주 월 05:00</code> · <code>평일 09:00</code>\n"
             "• <code>12시간마다</code> · <code>새벽 6시부터 8시간마다</code>")


def _one_time(t: str) -> list:
    m = re.fullmatch(r"(\d{1,3})\s*(시간|분)\s*(?:마다|에 한 번)?", t)
    if m:
        t = f"반복 {m.group(1)}{m.group(2)}"
    try:
        kind, at_time, every = parse_when(t)
    except ValueError as e:
        raise ValueError(TIME_HELP if "하나만" in str(e) else str(e)) from None
    if kind == "interval" and (every or 0) < MIN_EVERY:
        raise ValueError("반복 청소는 1시간부터 할 수 있어요 (예: <code>6시간마다</code>)")
    return [kind, at_time, every]


def label(when: list) -> str:
    return describe_when(when[0], when[1], when[2])


def labels(cfg: dict) -> str:
    return " · ".join(label(w) for w in cfg["whens"]) or "아직 안 정함"


async def add_when(db, cid: int, when: list) -> list:
    """시각 하나 더하기. 마지막 실행 = 지금 → 방금 지난 시각을 넣어도 바로 비우지 않는다."""
    cfg = await get(db, cid)
    if any(w[:3] == when[:3] for w in cfg["whens"]):
        return cfg["whens"]
    if len(cfg["whens"]) >= MAX_WHENS:
        raise ValueError(f"시간은 {MAX_WHENS}개까지 정할 수 있어요. 하나 빼고 다시 넣어 주세요.")
    whens = [*cfg["whens"], [*when[:3], int(time.time())]]
    await save(db, cid, whens=whens)
    return whens


async def remove_when(db, cid: int, when: list) -> list:
    cfg = await get(db, cid)
    whens = [w for w in cfg["whens"] if w[:3] != when[:3]]
    kw = {"whens": whens}
    if not whens:
        kw["enabled"] = 0
    await save(db, cid, **kw)
    return whens


async def turn_on(db, cid: int, uid: int) -> None:
    cfg, now = await get(db, cid), int(time.time())
    await save(db, cid, enabled=1, created_by=uid, warned=0, whens=[[*w[:3], now] for w in cfg["whens"]])


# ── 시작해도 되나 ─────────────────────────────────────────
NOT_SUPER = "일반 그룹이라 못 해요. 텔레그램 방 설정에서 '새 멤버에게 이전 대화 보이기'를 켜면 슈퍼그룹이 돼요."
BUSY = "이미 비우는 중이에요."
SHAKY = "텔레그램 연결이 잠깐 불안해요. 조금 뒤에 다시 해 주세요."
NO_RIGHT = "봇에게 '메시지 삭제' 권한이 없어요. 방 관리자 설정에서 켜 주세요."


async def problem(svc, bot: Bot, cid: int) -> str | None:
    """이 방을 비울 수 없는 이유 (없으면 None)."""
    if cid > SUPERGROUP:
        return NOT_SUPER
    try:
        me = await bot.get_chat_member(cid, bot.id)
    except (Forbidden, BadRequest):
        return "봇이 그 방에 없어요."
    except TelegramError as e:
        log.info("roomclean: 권한 확인 실패 %s: %s", cid, e)
        return SHAKY
    return None if me.status == "creator" or getattr(me, "can_delete_messages", False) else NO_RIGHT


async def _floor_before(db, cid: int, ts: int) -> int:
    """우리 기록에서 ts 보다 먼저 온 마지막 글 번호 (없으면 0)."""
    row = await db._one("SELECT MAX(msg_id) AS m FROM messages WHERE chat_id=? AND ts<?", (cid, ts))
    return int(row["m"] or 0) if row else 0


async def start(svc, bot: Bot, cid: int, uid: int | None, *, everything: bool = False) -> str | None:
    """청소 시작. 시작했으면 None, 아니면 이유. everything = 옛날 글까지 (아니면 지난 청소 뒤, 처음이면 48시간)."""
    why = await problem(svc, bot, cid)
    if why:
        return why
    if await job(svc.db, cid):
        return BUSY
    cfg, now = await get(svc.db, cid), int(time.time())
    try:
        sent = await bot.send_message(cid, "🧹 방을 비우고 있어요…", disable_notification=True)
    except TelegramError as e:
        return f"방에 글을 못 올렸어요: {e.message}"
    top = sent.message_id - 1
    since, low = 0, 0
    if not everything:
        if cfg["floor"]:
            low = cfg["floor"]
        else:
            since, low = now - BOT_LIMIT, await _floor_before(svc.db, cid, now - BOT_LIMIT)
    until = now - cfg["keep_min"] * 60 if cfg["keep_min"] else 0

    def put(c):
        return c.execute(
            "INSERT OR IGNORE INTO room_clean_job(chat_id, top, low, since, until, cur, floor, msg_id, by, started) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)", (cid, top, low, since, until, top, top, sent.message_id, uid, now)).rowcount
    if not await svc.db.atomic(put):          # 동시에 둘이 누름 → 먼저 한 쪽만
        await _drop_msg(bot, cid, sent.message_id)
        return BUSY
    await svc.db.log_mod(cid, uid, None, "room_clean", "옛날 글까지" if everything else "새 글")
    _spawn(svc, bot, cid)
    return None


async def job(db, cid: int):
    return await db._one("SELECT * FROM room_clean_job WHERE chat_id=?", (cid,))


async def stop(db, cid: int) -> bool:
    if not await job(db, cid):
        return False
    await db._write("UPDATE room_clean_job SET stop=1 WHERE chat_id=?", (cid,))
    return True


def _spawn(svc, bot: Bot, cid: int) -> None:
    if cid not in RUNNING:
        RUNNING[cid] = None
        RUNNING[cid] = persist.spawn(run(svc, bot, cid))


# ── 남길 글 ───────────────────────────────────────────────
async def _protected(svc, cid: int) -> set[int]:
    """지우면 사람이 갇히는 글: 풀고 있는 입장 캡차, 채널 구독 확인 카드."""
    ids = {r["message_id"] for r in await svc.db._all(
        "SELECT message_id FROM captcha WHERE chat_id=? AND message_id IS NOT NULL", (cid,))}
    for r in await svc.db._all("SELECT user_id FROM subgate_blocked WHERE chat_id=?", (cid,)):
        mid = await svc.db.get_state(cid, f"subgate_msg:{r['user_id']}")
        if mid:
            ids.add(int(mid))
    return ids


async def _human_admins(svc, bot: Bot, cid: int) -> set[int]:
    try:
        return set(await svc.perms.telegram_admins(bot, cid)) - {bot.id}
    except TelegramError:
        return set()


# ── 직접 연결 (MTProto) ───────────────────────────────────
async def _helper(svc):
    """봇 토큰 직접 연결. 클론봇은 평소에 안 열어 두므로 청소하는 동안만 본체의 앱 번호로 연다."""
    mt = getattr(svc, "mtproto", None)
    if mt is not None and mt.enabled:
        return mt
    lent = _LENT.get(id(svc))
    if lent is not None:
        return lent
    from .mediastore import main_db_of
    main = main_db_of(getattr(svc.cfg, "db_path", "") or "")
    if main is None:
        return None
    from dotenv import dotenv_values
    env = await asyncio.to_thread(dotenv_values, main.parent.parent / ".env")
    api_id, api_hash = (env.get("MTPROTO_API_ID") or "").strip(), (env.get("MTPROTO_API_HASH") or "").strip()
    if not api_id.isdecimal() or not api_hash:
        return None
    from .mtproto import MTProto
    mt = MTProto(replace(svc.cfg, mtproto_api_id=int(api_id), mtproto_api_hash=api_hash), svc.db)
    await mt.load_rate()
    await mt._start_bot()
    _LENT[id(svc)] = mt
    return mt


async def _return_helper(svc) -> None:
    mt = _LENT.pop(id(svc), None)
    if mt is not None:
        await mt.stop()


def _skip_kind(m) -> str:
    """텔레그램이 못 지우게 하는 글 (방·토픽이 만들어진 기록)."""
    return type(getattr(m, "action", None)).__name__


UNTOUCHABLE = {"MessageActionChannelCreate", "MessageActionChannelMigrateFrom", "MessageActionChatCreate",
               "MessageActionChatMigrateTo", "MessageActionTopicCreate"}


async def _sweep_direct(mt, j, ids: list[int], cfg: dict, protected: set[int], admins: set[int], st: dict) -> bool:
    """100개 한 묶음. True = 했음 · False = 직접 연결로는 안 됨 (Bot API 로). st 에 결과를 더한다."""
    from telethon.errors import MessageDeleteForbiddenError
    from telethon.tl.functions.channels import DeleteMessagesRequest, GetMessagesRequest
    from telethon.tl.types import InputMessageID, MessageEmpty, PeerUser

    from .mtproto import to_peer
    cid = j["chat_id"]

    async def go(client):
        ch = await client.get_input_entity(to_peer(cid))
        res = await client(GetMessagesRequest(ch, [InputMessageID(i) for i in ids]))
        todo = []
        for m in getattr(res, "messages", []):
            if isinstance(m, MessageEmpty) or getattr(m, "date", None) is None:
                continue
            ts = int(m.date.timestamp())
            if j["since"] and ts < j["since"]:
                st["reached"] = True                       # 이보다 아래는 더 오래된 글뿐
                continue
            if j["until"] and ts > j["until"]:
                st["floor"] = min(st["floor"], m.id - 1)   # 남긴 최근 글은 다음 청소가 본다
                continue
            if m.id in protected or (cfg["keep_pin"] and getattr(m, "pinned", False)) or _skip_kind(m) in UNTOUCHABLE:
                continue
            if cfg["keep_admin"]:
                who = getattr(m, "from_id", None)
                if not isinstance(who, PeerUser) or who.user_id in admins:
                    continue
            todo.append((m.id, ts))
        budget = SPLIT_BUDGET

        async def wipe(part: list[int]) -> None:
            nonlocal budget
            if not part:
                return
            if budget <= 0:
                st["left"] += len(part)
                return
            budget -= 1
            try:
                got = int(getattr(await client(DeleteMessagesRequest(ch, part)), "pts_count", 0) or 0)
            except MessageDeleteForbiddenError:            # 묶음 안에 못 지우는 글이 하나라도 있으면 통째로 거절
                if len(part) == 1:
                    st["left"] += 1
                    return
                half = len(part) // 2
                await wipe(part[:half])
                await wipe(part[half:])
                return
            st["deleted"] += got
            st["left"] += max(0, len(part) - got)
        before = st["deleted"]
        await wipe([i for i, _ in todo])
        if todo and st["deleted"] == before and max(ts for _, ts in todo) < time.time() - BOT_LIMIT:
            st["reached"] = st["old"] = True               # 이틀 넘은 글 묶음이 하나도 안 지워짐 → 더 내려가도 같음
        return True
    return bool(await mt._run(mt.bot, go))   # 오류(권한 없음·끊김)는 _run 이 삼키고 None → Bot API 로 다시


# ── Bot API 로 (직접 연결이 없을 때) ───────────────────────
async def _sweep_bot(bot: Bot, cid: int, ids: list[int], st: dict) -> None:
    budget = SPLIT_BUDGET
    ok_any = False

    async def wipe(part: list[int]) -> None:
        nonlocal budget, ok_any
        if not part:
            return
        if budget <= 0:
            st["left"] += len(part)
            return
        budget -= 1
        try:
            await bot.delete_messages(cid, part)
            ok_any = True
        except RetryAfter as e:
            secs = e.retry_after.total_seconds() if hasattr(e.retry_after, "total_seconds") else float(e.retry_after)
            await _sleep(min(secs, 60) + 1)
            await wipe(part)
        except BadRequest as e:
            if "not enough rights" in str(e).lower() or "administrator" in str(e).lower():
                raise
            if len(part) == 1:
                st["left"] += 1
                return
            half = len(part) // 2
            await wipe(part[:half])
            await wipe(part[half:])
    await wipe(ids)
    if ids and not ok_any:
        st["reached"] = st["old"] = True                   # 묶음 전체가 거절 = 48시간보다 오래된 글


async def _pinned_now(bot: Bot, db, cid: int) -> set[int]:
    """Bot API 는 맨 위 고정 글 하나만 알려 준다 + 우리가 고정한 예약공지."""
    out = set()
    try:
        p = getattr(await bot.get_chat(cid), "pinned_message", None)
        if p is not None:
            out.add(p.message_id)
    except TelegramError:
        pass
    for r in await db._all("SELECT last_msg_id FROM schedules WHERE chat_id=? AND pin=1 AND last_msg_id IS NOT NULL", (cid,)):
        out.add(int(r["last_msg_id"]))
    return out


# ── 한 방 비우기 ──────────────────────────────────────────
async def run(svc, bot: Bot, cid: int) -> None:
    RUNNING.setdefault(cid, None)
    db = svc.db
    try:
        j = await job(db, cid)
        if j is None:
            return
        cfg = await get(db, cid)
        protected = await _protected(svc, cid)
        admins = await _human_admins(svc, bot, cid) if cfg["keep_admin"] else set()
        mt, pinned, why = await _helper(svc), None, ""
        st = {"deleted": j["deleted"], "left": j["left_n"], "floor": j["floor"], "reached": False, "old": False}
        cur, exact = j["cur"], j["exact"]
        while cur > j["low"] and not st["reached"]:
            row = await job(db, cid)
            if row is None or row["stop"]:
                why = "중간에 멈춤"
                break
            ids = list(range(cur, max(j["low"], cur - CHUNK), -1))
            direct = False
            if mt is not None and mt.bot.client is not None:
                direct = await _sweep_direct(mt, j, ids, cfg, protected, admins, st)
                if not direct and time.time() < mt.bot.flood_until:
                    log.info("roomclean %s: 텔레그램이 잠깐 쉬라고 함 → 이어서", cid)
                    return                                  # 일감은 남아 있음 → tick 이 풀린 뒤 이어서
            if not direct:
                exact = 0
                if pinned is None:
                    pinned = await _pinned_now(bot, db, cid) if cfg["keep_pin"] else set()
                    if cfg["keep_admin"]:                  # 쓴 사람을 모르니 우리 기록으로 (글자 있는 글만)
                        pinned |= {r["msg_id"] for r in await db._all(
                            "SELECT msg_id, user_id FROM messages WHERE chat_id=? AND msg_id>?", (cid, j["low"]))
                            if r["user_id"] in admins and r["msg_id"]}
                top = await _floor_before(db, cid, j["until"]) if j["until"] else 0
                if j["until"]:
                    st["floor"] = min(st["floor"], top)
                    ids = [i for i in ids if i <= top]
                await _sweep_bot(bot, cid, [i for i in ids if i not in pinned and i not in protected], st)
                await _sleep(0.4)
            cur = max(j["low"], cur - CHUNK)
            await db._write("UPDATE room_clean_job SET cur=?, deleted=?, left_n=?, floor=?, exact=? WHERE chat_id=?",
                            (cur, st["deleted"], st["left"], st["floor"], exact, cid))
        await _finish(svc, bot, j, cfg, st, exact, why)
    except (BadRequest, Forbidden) as e:                   # 하는 중에 권한이 없어짐·쫓겨남
        log.warning("roomclean %s 실패: %s", cid, e)
        await db._write("DELETE FROM room_clean_job WHERE chat_id=?", (cid,))
        await save(db, cid, result={"ts": int(time.time()), "why": NO_RIGHT})
    finally:
        RUNNING.pop(cid, None)
        if not RUNNING:
            await _return_helper(svc)


def result_line(res: dict | None) -> str:
    """'1,234개 지움 · 12개는 못 지움'."""
    if not res:
        return ""
    if res.get("why") and "deleted" not in res:
        return res["why"]
    parts = [f"{res['deleted']:,}개 지움" if res.get("exact") else "지움"]
    if res.get("old"):
        parts.append("이틀 지난 글은 텔레그램이 못 지우게 해서 남음")
    elif res.get("exact") and res.get("left"):
        parts.append(f"{res['left']:,}개는 못 지움")
    if res.get("why"):
        parts.append(res["why"])
    return " · ".join(parts)


async def _finish(svc, bot: Bot, j, cfg: dict, st: dict, exact: int, why: str) -> None:
    cid, now = j["chat_id"], int(time.time())
    res = {"ts": now, "deleted": st["deleted"], "left": st["left"], "exact": exact, "why": why,
           "old": bool(st["old"] and not j["since"])}
    kw = {"result": res}
    if not why:                                            # 멈춘 건 다음에 처음부터 다시 보게 floor 를 안 올림
        kw["floor"] = max(cfg["floor"], st["floor"])
    await save(svc.db, cid, **kw)
    await svc.db._write("DELETE FROM room_clean_job WHERE chat_id=?", (cid,))
    await svc.db.log_mod(cid, j["by"], None, "room_clean_done", result_line(res)[:120])
    if not cfg["notice"]:
        return await _drop_msg(bot, cid, j["msg_id"])
    text = "🧹 방을 비웠어요" + (f" ({st['deleted']:,}개)" if exact and st["deleted"] else "")
    if why:
        text = "🧹 청소를 중간에 멈췄어요"
    elif cfg["enabled"]:
        text += f"\n자동 청소: {labels(cfg)}"
    try:
        await bot.edit_message_text(text, chat_id=cid, message_id=j["msg_id"])
    except TelegramError as e:
        log.info("roomclean %s: 끝난 글 고치기 실패 %s", cid, e)


async def _drop_msg(bot: Bot, cid: int, mid: int) -> None:
    try:
        await bot.delete_message(cid, mid)
    except TelegramError:
        pass


# ── 30초마다 ──────────────────────────────────────────────
def _due(when: list, now: int, tz) -> bool:
    kind, at_time, every, last = when
    return is_due({"enabled": 1, "kind": kind, "at_time": at_time, "interval_min": every, "last_sent": last}, now, tz)


async def _tell(svc, bot: Bot, cid: int, uid: int | None, why: str) -> None:
    """못 비운 이유를 켠 관리자에게 하루 한 번 1:1 로."""
    if not uid or not await persist.claim(svc.db, f"roomclean_fail:{cid}", 86400):
        return
    from .subscription import chat_title
    from .util import esc
    try:
        await bot.send_message(uid, f"🧹 <b>{esc(await chat_title(svc, cid))}</b> 방 청소를 못 했어요.\n{esc(why)}",
                               parse_mode="HTML")
    except TelegramError:
        pass


async def tick(svc, bot: Bot) -> None:
    now, tz = int(time.time()), svc.cfg.tz
    for r in await svc.db._all("SELECT chat_id FROM room_clean_job"):   # 재시작·쉬라는 말로 끊긴 것 이어서
        if r["chat_id"] not in RUNNING:
            mt = getattr(svc, "mtproto", None)
            if mt is None or not mt.enabled or time.time() >= mt.bot.flood_until:
                _spawn(svc, bot, r["chat_id"])
    for r in await svc.db._all("SELECT chat_id FROM room_clean WHERE enabled=1"):
        cid = r["chat_id"]
        try:
            await _tick_room(svc, bot, cid, now, tz)
        except Exception:
            log.exception("roomclean tick %s", cid)


async def _tick_room(svc, bot: Bot, cid: int, now: int, tz) -> None:
    cfg = await get(svc.db, cid)
    due = [w for w in cfg["whens"] if _due(w, now, tz)]
    if not due:
        if cfg["warn"] and now - cfg["warned"] > 2 * WARN_SEC and any(_due(w, now + WARN_SEC, tz) for w in cfg["whens"]) \
                and await svc.paid_features(cid):
            await save(svc.db, cid, warned=now)
            try:
                await bot.send_message(cid, "🧹 5분 뒤에 방 메시지를 전부 비워요. 필요한 글은 미리 저장해 주세요.",
                                       disable_notification=True)
            except TelegramError:
                pass
        return
    await save(svc.db, cid, whens=[[*w[:3], now] if w in due else w for w in cfg["whens"]])   # 먼저 차지 (두 번 안 함)
    if not await svc.paid_features(cid):
        return
    uid = cfg["created_by"]
    if not uid or not await may(svc.perms, bot, cid, uid, "delete"):   # 켠 사람이 더는 그 권한이 없음
        await save(svc.db, cid, enabled=0, result={"ts": now, "why": "켠 관리자에게 이제 '메시지 삭제' 권한이 없어서 껐어요."})
        await _tell(svc, bot, cid, uid, "켠 관리자에게 이제 '메시지 삭제' 권한이 없어서 자동 청소를 껐어요.")
        return
    why = await start(svc, bot, cid, uid)
    if why == SHAKY:                                       # 연결이 잠깐 끊김 → 되돌려 두면 15분 안에 다시 해 봄
        await save(svc.db, cid, whens=cfg["whens"])
    elif why and why != BUSY:
        await save(svc.db, cid, result={"ts": now, "why": why})
        await _tell(svc, bot, cid, uid, why)


hooks.add_tick_hook(tick)
