"""⛔ 오너 밴 버튼 화면 (오너 1:1 전용). 동작은 sodam/ownerban.py.

메인 ⛔(m:obn) = 명단 · [➕ 추가](m:obna → 글자 입력 '@아이디 사유' / 'ID 사유') · 🗑 누르면 확인(m:obnq) → 해제(m:obnx).
"""
from __future__ import annotations

import re
import time

from telegram import Message

from .. import menu, namehist, ownerban
from ..menu import OWNER, B, PanelCtx, Route, Screen
from ..util import display_name, esc, to_int

NOT_OWNER = Screen("오너만 쓸 수 있어요.", menu._kb([[B("⬅️ 처음으로", "m:home")]]))


async def _is_owner(c: PanelCtx) -> bool:
    return c.uid in await c.svc.perms.owners()


def _name(r) -> str:
    if r["first_name"] or r["username"]:
        return display_name(r["first_name"], r["last_name"], r["username"])
    return f"ID {r['user_id']}"


async def s_obn(c: PanelCtx) -> Screen:
    if not await _is_owner(c):
        return NOT_OWNER
    rows = await ownerban.listed(c.svc.db)
    n = len(await ownerban.rooms(c.svc.db))
    lines = ["⛔ <b>오너 밴</b>",
             f"여기 넣은 사람은 소담이 있는 <b>모든 방({n}개)</b>에서 밴돼요. 관리자가 풀어도, 다시 들어와도 바로 다시 밴하고 "
             "1:1 로 알려 줘요. 클론봇 방도 30초 안에 같이 걸려요.",
             "방에는 아무 글도 안 뜨고, 방 관리 기록에 '오너 밴 (사유)' 한 줄만 남아요.", ""]
    kb: list = [[B("➕ 추가", "m:obna")]]
    if rows:
        lines.append(f"명단 {len(rows)}명 — 풀 사람을 누르세요:")
        for r in rows[:30]:
            day = time.strftime("%m-%d", time.localtime(r["ts"]))
            lines.append(f"• {esc(_name(r))} (<code>{r['user_id']}</code>) {day}"
                         + (f" — {esc(r['reason'])}" if r["reason"] else ""))
            kb.append([B(f"🗑 {_name(r)[:24]}", f"m:obnq:{r['user_id']}")])
    else:
        lines.append("아직 아무도 없어요.")
    kb.append([B("⬅️ 처음으로", "m:home")])
    return Screen("\n".join(lines), menu._kb(kb))


async def r_add(c: PanelCtx) -> Screen:
    if not await _is_owner(c):
        return NOT_OWNER
    c.svc.inputs[c.uid] = menu.PendingInput("obnadd", 0)
    return Screen("⛔ 밴할 사람을 보내 줘: <code>@아이디 사유</code> 또는 <code>숫자ID 사유</code> (사유는 없어도 돼).\n"
                  "그만두려면 <code>취소</code>.", menu._kb([[B("❌ 취소", "m:obn")]]))


async def _resolve(c: PanelCtx, raw: str) -> tuple[int, str] | None:
    n = to_int(raw)
    if n and n > 0:
        u = await c.svc.db._one("SELECT user_id, first_name, last_name, username FROM users WHERE user_id=?", (n,))
        return n, (_name(u) if u else f"ID {n}")
    handle = raw.lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{4,32}", handle):
        u = await c.svc.db._one("SELECT user_id, first_name, last_name, username FROM users "
                                "WHERE username=? COLLATE NOCASE", (handle,))
        if u:
            return u["user_id"], _name(u)
        uid, _ = await namehist.resolve_remote(c.svc, "@" + handle, c.uid)
        if uid:
            return uid, "@" + handle
    return None


async def i_add(c: PanelCtx, msg: Message) -> tuple[bool, str]:
    if not await _is_owner(c):
        return False, "오너만 쓸 수 있어요."
    parts = (msg.text or "").strip().split(None, 1)
    if not parts:
        return False, "<code>@아이디 사유</code> 처럼 보내 줘."
    found = await _resolve(c, parts[0])
    if not found:
        return False, f"'{esc(parts[0])}' 를 못 찾았어. @아이디나 숫자 ID 로 다시 보내 줘."
    uid, name = found
    reason = parts[1].strip() if len(parts) > 1 else ""
    return True, await ownerban.start_ban(c.svc, c.bot, uid, name, reason, c.uid)


async def s_confirm(c: PanelCtx) -> Screen:
    if not await _is_owner(c):
        return NOT_OWNER
    uid = to_int(c.arg(0))
    if not uid or not await ownerban.is_banned(c.svc.db, uid):
        return await s_obn(c)
    return Screen(f"<code>{uid}</code> 오너 밴을 풀까요? 모든 방에서 밴이 풀려요.",
                  menu._kb([[B("✅ 풀기", f"m:obnx:{uid}"), B("❌ 아니", "m:obn")]]))


async def r_remove(c: PanelCtx) -> Screen:
    if not await _is_owner(c):
        return NOT_OWNER
    uid = to_int(c.arg(0))
    if uid:
        u = await c.svc.db._one("SELECT user_id, first_name, last_name, username FROM users WHERE user_id=?", (uid,))
        text = await ownerban.start_unban(c.svc, c.bot, uid, _name(u) if u else f"ID {uid}", c.uid)
        s = await s_obn(c)
        return Screen(text + "\n\n" + s.text, s.kb)
    return await s_obn(c)


menu.register_main(94, "obn", "⛔ 오너 밴", OWNER)
menu.register_route("obn", Route(s_obn, OWNER, scoped=False))
menu.register_route("obna", Route(r_add, OWNER, scoped=False))
menu.register_route("obnq", Route(s_confirm, OWNER, scoped=False))
menu.register_route("obnx", Route(r_remove, OWNER, scoped=False))
menu.register_input("obnadd", "", "obn", i_add, s_obn, need=OWNER)
