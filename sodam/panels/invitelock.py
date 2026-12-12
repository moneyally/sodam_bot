"""🔐 봇 초대 차단 화면 + 콜백 (오너 전용). 동작·명령·리치 표는 sodam/invitelock.py.

메인 🔐(m:ivl) = 요약 + 🗑 빼기 + [📋 표로 보기]. 표(네이티브 리치)는 이전/다음/닫기(iblk 콜백).
[봇 초대] 알림의 [🚫 이 사람/이 방 차단] 원클릭(invitelock.offer_kb, handlers 가 붙임).
오너 전용이라 AI 도구는 없음(대화 속 지시로 못 켜고 못 끔).
"""
from __future__ import annotations

from telegram.error import TelegramError

from .. import hooks, invitelock, menu
from ..menu import OWNER, B, PanelCtx, Route, Screen


# ── 오너 메인 화면 ─────────────────────────────────────────
async def s_ivl(c: PanelCtx) -> Screen:
    db = c.svc.db
    rows = await invitelock.listed(db)
    lines = ["🔐 <b>봇 초대 차단</b>",
             "여기 있는 <b>사람(아이디)·방(방ID)</b>이 봇을 넣으면, 봇이 한 줄 남기고 바로 나가고 체험도 안 생겨요.",
             "<i>체험 농사(방 버리고 새로 파서 또 3일) 악용 방지.</i>",
             f"\n지금 <b>{len(rows)}개</b> 차단 중."]
    kb: list = []
    if rows:
        kb.append([B("📋 표로 보기 (이전/다음)", "iblk:open")])
        lines.append("\n뺄 대상을 누르세요:")
        for r in rows[:15]:
            kind, val = r["kind"], int(r["value"])
            tag = "👤" if kind == "user" else "🏠"
            kb.append([B(f"🗑 {tag} {await invitelock.label(db, kind, val)}", f"m:ivlx:{kind}:{val}")])
    lines += ["\n➕ <b>추가</b>: <code>.초대차단 123456789</code>(사람) · <code>.초대차단 -100…</code>(방) · 그 사람 글에 답장",
              "또는 <b>[봇 초대]</b> 알림의 [🚫 차단] 버튼 한 번."]
    kb.append([B("⬅️ 처음으로", "m:home")])
    return Screen("\n".join(lines), menu._kb(kb))


async def s_ivlx(c: PanelCtx) -> Screen:
    kind, raw = c.arg(0), c.arg(1)
    v = invitelock.as_int(raw)
    if kind in ("user", "room") and v is not None:
        await invitelock.remove(c.svc.db, kind, v)
    return await s_ivl(c)


menu.register_main(94, "ivl", "🔐 봇 초대 차단", OWNER)
menu.register_route("ivl", Route(s_ivl, OWNER, scoped=False))
menu.register_route("ivlx", Route(s_ivlx, OWNER, scoped=False))


# ── 리치 표·원클릭 차단 콜백 (iblk:open/nav/close/bu/br) ──────────
async def on_cb(svc, bot, q, parts) -> None:
    if q.from_user.id not in await svc.perms.owners():
        await q.answer("오너 전용이에요.", show_alert=True)
        return
    action = parts[0] if parts else ""
    chat_id = q.message.chat_id if q.message else q.from_user.id
    if action == "open":
        await q.answer()
        await invitelock.send_block_table(svc, bot, chat_id, 0)
    elif action == "nav":
        await q.answer()
        page = invitelock.as_int(parts[1]) if len(parts) > 1 else 0
        try:
            await q.message.delete()
        except TelegramError:
            pass
        await invitelock.send_block_table(svc, bot, chat_id, page or 0)
    elif action == "close":
        await q.answer("닫았어요.")
        try:
            await q.message.delete()
        except TelegramError:
            pass
    elif action in ("bu", "br"):   # 원클릭 차단: bu=사람, br=방
        v = invitelock.as_int(parts[1]) if len(parts) > 1 else None
        if v is None:
            await q.answer("잘못된 값이에요.", show_alert=True)
            return
        kind = "user" if action == "bu" else "room"
        await invitelock.add(svc.db, kind, v, q.from_user.id)
        disp = await invitelock.label(svc.db, kind, v)
        await q.answer(f"🚫 초대 차단했어요: {disp}", show_alert=True)
        try:   # 누른 버튼은 비활성화 (중복 방지)
            await q.edit_message_reply_markup(reply_markup=None)
        except TelegramError:
            pass
    else:
        await q.answer()


hooks.add_callback_handler("iblk", on_cb)
