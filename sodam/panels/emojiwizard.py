"""🧩 이모지 역질문 카드 (프레임워크) — 소담이 막 뱉지 말고 버튼으로 되물어 고르게 (2026-12-10 오너).

손님이 뭉뚱그려 "이모지 만들어" 하면 → 종류 → 디자인(페이지 넘김) → 움직임 버튼 카드로 되물음 → 고른 대로 제작.
- 상태는 토큰 arg(JSON)에 통째로 담아 다님 → 봇 재시작(배포)에도 카드가 삶 (lasting_token = DB).
- ⬅ 이전 / ➡ 다음 로 디자인 페이지 넘김 · [⬅ 뒤로] 로 단계 되돌림.
- 카드에 '다르게 원하면 이 카드에 답장해서 말해줘 (사진도 됨)' → 자유 요청·레퍼런스 사진 (group hook).
전부 값(하드코딩 흐름 아님): 종류·디자인·움직임 목록만 늘리면 카드가 자동으로 바뀜.
"""
from __future__ import annotations

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters, User

from .. import emojiv3, menu
from ..menu import PanelCtx, Screen
from ..permissions import Role
from ..tools import ToolCtx

log = logging.getLogger(__name__)

# ── 부품 목록 (값만 늘리면 카드 자동 반영) ──────────────────────────────────────
TYPES = [("text", "✍️ 글자"), ("photo", "🖼 사진"), ("billboard", "📢 전광판(배경+글자)")]
MOTIONS = [("none", "⏹ 정지"), ("flip", "🔄 뒤집기"), ("drop", "🌧 떨어지기"), ("stream", "⌨️ 스트리밍"),
           ("wave", "〰 물결"), ("sweep", "✨ 빛쓸기"), ("flow", "🌈 색흐름"), ("pulse", "💫 빛남"), ("flicker", "⚡ 네온")]
DESIGNS = [(n, t["name"]) for n, t in sorted(emojiv3.TEMPLATES.items())]   # 1~10 재질+색
PER_PAGE = 6
TTL = 1800
_TASKS: set = set()
FOOTER = "\n\n💬 다르게 원하면 <b>이 카드에 답장</b>해서 말해줘 (사진 첨부하면 그걸로 만들어요)"


def _b(label: str, tok: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=f"m:k:{tok}")


async def _tok(svc, uid: int, cid: int, draft: dict) -> str:
    return await menu.lasting_token(svc, uid, cid, "ewz", draft, TTL)


def _step_of(d: dict) -> str:
    if not d.get("type"):
        return "type"
    if d["type"] != "photo" and not d.get("design"):   # 사진은 재질 디자인이 없음(사진 자체가 디자인)
        return "design"
    if "motion" not in d:
        return "motion"
    return "confirm"


async def _render(svc, cid: int, d: dict) -> tuple[str, InlineKeyboardMarkup]:
    """현재 draft 상태의 카드 (글+버튼). 각 버튼은 '다음 상태' 토큰."""
    uid = d["u"]
    step = _step_of(d)
    rows: list[list[InlineKeyboardButton]] = []
    if step == "type":
        head = "🧩 <b>어떤 이모지로 만들까?</b>"
        pair: list = []
        for key, lab in TYPES:
            pair.append(_b(lab, await _tok(svc, uid, cid, {**d, "type": key})))
        rows.append(pair)
    elif step == "design":
        head = f"🎨 <b>디자인 골라</b>  ({'사진' if d['type'] == 'photo' else '글자'})"
        page = int(d.get("pg", 0))
        start = page * PER_PAGE
        chunk = DESIGNS[start:start + PER_PAGE]
        pair = []
        for n, name in chunk:
            pair.append(_b(name, await _tok(svc, uid, cid, {**d, "design": n})))
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        nav: list = []
        if page > 0:
            nav.append(_b("⬅ 이전", await _tok(svc, uid, cid, {**d, "pg": page - 1})))
        if start + PER_PAGE < len(DESIGNS):
            nav.append(_b("다음 ➡", await _tok(svc, uid, cid, {**d, "pg": page + 1})))
        if nav:
            rows.append(nav)
        rows.append([_b("⬅ 뒤로", await _tok(svc, uid, cid, {k: v for k, v in d.items() if k != "type"}))])
    elif step == "motion":
        head = "🎬 <b>움직임?</b>"
        pair = []
        for key, lab in MOTIONS:
            pair.append(_b(lab, await _tok(svc, uid, cid, {**d, "motion": key})))
            if len(pair) == 3:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        back_key = "type" if d["type"] == "photo" else "design"   # 사진은 디자인 단계가 없어 종류로
        rows.append([_b("⬅ 뒤로", await _tok(svc, uid, cid, {k: v for k, v in d.items() if k != back_key}))])
    else:   # confirm
        tname = dict(TYPES).get(d["type"], d["type"])
        dname = dict(DESIGNS).get(d.get("design"), "")
        mname = dict(MOTIONS).get(d.get("motion", "none"), "정지")
        head = ("🧩 <b>이대로 만들까?</b>\n· 종류: " + tname
                + (f"\n· 디자인: {dname}" if dname else "") + f"\n· 움직임: {mname}")
        rows.append([_b("✅ 만들기", await _tok(svc, uid, cid, {**d, "go": 1}))])
        rows.append([_b("⬅ 뒤로", await _tok(svc, uid, cid, {k: v for k, v in d.items() if k != "motion"}))])
    return head + FOOTER, InlineKeyboardMarkup(rows)


async def start(svc, bot, cid: int, caller, request_msg, *, text: str = "", has_photo: bool = False) -> None:
    """역질문 카드 시작 (make_emoji 가 애매할 때 부름). 사진이 붙어 있으면 종류는 사진으로 건너뜀."""
    uid = caller.id
    d: dict = {"u": uid, "n": (getattr(caller, "first_name", "") or "")[:40],
               "un": getattr(caller, "username", None), "tx": (text or "")[:48]}
    if has_photo:
        d["type"] = "photo"
    try:
        head, kb = await _render(svc, cid, d)
        rid = getattr(request_msg, "message_id", None)
        m = await bot.send_message(cid, head, parse_mode="HTML", reply_markup=kb,
                                   reply_parameters=ReplyParameters(rid, allow_sending_without_reply=True) if rid else None)
        # 자유 답장(다르게 요청·레퍼런스 사진) 감지용으로 카드 msg_id 기록 (30분)
        await svc.db.set_state(0, f"ewzc:{cid}:{m.message_id}", {"u": uid, "tx": d["tx"]})
    except Exception as e:                       # noqa: BLE001 — 카드 실패해도 답은 안 죽게
        log.warning("emoji wizard start failed chat=%s: %s", cid, e)


async def _wz(c: PanelCtx, arg) -> Screen:
    """카드 버튼: 요청자만. 고른 값으로 다음 카드(제자리 수정) 또는 제작."""
    d = arg if isinstance(arg, dict) else {}
    if int(d.get("u", 0) or 0) != c.uid:
        return menu.EXPIRED
    if d.get("go"):
        task = asyncio.create_task(_build(c.svc, c.bot, c.cid, d))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
        return Screen("🧩 <b>만드는 중…</b>", None, toast="만들어요")
    head, kb = await _render(c.svc, c.cid, d)
    return Screen(head, kb)


async def _build(svc, bot, cid: int, d: dict) -> None:
    """고른 값 → make_emoji 실행 (버튼으로 고른 거라 _picked)."""
    from .tileemoji import t_make_emoji
    uid = int(d["u"])
    s = await svc.db.get_settings(cid)
    caller = User(uid, d.get("n") or "님", False, username=d.get("un"))
    ctx = ToolCtx(svc, bot, cid, caller, Role.MEMBER, s)
    a: dict = {"_picked": True, "design": d.get("design"), "text": d.get("tx", "")}
    typ = d.get("type", "text")
    a["source"] = "photo" if typ == "photo" else "text"
    if typ in ("photo", "billboard"):
        a["tiles"] = "auto"
    mo = d.get("motion", "none")
    if mo and mo != "none":
        a["motion"] = mo
    try:
        await t_make_emoji(ctx, a)
    except Exception:
        log.exception("emoji wizard build failed chat=%s", cid)


menu.register_token_action("ewz", _wz, need=menu.PUBLIC)
# 자유 답장(다르게 요청·레퍼런스 사진)은 따로 훅이 필요 없다 — 카드가 소담 메시지라 거기에 답장하면
# addressed_to_bot 이 '소담에게 한 말'로 보고 AI 가 그 글·사진대로 다시 만든다 (소담 글 답장 = 호출).
