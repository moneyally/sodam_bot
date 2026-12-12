"""🔐 봇 초대 차단 (오너 전용 블랙리스트). 2026-12-12 오너 요청 — '체험 농사' 악용 방지.

악용 패턴: 작은 방 만들어 3일 체험 쓰고 → 버리고 → 새 방 파서 또 3일 → 무한 반복.
오너가 악용자(아이디)나 방(방ID)을 차단 명단에 넣으면, 그 사람이 봇을 어디에 추가하든 /
그 방에 봇이 추가되든 → 봇이 한 줄 남기고 바로 나가고 체험도 안 생긴다.

- 차단 단위: 'user'(양수 user_id·@아이디) / 'room'(음수 -100… 방 id). 한 표(invite_block)에 같이.
- 검사: handlers.on_my_chat_member 가 봇이 새 방에 들어갈 때 gate() — 추가한 사람이 차단이거나 그 방이
  차단이면 kick_out(한 줄 남기고 leave_chat + 오너 1:1 알림). 오너가 추가한 건 절대 안 막음.
- 오너만: 메뉴판 🔐(m:ivl, 리치 표 목록 + 이전/다음/닫기) · 명령 .초대차단/.초대차단해제/.초대차단목록 ·
  [봇 초대] 알림의 [🚫 차단] 원클릭 버튼(panels/invitelock.py). 명단은 봇 DB 단위(화이트라벨 클론 자동 분리).
  AI 도구 없음 — 오너 수동만(악용 방지 기능이라 대화 속 지시로 못 건드리게).
"""
from __future__ import annotations

import logging
import time

from telegram import InlineKeyboardButton as _B, InlineKeyboardMarkup as _KB
from telegram.error import TelegramError

from .db import register_schema
from .permissions import Role
from .util import display_name, esc, table_blocks, user_name

PAGE_SIZE = 10

log = logging.getLogger(__name__)

register_schema("""
CREATE TABLE IF NOT EXISTS invite_block (
    kind     TEXT    NOT NULL,          -- 'user' | 'room'
    value    INTEGER NOT NULL,          -- user_id(양수) | chat_id(음수)
    note     TEXT    NOT NULL DEFAULT '',
    added_by INTEGER NOT NULL DEFAULT 0,
    ts       INTEGER NOT NULL,
    PRIMARY KEY (kind, value)
);
""")

# 봇이 새 방에 들어갈 때만 보는 거라 자주는 아니지만, 전역 두 집합을 30초 캐시 (바꾸는 코드가 즉시 비움)
_USERS: set[int] | None = None
_ROOMS: set[int] | None = None
_AT = 0.0
TTL = 30.0


async def _load(db):
    global _USERS, _ROOMS, _AT
    if _USERS is None or _ROOMS is None or time.monotonic() - _AT > TTL:
        rows = await db._all("SELECT kind, value FROM invite_block")
        _USERS = {int(r["value"]) for r in rows if r["kind"] == "user"}
        _ROOMS = {int(r["value"]) for r in rows if r["kind"] == "room"}
        _AT = time.monotonic()
    return _USERS, _ROOMS


async def gate(db, adder_id: int | None, chat_id: int) -> str | None:
    """봇이 새 방에 들어갈 때: 차단이면 사유('user'|'room'), 아니면 None."""
    users, rooms = await _load(db)
    if chat_id in rooms:
        return "room"
    if adder_id is not None and adder_id in users:
        return "user"
    return None


async def add(db, kind: str, value: int, by: int, note: str = "") -> None:
    await db._write("INSERT OR REPLACE INTO invite_block(kind, value, note, added_by, ts) VALUES(?, ?, ?, ?, ?)",
                    (kind, value, note or "", by, int(time.time())))
    global _USERS, _ROOMS
    _USERS = _ROOMS = None   # 즉시 반영


async def remove(db, kind: str, value: int) -> bool:
    cur = await db._write("DELETE FROM invite_block WHERE kind=? AND value=?", (kind, value))
    global _USERS, _ROOMS
    _USERS = _ROOMS = None
    return bool(getattr(cur, "rowcount", 1))


async def listed(db) -> list:
    return await db._all("SELECT kind, value, note, added_by, ts FROM invite_block ORDER BY ts DESC")


async def count(db) -> int:
    r = await db._one("SELECT COUNT(*) AS n FROM invite_block")
    return int(r["n"]) if r else 0


def as_int(s: str) -> int | None:
    """'-100123' 같은 음수까지 파싱 (util.to_int 는 양수용). 아니면 None."""
    s = (s or "").strip()
    body = s[1:] if s.startswith("-") else s
    if body.isdecimal():
        return -int(body) if s.startswith("-") else int(body)
    return None


def classify(value: int) -> str:
    """양수=사람(user), 음수=방(room). 0 은 사람 취급(실제 안 들어옴)."""
    return "room" if value < 0 else "user"


async def label(db, kind: str, value: int) -> str:
    """표·목록에 보일 이름. 사람=이름, 방=제목(알면)."""
    if kind == "room":
        row = await db._one("SELECT title FROM chats WHERE chat_id=?", (value,))
        return (row["title"] if row and row["title"] else f"방 {value}")
    u = await db._one("SELECT first_name, last_name, username FROM users WHERE user_id=?", (value,))
    return display_name(u["first_name"], u["last_name"], u["username"]) if u else f"ID {value}"


async def kick_out(svc, bot, chat, adder, reason: str) -> None:
    """차단된 초대: 방에 한 줄 남기고 바로 나감 + 오너 1:1 알림. 체험은 안 생김(호출 측에서 return)."""
    try:
        await bot.send_message(chat.id, "⚠️ 이 봇은 운영자 승인이 있어야 쓸 수 있어요. 나갈게요.")
    except TelegramError:
        pass
    try:
        await bot.leave_chat(chat.id)
    except TelegramError as e:
        log.info("invite block leave failed %s: %s", chat.id, e)
    who = f"{esc(user_name(adder))}" + (f" @{esc(adder.username)}" if adder and adder.username else "")
    why = "차단된 사람이 초대" if reason == "user" else "차단된 방"
    text = (f"🚫 <b>봇 초대 차단</b> — {why}\n"
            f"{who} (<code>{adder.id if adder else '?'}</code>) 가 "
            f"<b>{esc(chat.title or '')}</b> (<code>{chat.id}</code>) 에 봇을 넣어서 바로 나왔어.")
    for oid in await svc.perms.owners():
        try:
            await bot.send_message(oid, text, parse_mode="HTML")
        except TelegramError:
            pass


def offer_kb(chat_id: int, adder_id: int | None):
    """[봇 초대] 알림에 붙일 원클릭 차단 버튼 (오너가 누르면 iblk 콜백이 차단)."""
    row = [_B("🚫 이 방 차단", callback_data=f"iblk:br:{chat_id}")]
    if adder_id:
        row.insert(0, _B("🚫 이 사람 차단", callback_data=f"iblk:bu:{adder_id}"))
    return _KB([row])


def _nav_row(page: int, pages: int) -> list:
    nav = []
    if page > 0:
        nav.append(_B("◀ 이전", callback_data=f"iblk:nav:{page - 1}"))
    if page < pages - 1:
        nav.append(_B("다음 ▶", callback_data=f"iblk:nav:{page + 1}"))
    nav.append(_B("✖ 닫기", callback_data="iblk:close"))
    return nav


async def send_block_table(svc, bot, chat_id: int, page: int = 0) -> None:
    """차단 명단을 네이티브 리치 표로 (이전/다음/닫기 버튼). 표가 거절되면 글자 목록 폴백."""
    rows = await listed(svc.db)
    if not rows:
        await bot.send_message(chat_id, "🔐 봇 초대 차단 명단이 비어 있어.\n"
                               "<code>.초대차단 123456789</code>(사람) · <code>.초대차단 -100…</code>(방) 로 추가해.",
                               parse_mode="HTML")
        return
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(page, pages - 1))
    chunk = rows[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    table = [["#", "종류", "대상", "메모"]]
    for i, r in enumerate(chunk, page * PAGE_SIZE + 1):
        kind, val = r["kind"], int(r["value"])
        table.append([str(i), "👤 사람" if kind == "user" else "🏠 방",
                      f"{await label(svc.db, kind, val)} ({val})", (r["note"] or "-")])
    kb = _KB([_nav_row(page, pages)])
    from . import announce
    try:
        await announce.send_rich_message(bot, chat_id, table_blocks(table), reply_markup=kb)
    except TelegramError as e:   # 표 미지원·거절 → 글자 목록
        log.info("invite block table failed, text fallback: %s", e)
        lines = [f"🔐 <b>봇 초대 차단 명단</b> ({len(rows)}개) · {page + 1}/{pages}쪽"]
        for row in table[1:]:
            lines.append(f"{row[0]}. {row[1]} — {esc(row[2])}")
        await bot.send_message(chat_id, "\n".join(lines), parse_mode="HTML", reply_markup=kb)


# ── 오너 명령 (.초대차단 / .초대차단해제 / .초대차단목록) ──────────────
async def _resolve_cmd(ctx):
    """명령 대상 → (kind, value, 보일이름) 또는 None. 답장=그 사람, 음수=방, 양수/@=사람."""
    reply = ctx.msg.reply_to_message
    if reply and reply.from_user and not reply.from_user.is_bot:
        u = reply.from_user
        return "user", u.id, user_name(u)
    raw = ctx.args[0].strip() if ctx.args else ""
    if not raw:
        return None
    n = as_int(raw)
    if n is not None and n != 0:
        kind = classify(n)
        return kind, n, await label(ctx.svc.db, kind, n)
    from .commands import _resolve_outside   # @아이디 → 사람
    found = await _resolve_outside(ctx, raw)
    if found:
        return "user", found[0], found[1]
    return None


async def c_block(ctx) -> None:
    if ctx.role < Role.OWNER:
        return
    t = await _resolve_cmd(ctx)
    if not t:
        await ctx.reply("차단할 대상을 알려줘:\n"
                        "• <code>.초대차단 123456789</code> (그 사람이 어디에 봇 넣어도 거부)\n"
                        "• <code>.초대차단 -100xxxxxxxxx</code> (그 방에 봇 넣으면 거부)\n"
                        "• 그 사람 글에 답장하고 <code>.초대차단</code>")
        return
    kind, value, disp = t
    await add(ctx.svc.db, kind, value, ctx.user.id)
    what = "사람" if kind == "user" else "방"
    await ctx.reply(f"🚫 {what} <b>{esc(disp)}</b> (<code>{value}</code>) 초대 차단했어. "
                    "앞으로 봇을 넣으면 한 줄 남기고 바로 나가.")


async def c_unblock(ctx) -> None:
    if ctx.role < Role.OWNER:
        return
    t = await _resolve_cmd(ctx)
    if not t:
        await ctx.reply("뺄 대상을 알려줘: <code>.초대차단해제 아이디|방ID</code> · 답장 "
                        "(<code>.초대차단목록</code> 에서 확인)")
        return
    kind, value, disp = t
    ok = await remove(ctx.svc.db, kind, value)
    await ctx.reply(f"✅ <b>{esc(disp)}</b> (<code>{value}</code>) 초대 차단 풀었어." if ok
                    else f"그 대상(<code>{value}</code>)은 차단 명단에 없었어.")


async def c_list(ctx) -> None:
    if ctx.role < Role.OWNER:
        return
    await send_block_table(ctx.svc, ctx.bot, ctx.chat_id, 0)


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu→panels 순환 피함)."""
    from . import commands
    if any(c.fn is c_block for c in commands.COMMANDS):
        return
    cmds = [
        commands.Cmd(("초대차단", "봇초대차단"), c_block, Role.OWNER, usage="아이디|방ID|답장",
                     help="그 사람/방이 봇 넣으면 거부 (오너·체험농사 방지)", group="오너", dm_ok=True),
        commands.Cmd(("초대차단해제", "봇초대차단해제"), c_unblock, Role.OWNER, usage="아이디|방ID|답장",
                     help="초대 차단 풀기 (오너)", group="오너", dm_ok=True),
        commands.Cmd(("초대차단목록", "봇초대차단목록"), c_list, Role.OWNER,
                     help="초대 차단 명단 (표) (오너)", group="오너", dm_ok=True),
    ]
    for cmd in cmds:
        commands.COMMANDS.append(cmd)
        for nm in cmd.names:
            commands._INDEX.setdefault(nm.lower(), cmd)
