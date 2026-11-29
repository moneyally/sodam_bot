"""🪙 채팅 적립·상점 화면·명령·버튼·틱·AI 도구. 동작은 sodam/reward.py. 2026-11-29 오너·뉴월드.

방: .적립(내 포인트) · .상점(환전) · .적립순위 · (관리자) .적립설정 · .적립지급/.적립차감
버튼: rw:pick/buy/x(상점 구매, 본인만) · rwp:<방>:<주문>:done|refund(방장 1:1 지급/반려) · m:rwdel(품목 삭제)
허브: m:rwd — 켜기·구간·누적·주간게이트·최소환전·상점 품목 등록/삭제
AI 도구 reward(balance/shop/rank) — '내 적립 얼마', '상점 열어줘', '적립 순위'. 지급은 명령만(돈이라 AI 안 줌).
자정 틱: 어제 채팅 집계 → 하루 보상 + 통합 누적 자동 적립 (각 방, 이용 중인 방만).
"""
from __future__ import annotations

import logging
import random
import re
import time
from datetime import datetime, timedelta

from telegram import ReplyParameters
from telegram.error import Forbidden, TelegramError

from .. import hooks, menu, reward, tools, util
from ..menu import B, HubItem, PanelCtx, Route, Screen
from ..permissions import Role
from ..util import esc, mention

log = logging.getLogger(__name__)
NOTIFY_ADMINS = 5
PICK_GAP = 3.0                      # 같은 사람 상점 연타 간격(초)
_pick_at: dict[tuple, float] = {}   # (chat, uid) → 마지막 pick 시각 (메모리 — 재시작 무관, 도배 방지용)

menu.register_toggle("reward_enabled", "rwd")
menu.register_toggle("reward_random_on", "rwd")
menu.register_preset("reward_cumul_each", [("0", "누적 끔"), ("5000", "5천개"), ("10000", "1만개"), ("20000", "2만개")], "rwd")
menu.register_preset("reward_cumul_points", [("0", "0p"), ("1000", "1천p"), ("5000", "5천p"), ("10000", "1만p")], "rwd")
menu.register_preset("reward_week_min", [("0", "제한 없음"), ("500", "주 500"), ("1000", "주 1천"), ("3000", "주 3천")], "rwd")
menu.register_preset("reward_min_cashout", [("0", "제한 없음"), ("5000", "5천p"), ("9000", "9천p"), ("50000", "5만p")], "rwd")
menu.register_preset("reward_random_pct", [("1", "1%"), ("2", "2%"), ("5", "5%"), ("10", "10%")], "rwd")
menu.register_preset("reward_random_points", [("50", "50p"), ("100", "100p"), ("150", "150p"), ("200", "200p")], "rwd")
menu.register_preset("reward_random_gap", [("0", "제한 없음"), ("5", "5분"), ("10", "10분"), ("30", "30분")], "rwd")

# 🎁 실시간 랜덤 포인트 쿨다운·안내 (메모리 — 재시작 무관, 돈 안전은 당첨 간격 gap 이 책임)
_random_at: dict[tuple, float] = {}    # (chat, uid) → 마지막 당첨 monotonic
_random_say: dict[int, float] = {}     # chat → 마지막 당첨 안내 monotonic (도배 방지)
RANDOM_ANNOUNCE_GAP = 2.5


# ── 방에 올리기 (지워진 글에 답장해도 보냄) ────────────────
async def _post(bot, chat_id: int, text: str, reply_to: int | None = None, **kw) -> object | None:
    rp = ReplyParameters(message_id=reply_to, allow_sending_without_reply=True) if reply_to else None
    try:
        return await bot.send_message(chat_id, text, parse_mode="HTML", reply_parameters=rp, **kw)
    except TelegramError as e:
        log.warning("적립 글 보내기 실패 %s: %s", chat_id, e)
        return None


def _kind_label(kind: str) -> str:
    return reward.KINDS.get(kind, "🏪 상품")


async def shop_screen(svc, chat_id: int) -> tuple[str, object | None]:
    """상점 품목 목록 + 신청 버튼 (방에 올릴 글·키보드)."""
    s = await svc.db.get_settings(chat_id)
    if not s.get("reward_enabled"):
        return "이 방은 적립·상점이 꺼져 있어요. (관리자: ⚙️ 설정 → 🪙 적립·상점)", None
    its = await reward.items(svc.db, chat_id)
    if not its:
        return "🏪 상점에 아직 품목이 없어요. (관리자가 ⚙️ 설정 → 🪙 적립·상점 에서 등록)", None
    rows = [[B(f"{_kind_label(i['kind'])} {i['name']} · {int(i['cost']):,}p", f"rw:pick:{i['id']}")] for i in its]
    min_cash = int(s.get("reward_min_cashout") or 0)
    wk = int(s.get("reward_week_min") or 0)
    tail = []
    if min_cash:
        tail.append(f"최소 {min_cash:,}p")
    if wk:
        tail.append(f"주간 채팅 {wk:,}개↑")
    note = (" (" + " · ".join(tail) + ")") if tail else ""
    text = ("🏪 <b>상점</b> — 쌓인 포인트로 바꿔요" + note + "\n포인트는 <code>.적립</code> 으로 확인. 신청하면 방장이 확인하고 직접 보내 드려요.")
    return text, menu._kb(rows)


async def balance_text(svc, chat_id: int, user) -> str:
    bal = await reward.balance(svc.db, chat_id, user.id)
    wk = await reward.weekly_chats(svc, chat_id, user.id)
    s = await svc.db.get_settings(chat_id)
    name = mention(user.id, user.first_name or "멤버")
    line = f"🪙 {name}님 적립 포인트 <b>{bal:,}p</b> · 이번 주 채팅 {wk:,}개"
    if not s.get("reward_enabled"):
        return line + "\n<i>(지금 적립은 꺼져 있어요)</i>"
    tiers = reward.parse_tiers(s.get("reward_daily_tiers"))
    hint = " · ".join(f"{m:,}개↑ {p:,}p" for m, p in tiers) if tiers else ""
    return line + (f"\n하루 보상: {hint}" if hint else "")


async def rank_text(svc, chat_id: int) -> str:
    rows = await reward.top_points(svc.db, chat_id, 10)
    if not rows:
        return "🪙 아직 적립 포인트가 없어요. 채팅하면 쌓여요!"
    from ..util import display_name
    out = ["🪙 <b>적립 포인트 순위</b>"]
    for i, r in enumerate(rows, 1):
        badge = {1: "🥇", 2: "🥈", 3: "🥉"}.get(i, f"{i}.")
        out.append(f"{badge} {esc(display_name(r['first_name'], None, r['username']))} — {int(r['points']):,}p")
    return "\n".join(out)


# ── 상점 버튼 (rw:) ───────────────────────────────────────
async def on_button(svc, bot, q, parts) -> None:
    act = parts[0] if parts else ""
    if act == "pick":
        await _on_pick(svc, bot, q, parts)
    elif act == "buy":
        await _on_buy(svc, bot, q, parts)
    elif act == "x":
        await _on_cancel(svc, bot, q, parts)
    else:
        await q.answer()


async def _on_pick(svc, bot, q, parts) -> None:
    """상점 품목 탭 → 본인용 확인 카드 (한 번 더 눌러야 차감)."""
    if not q.message or len(parts) < 2:
        await q.answer()
        return
    chat_id, uid = q.message.chat.id, q.from_user.id
    now = time.monotonic()
    if now - _pick_at.get((chat_id, uid), 0) < PICK_GAP:
        await q.answer("잠깐만요, 천천히요 🙂", show_alert=False)
        return
    _pick_at[(chat_id, uid)] = now
    try:
        item_id = int(parts[1])
    except ValueError:
        await q.answer()
        return
    item = await reward.get_item(svc.db, chat_id, item_id)
    if not item:
        await q.answer("없는 품목이에요.", show_alert=True)
        return
    s = await svc.db.get_settings(chat_id)
    why = await reward.why_cant_buy(svc, chat_id, uid, item, s)
    if why:
        await q.answer(util.html_plain(why)[:190], show_alert=True)
        return
    await q.answer()
    name = mention(uid, q.from_user.first_name or "멤버")
    text = (f"💱 {name}님 — <b>{esc(item['name'])}</b> {_kind_label(item['kind'])}\n"
            f"필요 포인트 <b>{int(item['cost']):,}p</b> · 신청하면 포인트가 바로 차감되고 방장이 확인해요.")
    kb = menu._kb([[B("✅ 신청", f"rw:buy:{item_id}:{uid}"), B("❌ 취소", f"rw:x:{uid}")]])
    await _post(bot, chat_id, text, q.message.message_id, reply_markup=kb)


async def _on_cancel(svc, bot, q, parts) -> None:
    if len(parts) >= 2 and str(q.from_user.id) != parts[1]:
        await q.answer("본인 것만요.", show_alert=True)
        return
    await q.answer("취소했어요")
    try:
        await q.edit_message_text("❌ 취소했어요", parse_mode="HTML")
    except (TelegramError, AttributeError):
        pass


async def _on_buy(svc, bot, q, parts) -> None:
    """확인 카드 ✅ 신청 → 즉시 차감 + 방장 1:1 알림. 본인만."""
    if len(parts) < 3 or str(q.from_user.id) != parts[2]:
        await q.answer("본인만 신청할 수 있어요.", show_alert=True)
        return
    if not q.message:
        await q.answer()
        return
    chat_id = q.message.chat.id
    try:
        item_id = int(parts[1])
    except ValueError:
        await q.answer()
        return
    item = await reward.get_item(svc.db, chat_id, item_id)
    if not item:
        await q.answer("없는 품목이에요.", show_alert=True)
        return
    s = await svc.db.get_settings(chat_id)
    why = await reward.why_cant_buy(svc, chat_id, q.from_user.id, item, s)
    if why:
        await q.answer(util.html_plain(why)[:190], show_alert=True)
        return
    ok, order_id, left = await reward.buy(svc.db, chat_id, q.from_user.id, item)
    if not ok:
        await q.answer("포인트가 모자라요 (방금 바뀌었을 수 있어요).", show_alert=True)
        return
    await q.answer("✅ 신청 완료")
    try:
        await q.edit_message_text(
            f"✅ <b>{esc(item['name'])}</b> 환전 신청 완료 — 방장이 확인하고 보내 드려요.\n"
            f"남은 포인트 <b>{left:,}p</b>", parse_mode="HTML")
    except (TelegramError, AttributeError):
        pass
    await _notify_admins(svc, bot, chat_id, q.from_user, order_id, item, left)


async def _notify_admins(svc, bot, chat_id: int, user, order_id: int, item, left: int) -> None:
    title = ""
    try:
        row = await svc.db._one("SELECT title FROM chats WHERE chat_id=?", (chat_id,))
        title = (row["title"] if row else "") or ""
    except Exception:
        pass
    try:
        admins = [u.id for u in await svc.perms.admin_users(bot, chat_id) if not getattr(u, "is_bot", False)][:NOTIFY_ADMINS]
    except TelegramError:
        admins = []
    who = f"{esc(user.first_name or '?')}" + (f" @{esc(user.username)}" if getattr(user, "username", None) else "") + f" (ID {user.id})"
    body = (f"🪙 <b>환전 신청</b> — {esc(title) or chat_id}\n신청자: {who}\n"
            f"품목: <b>{esc(item['name'])}</b> {_kind_label(item['kind'])}\n"
            f"차감: <b>{int(item['cost']):,}p</b> (남은 {left:,}p)\n\n"
            "실제로 보낸 뒤 [✅ 지급완료] 를, 안 줄 거면 [❌ 반려(환불)] 를 눌러 주세요.")
    kb = menu._kb([[B("✅ 지급완료", f"rwp:{chat_id}:{order_id}:done"),
                    B("❌ 반려(환불)", f"rwp:{chat_id}:{order_id}:refund")]])
    sent = 0
    for aid in admins:
        try:
            await bot.send_message(aid, body, parse_mode="HTML", reply_markup=kb)
            sent += 1
        except Forbidden:
            continue
        except TelegramError as e:
            log.warning("환전 신청 관리자 알림 실패 %s: %s", aid, e)
    if not sent:
        await _post(bot, chat_id, "📮 관리자님, 환전 신청이 왔는데 1:1 로 못 보냈어요 → "
                                  f"@{bot.username} 와 1:1 을 열어 주세요.")


# ── 방장 1:1 지급/반려 버튼 (rwp:) ────────────────────────
async def on_paid(svc, bot, q, parts) -> None:
    """rwp:<방>:<주문>:done|refund — 그 방 텔레그램 관리자만."""
    if len(parts) < 3:
        await q.answer()
        return
    try:
        chat_id, order_id = int(parts[0]), int(parts[1])
    except ValueError:
        await q.answer()
        return
    status = "refunded" if parts[2] == "refund" else "done"
    try:
        admin = await svc.perms.is_tg_admin(bot, chat_id, q.from_user.id)
    except TelegramError:
        admin = False
    if not admin:
        await q.answer("그 방 관리자만 누를 수 있어요.", show_alert=True)
        return
    ok, buyer = await reward.mark_order(svc.db, chat_id, order_id, q.from_user.id, status)
    if not ok:
        await q.answer("이미 처리된 신청이에요.")
        return
    label = "✅ 지급 완료로 표시했어요" if status == "done" else "❌ 반려 + 포인트 환불했어요"
    await q.answer(label)
    try:
        base = getattr(q.message, "text_html", None) or "🪙 환전 신청"
        await q.edit_message_text(base + f"\n\n{label}", parse_mode="HTML")
    except (TelegramError, AttributeError):
        pass
    if buyer:                                  # 신청자에게 1:1 로 한 줄 (막혀 있으면 조용히 넘어감)
        msg = "🪙 환전 신청이 처리됐어요 — 지급 완료!" if status == "done" else "🪙 환전 신청이 반려돼서 포인트를 돌려드렸어요."
        try:
            await bot.send_message(buyer, msg)
        except TelegramError:
            pass


# ── 명령 ──────────────────────────────────────────────────
async def c_balance(ctx) -> None:
    if ctx.chat_id > 0:
        await ctx.reply("적립 포인트는 그룹방에서 쌓여요. 방에서 <code>.적립</code> 해 보세요.")
        return
    await _post(ctx.bot, ctx.chat_id, await balance_text(ctx.svc, ctx.chat_id, ctx.user), ctx.msg.message_id)


async def c_shop(ctx) -> None:
    if ctx.chat_id > 0:
        await ctx.reply("상점은 그룹방에서 열려요.")
        return
    text, kb = await shop_screen(ctx.svc, ctx.chat_id)
    await _post(ctx.bot, ctx.chat_id, text, ctx.msg.message_id, reply_markup=kb)


async def c_rank(ctx) -> None:
    if ctx.chat_id > 0:
        await ctx.reply("적립 순위는 그룹방에서요.")
        return
    await ctx.reply(await rank_text(ctx.svc, ctx.chat_id))


async def c_setup(ctx) -> None:
    from ..commands import _private_notice
    await _private_notice(ctx, "🪙 적립·상점 설정은 소담 1:1 → ⚙️ 설정 → <b>🪙 적립·상점</b> 에서 바꿔요.\n"
                               "(켜기 · 하루 보상 구간 · 통합 누적 · 상점 품목 등록)", seconds=20)


async def _adjust(ctx, sign: int) -> None:
    from ..commands import _target
    t = await _target(ctx, sanction=False, outside=False)
    if not t:
        return
    uid, name, rest = t
    amt = util.to_int(rest[0]) if rest else None
    if not amt or amt <= 0:
        await ctx.reply("얼마를 줄지/뺄지 숫자로: <code>.적립지급 @아이디 5000</code>")
        return
    new = await reward._credit(ctx.svc.db, ctx.chat_id, uid, sign * amt, "admin", str(ctx.user.id))
    verb = "지급" if sign > 0 else "차감"
    await ctx.reply(f"🪙 <b>{esc(name)}</b> 님 {amt:,}p {verb} — 지금 {new:,}p")


async def c_give(ctx) -> None:
    await _adjust(ctx, +1)


async def c_take(ctx) -> None:
    await _adjust(ctx, -1)


def register_commands() -> None:
    from .. import commands
    cmds = [
        commands.Cmd(("적립", "적립포인트", "내적립"), c_balance, help="내 적립 포인트·이번 주 채팅 수", group="적립·상점"),
        commands.Cmd(("상점", "샵", "환전"), c_shop, help="쌓인 포인트로 쿠폰·코인 환전 신청", group="적립·상점"),
        commands.Cmd(("적립순위", "적립랭킹"), c_rank, help="적립 포인트 순위", group="적립·상점"),
        commands.Cmd(("적립설정", "적립이벤트"), c_setup, Role.ADMIN, help="적립·상점 설정 (관리자)", group="적립·상점"),
        commands.Cmd(("적립지급",), c_give, Role.ADMIN, usage="@아이디 N", help="적립 포인트 지급 (관리자)", group="적립·상점"),
        commands.Cmd(("적립차감",), c_take, Role.ADMIN, usage="@아이디 N", help="적립 포인트 차감 (관리자)", group="적립·상점"),
    ]
    for cmd in cmds:
        if any(c.fn is cmd.fn for c in commands.COMMANDS):
            continue
        commands.COMMANDS.append(cmd)
        for name in cmd.names:
            commands._INDEX.setdefault(name.lower(), cmd)


# ── 관리자 화면 (허브 m:rwd) ──────────────────────────────
async def s_reward(c: PanelCtx) -> Screen:
    s = await c.svc.db.get_settings(c.cid)
    tiers = reward.parse_tiers(s.get("reward_daily_tiers"))
    tier_s = " · ".join(f"{m:,}개↑ {p:,}p" for m, p in tiers) if tiers else "없음"
    its = await reward.items(c.svc.db, c.cid)
    each, cpts = int(s.get("reward_cumul_each") or 0), int(s.get("reward_cumul_points") or 0)
    cumul = f"{each:,}개마다 {cpts:,}p" if each and cpts else "꺼짐"
    rtab = reward.parse_weights(s.get("reward_random_table"))
    rpoints = int(s.get("reward_random_points") or 0)
    amt_s = (" · ".join(f"{a:,}p({w})" for a, w in rtab)) if len(rtab) > 1 else f"{rpoints:,}p"
    rand = (f"✅ 확률 {int(s.get('reward_random_pct') or 0)}% · 금액 {amt_s} · 간격 {int(s.get('reward_random_gap') or 0)}분"
            if s.get("reward_random_on") else "❌ 꺼짐")
    lines = ["🪙 <b>채팅 적립 · 상점</b>",
             "채팅 많이 치면 포인트가 자동으로 쌓이고, 상점에서 쿠폰·코인으로 바꿔요. <b>게임 포인트랑 별개</b>라 게임으로 딴 건 환전 안 돼요. "
             "지급은 <b>방장이 직접</b> (봇은 집계·알림만).",
             "", f"지금: <b>{'✅ 켜짐' if s.get('reward_enabled') else '❌ 꺼짐'}</b>",
             f"하루 보상: <b>{tier_s}</b>",
             f"통합 누적: <b>{cumul}</b>",
             f"🎁 랜덤 포인트(채팅 치다가 뜸): <b>{rand}</b>",
             f"상점: 주간 채팅 <b>{int(s.get('reward_week_min') or 0):,}개</b> 이상 · 최소 환전 <b>{int(s.get('reward_min_cashout') or 0):,}p</b>",
             f"품목 <b>{len(its)}개</b>" + (("\n" + "\n".join(f"• {_kind_label(i['kind'])} {esc(i['name'])} — {int(i['cost']):,}p" for i in its[:12])) if its else "")]
    rows = menu._toggle_rows(s, c.cid, ["reward_enabled"]) + [
        [B("✏️ 하루 보상 구간", f"m:in:{c.cid}:rwtiers")],
        menu._preset_row(s, c.cid, "reward_cumul_each"), menu._preset_row(s, c.cid, "reward_cumul_points")]
    rows += menu._toggle_rows(s, c.cid, ["reward_random_on"]) + [
        menu._preset_row(s, c.cid, "reward_random_pct"), menu._preset_row(s, c.cid, "reward_random_points"),
        menu._preset_row(s, c.cid, "reward_random_gap"),
        [B("✏️ 여러 금액 가중치 (고급)", f"m:in:{c.cid}:rwrand")],
        menu._preset_row(s, c.cid, "reward_week_min"), menu._preset_row(s, c.cid, "reward_min_cashout"),
        [B("➕ 상점 품목 추가", f"m:in:{c.cid}:rwadd")]]
    rows += [[B(f"🗑 {i['name']} ({int(i['cost']):,}p)", f"m:rwdel:{c.cid}:{i['id']}")] for i in its[:10]]
    rows.append(menu._back(c.cid))
    return Screen("\n".join(lines)[:3900], menu._kb(rows))


async def s_delitem(c: PanelCtx) -> Screen:
    iid = util.to_int(c.arg(0))
    if iid:
        await reward.remove_item(c.svc.db, c.cid, iid)
    return await s_reward(c)


async def in_tiers(c: PanelCtx, msg) -> tuple[bool, str]:
    try:
        v = reward.valid_tiers(msg.text or "")
    except ValueError as e:
        return False, f"❌ {e}"
    await c.svc.db.set_setting(c.cid, "reward_daily_tiers", v)
    tiers = reward.parse_tiers(v)
    return True, "✅ 하루 보상: " + " · ".join(f"{m:,}개↑ {p:,}p" for m, p in tiers)


_KIND_WORDS = {"쿠폰": "coupon", "배달쿠폰": "coupon", "배민": "coupon", "배쿠": "coupon",
               "기프티콘": "gifticon", "기프트": "gifticon", "테더": "usdt", "usdt": "usdt", "코인": "usdt",
               "이체": "transfer", "계좌": "transfer", "현금": "transfer"}


async def in_rand(c: PanelCtx, msg) -> tuple[bool, str]:
    """랜덤 포인트 금액·가중치 '포인트:가중치' → 저장. 예: 50:80, 100:15, 1000:5."""
    try:
        v = reward.valid_weights(msg.text or "")
    except ValueError as e:
        return False, f"❌ {e}"
    await c.svc.db.set_setting(c.cid, "reward_random_table", v)
    tab = reward.parse_weights(v)
    return True, "✅ 랜덤 포인트: " + " · ".join(f"{a:,}p({w})" for a, w in tab)


async def in_additem(c: PanelCtx, msg) -> tuple[bool, str]:
    """'이름 | 가격 | 종류' → 품목 등록. 예: 배달쿠폰 1만원 | 9000 | 쿠폰."""
    raw = (msg.text or "").strip()
    bits = [b.strip() for b in raw.split("|")]
    if len(bits) < 3:
        return False, "❌ <code>이름 | 가격(포인트) | 종류</code> 로 보내 주세요.\n예: <code>배달쿠폰 1만원 | 9000 | 쿠폰</code>\n종류: 쿠폰·기프티콘·테더·이체"
    name = bits[0][:40]
    cost = util.to_int(bits[1])
    kind = _KIND_WORDS.get(bits[2].replace(" ", "").lower())
    if not name or not cost or cost <= 0:
        return False, "❌ 이름과 가격(포인트, 숫자)을 확인해 주세요."
    if not kind:
        return False, "❌ 종류는 쿠폰·기프티콘·테더·이체 중 하나로 써 주세요."
    iid = await reward.add_item(c.svc.db, c.cid, name, cost, kind)
    if not iid:
        return False, "❌ 등록 실패 (품목이 너무 많거나 값이 잘못됨)."
    return True, f"✅ <b>{esc(name)}</b> {_kind_label(kind)} — {cost:,}p 등록했어요."


# ── 자정 적립 틱 (각 방, 이용 중인 방만) + 정리 ───────────
_last = {"grant": "", "prune": 0.0}


async def _tick(svc, bot) -> None:
    tz = svc.cfg.tz
    now = datetime.now(tz)
    today = now.strftime("%Y-%m-%d")
    # 하루 보상·누적: 자정 지나면 '어제' 치 한 번 (전역 1회 claim = DB 카운터라 재시작·여러 프로세스 안전)
    if _last["grant"] != today:
        try:
            first = await svc.db.bump(today, 0, "reward_grant")   # == 1 이면 오늘 처음
        except Exception:
            first = 2
        _last["grant"] = today
        if first == 1:
            ymd = (now - timedelta(days=1)).strftime("%Y-%m-%d")
            since, until = util.day_start(tz, 1), util.day_start(tz, 0)
            billing = getattr(svc, "billing", None)
            for chat in await reward.enabled_rooms(svc.db):
                try:
                    if billing is not None and not await billing.active(chat):
                        continue
                    n = await reward.grant_daily(svc, chat, ymd, since, until)
                    if n:
                        log.info("적립 하루 보상 방=%s %s 명", chat, n)
                except Exception:
                    log.exception("적립 하루 보상 실패 방=%s", chat)
    t = time.time()
    if t - _last["prune"] >= 3600:
        _last["prune"] = t
        try:
            await reward.prune(svc.db, t)
        except Exception:
            pass


# ── 🎁 실시간 랜덤 포인트 (채팅 치다가 가중치 랜덤으로 뜸) ──
async def _on_message(svc, bot, msg, role) -> None:
    """그룹 메시지마다 (핫패스) — 싼 검사 먼저, 당첨 때만 DB. 한 사람 gap 분에 1번 (도배 farming 차단)."""
    chat_id = getattr(msg, "chat_id", None)
    if chat_id is None or chat_id > 0:
        return
    user = getattr(msg, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return
    s = await svc.db.get_settings(chat_id)                 # 캐시 — 핫패스 싼 값
    if not s.get("reward_enabled") or not s.get("reward_random_on"):
        return
    pct = float(s.get("reward_random_pct") or 0)
    if pct <= 0:
        return
    body = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
    if not body or body[0] in ".!/":                       # 명령·빈 글 제외
        return
    core = re.sub(r"\s+", "", body)
    if len(core) < max(reward.RANDOM_MIN_LEN, int(s.get("chat_min_chars") or 0)):
        return
    now = time.monotonic()
    gap = int(s.get("reward_random_gap") or 0) * 60
    last = _random_at.get((chat_id, user.id))                       # 없으면(처음) 쿨다운 아님
    if gap and last is not None and now - last < gap:              # 당첨 쿨다운 = farming 차단
        return
    if random.random() * 100 >= pct:                       # 확률 — 대부분 여기서 끝(싸게)
        return
    billing = getattr(svc, "billing", None)                # 당첨 직전 1번만 (이용 중인 방만)
    if billing is not None and not await billing.active(chat_id):
        return
    _random_at[(chat_id, user.id)] = now
    amt = reward.random_amount(s)
    if amt <= 0:
        return
    await reward._credit(svc.db, chat_id, user.id, amt, "random")
    if now - _random_say.get(chat_id, 0) >= RANDOM_ANNOUNCE_GAP:    # 안내는 방 2.5초 1번(적립은 항상, 안내만 아낌)
        _random_say[chat_id] = now
        name = mention(user.id, user.first_name or "멤버")
        await _post(bot, chat_id, f"🎁 {name}님 채팅 랜덤 포인트 <b>+{amt:,}p</b>!", getattr(msg, "message_id", None))


# ── AI 도구 (balance/shop/rank — 지급은 명령만) ───────────
async def t_reward(ctx: tools.ToolCtx, a: dict) -> str:
    action = str(a.get("action") or "balance")
    reply_to = getattr(ctx.request_msg, "message_id", None)
    if ctx.chat_id > 0:
        return "적립·상점은 그룹방에서만 돼."
    if action == "shop":
        text, kb = await shop_screen(ctx.svc, ctx.chat_id)
        if await _post(ctx.bot, ctx.chat_id, text, reply_to, reply_markup=kb):
            ctx.quiet = True
            return "상점을 방에 열었음."
        return text
    if action == "rank":
        return await rank_text(ctx.svc, ctx.chat_id)
    text = await balance_text(ctx.svc, ctx.chat_id, ctx.caller)
    if await _post(ctx.bot, ctx.chat_id, text, reply_to):
        ctx.quiet = True
        return "적립 포인트를 방에 올렸음."
    return text


menu.register_hub(HubItem(54, "rwd", "🪙 적립·상점"))
menu.register_screen("rwd", s_reward)
menu.register_screen("rwdel", s_delitem)
menu.register_input("rwtiers", "✏️ 하루 채팅 보상 구간을 보내 주세요 — <code>채팅수:포인트</code>, 쉼표로.\n"
                    "예: <code>1000:1000, 500:500, 0:100</code> (하루 1000개↑ 1000p · 500↑ 500p · 그 외 100p)",
                    "rwd", in_tiers, s_reward)
menu.register_input("rwadd", "➕ 상점 품목을 <code>이름 | 가격(포인트) | 종류</code> 로 보내 주세요.\n"
                    "예: <code>배달쿠폰 1만원 | 9000 | 쿠폰</code>\n종류: 쿠폰 · 기프티콘 · 테더 · 이체",
                    "rwd", in_additem, s_reward)
menu.register_input("rwrand", "🎁 랜덤 포인트 금액·가중치를 <code>포인트:가중치</code> 로 보내 주세요 (쉼표로 여러 개).\n"
                    "예: <code>50:100</code> (항상 50p) · <code>50:80, 100:15, 1000:5</code> (대부분 50, 가끔 100, 드물게 1000)",
                    "rwd", in_rand, s_reward)
hooks.add_callback_handler("rw", on_button)
hooks.add_callback_handler("rwp", on_paid)
hooks.add_tick_hook(_tick)
hooks.add_group_message_hook(_on_message)

tools.register_tool(tools.Tool(
    "reward", "채팅 적립 포인트·상점: '내 적립 얼마', '적립 포인트', '상점 열어줘', '환전', '적립 순위'. 말한 사람 것만, 그룹방에서. "
              "balance=내 포인트·이번 주 채팅 · shop=상점 열기(쿠폰·코인 환전 신청) · rank=적립 순위. "
              "지급·차감은 관리자 명령(.적립지급)으로만 — 소담이 포인트·돈을 직접 주지 않음.",
    {"action": {"type": "string", "enum": ["balance", "shop", "rank"]}}, ["action"], t_reward),
    read_only=False)
