"""⛔ 오너 밴: 오너가 찍은 사람을 소담이 있는 **모든 방**에서 밴하고, 누가 풀어도 다시 밴한다.

왜 (2026-12-20 오너): 방마다 `.잠금밴`(ownerlock, 한 방 단위)을 따로 거는 대신 한 번에 전부.
- `.오너밴 @아이디·ID·답장 사유` → 이 봇 DB 의 모든 방(chats, chat_id<0)에 ban_chat_member (뒤에서, GAP 간격).
  안 들어와 있는 방도 미리 밴됨(텔레그램이 방 밖 사람 밴 허용). 결과 요약은 오너 1:1 로.
- 다시 밴: 관리자가 앱에서 풀거나(kicked→left) 그 사람이 다시 들어오면 `on_status_change` 가 바로 다시 밴 + 오너 1:1.
  오너 본인이 앱에서 푼 그 순간엔 다시 안 걺(오너 뜻). 단 명단엔 남아서 그 사람이 다시 들어오면 밴 — 완전히 풀려면 `.오너밴해제`.
- 새 방·나중에 들어온 사람: 입장 훅(`_on_join`)·그룹 글 훅(`_on_message`)이 명단이면 바로 밴.
- 소담 통한 해제(.밴해제·AI·버튼)는 `moderation._owner_lock_gate` 가 오너 아니면 거절 (OwnerLocked).
- 방에는 아무 글도 안 띄운다. 기록은 방 관리 기록(mod_log)에 'ban / 오너 밴 (사유)' 한 줄만 — 방 멤버에겐 안 보임.
- 명단은 봇 DB 단위 → 화이트라벨 클론 방엔 안 걸림 (클론은 DB 가 따로).
"""
from __future__ import annotations

import asyncio
import logging
import time

from telegram.constants import ChatMemberStatus as S
from telegram.error import TelegramError

from . import hooks, persist
from .db import register_schema
from .util import esc, mention

log = logging.getLogger(__name__)

GAP = 0.35            # 방마다 밴 사이 간격 (텔레그램 속도 제한)
CLAIM_SECONDS = 20    # 같은 '풀림'이 두 길(chat_member·입장)로 와도 다시 밴은 한 번
TTL = 30.0

register_schema("""
CREATE TABLE IF NOT EXISTS owner_bans (
    user_id INTEGER PRIMARY KEY,
    reason  TEXT NOT NULL DEFAULT '',
    by_id   INTEGER,
    ts      INTEGER NOT NULL
);
""")

_SET: set[int] | None = None
_AT = 0.0


async def banned_ids(db) -> set[int]:
    """명단 전체 (30초 캐시, add/remove 가 즉시 비움) — 메시지마다 불려서 DB 왕복을 안 만듦."""
    global _SET, _AT
    if _SET is None or time.monotonic() - _AT > TTL:
        _SET = {int(r["user_id"]) for r in await db._all("SELECT user_id FROM owner_bans")}
        _AT = time.monotonic()
    return _SET


def _clear() -> None:
    global _SET
    _SET = None


async def is_banned(db, user_id: int) -> bool:
    return int(user_id) in await banned_ids(db)


async def add(db, user_id: int, reason: str, by_id: int) -> None:
    await db._write("INSERT OR REPLACE INTO owner_bans(user_id, reason, by_id, ts) VALUES(?, ?, ?, ?)",
                    (int(user_id), (reason or "")[:200], by_id, int(time.time())))
    _clear()


async def remove(db, user_id: int) -> bool:
    if not await is_banned(db, user_id):
        return False
    await db._write("DELETE FROM owner_bans WHERE user_id=?", (int(user_id),))
    _clear()
    return True


async def listed(db) -> list:
    return await db._all("SELECT o.user_id, o.reason, o.ts, u.first_name, u.last_name, u.username FROM owner_bans o "
                         "LEFT JOIN users u ON u.user_id=o.user_id ORDER BY o.ts DESC")


async def entry(db, user_id: int) -> tuple[str, int | None]:
    """(사유, 건 오너 id)."""
    r = await db._one("SELECT reason, by_id FROM owner_bans WHERE user_id=?", (int(user_id),))
    return ((r["reason"] or "") if r else ""), (r["by_id"] if r else None)


async def rooms(db) -> list[int]:
    return [int(r["chat_id"]) for r in await db._all("SELECT chat_id FROM chats WHERE chat_id < 0 ORDER BY chat_id")]


def _detail(reason: str) -> str:
    return f"오너 밴 ({reason})" if reason else "오너 밴"


async def _ban_one(svc, bot, chat_id: int, user_id: int, reason: str, actor: int | None) -> str | None:
    """한 방에서 밴. 실패하면 이유 글자, 성공이면 None. mod.ban 이 mod_log 'ban' 한 줄을 남김.
    actor = 명단에 넣은 오너 (오너 결정이라 보호 멤버 관문·관리자 강등도 오너 우선권으로)."""
    try:
        await svc.mod.ban(bot, chat_id, user_id, actor or bot.id, _detail(reason))
        return None
    except TelegramError as e:
        return getattr(e, "message", str(e))
    except Exception as e:  # noqa: BLE001 — 관리자 보호·강등 불가 등 (AdminLocked …)
        return str(e) or type(e).__name__


async def ban_everywhere(svc, bot, user_id: int, reason: str, actor: int) -> tuple[int, list[tuple[int, str]]]:
    """모든 방에서 밴. (성공 수, [(방, 실패 이유)])."""
    ok, bad = 0, []
    for i, cid in enumerate(await rooms(svc.db)):
        if i and GAP:
            await asyncio.sleep(GAP)
        why = await _ban_one(svc, bot, cid, user_id, reason, actor)
        if why is None:
            ok += 1
        else:
            bad.append((cid, why))
    return ok, bad


async def unban_everywhere(svc, bot, user_id: int, actor_id: int) -> int:
    """모든 방에서 밴 풀기 (명단에서 먼저 빼고 부를 것 — 안 그러면 다시 밴됨). 푼 방 수."""
    n = 0
    for i, cid in enumerate(await rooms(svc.db)):
        if i and GAP:
            await asyncio.sleep(GAP)
        try:
            await svc.mod.unban(bot, cid, user_id, actor_id)
            n += 1
        except Exception:  # noqa: BLE001 — 봇이 나간 방·권한 없음 등은 건너뜀
            pass
    return n


async def _tell_owners(svc, bot, text: str) -> None:
    for oid in await svc.perms.owners():
        try:
            await bot.send_message(oid, text, parse_mode="HTML")
        except TelegramError:
            pass


async def _reban(svc, bot, chat_id: int, user, why: str) -> bool:
    """명단 사람을 이 방에서 다시 밴 (claim 으로 한 번만) + 오너 1:1. 밴했으면 True."""
    uid = user.id
    if not await persist.claim(svc.db, f"ownerban:{chat_id}:{uid}", CLAIM_SECONDS):
        return True
    reason, actor = await entry(svc.db, uid)
    err = await _ban_one(svc, bot, chat_id, uid, reason, actor)
    title = ""
    try:
        r = await svc.db._one("SELECT title FROM chats WHERE chat_id=?", (chat_id,))
        title = (r["title"] if r else "") or str(chat_id)
    except Exception:  # noqa: BLE001
        title = str(chat_id)
    name = (getattr(user, "full_name", "") or "").strip() or str(uid)
    who = mention(uid, name)
    if err:
        await _tell_owners(svc, bot, f"⛔ 오너 밴: {who}님이 <b>{esc(title)}</b>에서 {why} 다시 밴하려 했는데 실패했어요: "
                           f"{esc(err)} (봇 '사용자 차단' 권한 확인)")
        return False
    await _tell_owners(svc, bot, f"⛔ 오너 밴: {who}님이 <b>{esc(title)}</b>에서 {why} 소담이 바로 다시 밴했어요.")
    return True


async def on_status_change(context, cmu) -> None:
    """handlers.on_chat_member 이 멤버 상태 변경마다 부름. 명단 사람이 밴이 아닌 상태가 되면 다시 밴."""
    try:
        svc = context.bot_data["svc"]
        new = cmu.new_chat_member
        user = new.user
        if not await is_banned(svc.db, user.id):
            return
        if new.status in (S.BANNED, S.LEFT) and cmu.old_chat_member.status != S.BANNED:
            return                                   # 이미 막힘 / 스스로 나감 (밴 풀린 게 아님)
        by_id = getattr(getattr(cmu, "from_user", None), "id", None)
        if by_id == context.bot.id:
            return                                   # 소담이 만든 변화
        if by_id in await svc.perms.owners() and by_id != user.id:
            return                                   # 오너가 직접 앱에서 풂 → 이 방은 오너 뜻대로
        if new.status in (S.ADMINISTRATOR, S.OWNER):
            await _tell_owners(svc, context.bot, f"⛔ 오너 밴: {mention(user.id, user.full_name or str(user.id))}님이 "
                               f"관리자라서 밴을 못 걸어요 (방 {cmu.chat.id}). 강등해야 걸 수 있어요.")
            return
        why = "들어와서" if new.status in (S.MEMBER, S.RESTRICTED) else "누가 밴을 풀어서"
        await _reban(svc, context.bot, cmu.chat.id, user, why)
    except Exception:
        log.exception("ownerban on_status_change failed in %s", getattr(getattr(cmu, "chat", None), "id", "?"))


async def _on_join(svc, bot, chat_id: int, user) -> bool:
    if not await is_banned(svc.db, user.id):
        return False
    return await _reban(svc, bot, chat_id, user, "들어와서")


async def _on_message(svc, bot, msg, role) -> None:
    u = msg.from_user
    if u and await is_banned(svc.db, u.id):
        await _reban(svc, bot, msg.chat_id, u, "글을 써서")


hooks.add_member_join_hook(_on_join)
hooks.add_group_message_hook(_on_message)


# ── 명령 (오너만) ─────────────────────────────────────────
async def _answer(ctx, text: str) -> None:
    """그룹방에서 부르면 명령 글을 지우고 결과는 오너 1:1 로 (방에 흔적 안 남김). 1:1 이면 그대로 답."""
    if ctx.chat_id < 0:
        try:
            await ctx.msg.delete()
        except (TelegramError, AttributeError):
            pass
        try:
            await ctx.bot.send_message(ctx.user.id, text, parse_mode="HTML")
        except TelegramError:
            pass
        return
    await ctx.reply(text)


async def c_ownerban(ctx) -> None:
    from .commands import _target
    from .permissions import Role
    if ctx.role < Role.OWNER:
        return
    t = await _target(ctx, sanction=False, outside=True)
    if not t:
        return
    uid, name, rest = t
    if name.startswith("ID ") and (u := await ctx.svc.db._one(
            "SELECT first_name, last_name, username FROM users WHERE user_id=?", (uid,))):
        from .util import display_name
        name = display_name(u["first_name"], u["last_name"], u["username"]) or name
    if uid in await ctx.svc.perms.owners() or uid == ctx.bot.id:
        await _answer(ctx, "오너·소담 자신은 오너 밴을 걸 수 없어.")
        return
    reason = " ".join(rest).strip()
    await add(ctx.svc.db, uid, reason, ctx.user.id)
    n = len(await rooms(ctx.svc.db))
    await _answer(ctx, f"⛔ <b>{esc(name)}</b> (<code>{uid}</code>) 오너 밴 시작 — 방 {n}개. 끝나면 결과 알려줄게.")

    async def job():
        ok, bad = await ban_everywhere(ctx.svc, ctx.bot, uid, reason, ctx.user.id)
        lines = [f"⛔ <b>{esc(name)}</b> 오너 밴 끝: {ok}개 방 밴" + (f", {len(bad)}개 실패" if bad else "")]
        for cid, why in bad[:10]:
            lines.append(f"• <code>{cid}</code> — {esc(why[:80])}")
        if len(bad) > 10:
            lines.append(f"… 외 {len(bad) - 10}개")
        lines.append("앞으로 누가 풀거나 다시 들어와도 바로 다시 밴해.")
        try:
            await ctx.bot.send_message(ctx.user.id, "\n".join(lines), parse_mode="HTML")
        except TelegramError:
            pass
    persist.spawn(job())


async def c_ownerban_off(ctx) -> None:
    from .commands import _target
    from .permissions import Role
    if ctx.role < Role.OWNER:
        return
    t = await _target(ctx, sanction=False, outside=True)
    if not t:
        return
    uid, name, _ = t
    if not await remove(ctx.svc.db, uid):
        await _answer(ctx, f"<b>{esc(name)}</b> 님은 오너 밴 명단에 없어.")
        return
    await _answer(ctx, f"✅ <b>{esc(name)}</b> 오너 밴 해제 — 모든 방 밴 푸는 중.")

    async def job():
        n = await unban_everywhere(ctx.svc, ctx.bot, uid, ctx.user.id)
        try:
            await ctx.bot.send_message(ctx.user.id, f"✅ <b>{esc(name)}</b> {n}개 방에서 밴 풀었어.", parse_mode="HTML")
        except TelegramError:
            pass
    persist.spawn(job())


async def c_ownerban_list(ctx) -> None:
    from .permissions import Role
    from .util import display_name
    if ctx.role < Role.OWNER:
        return
    rows = await listed(ctx.svc.db)
    if not rows:
        await _answer(ctx, "오너 밴 명단이 비어 있어. <code>.오너밴 @아이디 사유</code>")
        return
    lines = [f"⛔ <b>오너 밴 명단</b> ({len(rows)}명)"]
    for r in rows[:50]:
        nm = display_name(r["first_name"], r["last_name"], r["username"]) if r["first_name"] or r["username"] else str(r["user_id"])
        day = time.strftime("%m-%d", time.localtime(r["ts"]))
        lines.append(f"• {esc(nm)} (<code>{r['user_id']}</code>) {day}" + (f" — {esc(r['reason'])}" if r["reason"] else ""))
    await _answer(ctx, "\n".join(lines))


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu→panels 순환 피함)."""
    from . import commands
    from .permissions import Role
    if any(c.fn is c_ownerban for c in commands.COMMANDS):
        return
    cmds = [
        commands.Cmd(("오너밴", "전방밴", "전체밴"), c_ownerban, Role.OWNER, usage="@아이디|ID|답장 [사유]",
                     help="소담이 있는 모든 방에서 밴 + 누가 풀어도 다시 밴 (오너)", group="오너", dm_ok=True),
        commands.Cmd(("오너밴해제", "전방밴해제"), c_ownerban_off, Role.OWNER, usage="@아이디|ID|답장",
                     help="오너 밴 풀기 — 모든 방 (오너)", group="오너", dm_ok=True),
        commands.Cmd(("오너밴목록",), c_ownerban_list, Role.OWNER,
                     help="오너 밴 명단 (오너)", group="오너", dm_ok=True),
    ]
    for cmd in cmds:
        commands.COMMANDS.append(cmd)
        for nm in cmd.names:
            commands._INDEX.setdefault(nm.lower(), cmd)
