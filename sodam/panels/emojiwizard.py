"""🧩 이모지 역질문 카드 (프레임워크) — 소담이 막 뱉지 말고 버튼으로 하나씩 되물어 고르게 (2026-12-10 오너).

손님이 뭉뚱그려 "이모지 만들어" 하면 → 종류 → 재질 → 색상 → 움직임·효과 → 타일배치 를
**한 축씩 개별 카드**로 되물음 → 고른 대로 제작 (오너 '디자인 개별로 · 색상/효과/블러/타일 따로').
- 상태는 토큰 arg(JSON)에 통째로 담아 다님 → 봇 재시작(배포)에도 카드가 삶 (lasting_token = DB).
- [⬅ 뒤로] 로 단계 되돌림 · 색상은 재질에 있는 색만 (없는 조합은 안 보임).
- 카드에 '다르게 원하면 이 카드에 답장' → 자유 요청·레퍼런스 사진 (카드가 소담 글이라 답장=호출).
전부 값(하드코딩 흐름 아님): 아래 목록만 늘리면 카드가 자동으로 바뀜.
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
TYPES = [("text", "✍️ 글자"), ("photo", "🖼 사진"), ("billboard", "📢 전광판(가로 1줄)")]
MATERIALS = [("chrome", "🔩 금속"), ("glass", "💎 유리"), ("holo", "🌈 무지개"), ("neon", "💡 네온"), ("fire", "🔥 불")]
# 재질별 색상 → emojiv3 템플릿 번호 (TEMPLATES 와 짝). 없는 조합은 아예 안 보임. (2026-12-10 오너 '색 더')
COLORS = {
    "chrome": [("🔴 빨강", 1), ("🟡 금색", 2), ("🔵 파랑", 3), ("⚪ 실버", 4), ("🟣 보라", 9), ("💚 민트", 10),
               ("🟠 오렌지", 11), ("🩷 핑크", 12), ("💚 그린", 13)],
    "glass": [("🔵 파랑", 5), ("🩷 핑크", 6), ("💚 민트", 7), ("🟣 보라", 14), ("🟡 골드", 15), ("❤️ 레드", 16)],
    "holo": [("🌈 무지개", 8), ("🌸 파스텔", 20)],
    "neon": [("🩵 사이안", 17), ("💗 핑크", 18)],
    "fire": [("🔥 불꽃", 19)],
}
# 움직임·효과 한 카드에 (오너 '효과·블러도'). none=정지. flip·drop·stream·wave·rise=타일 순차(cssfx SEQ), 뒤=배너 전체 효과(anim.js).
MOTIONS = [("none", "⏹ 정지"), ("flip", "🔄 뒤집기"), ("drop", "🌧 떨어지기"), ("stream", "⌨️ 스트리밍"),
           ("wave", "〰 물결"), ("rise", "🌱 솟기"), ("sweep", "✨ 빛쓸기"), ("flow", "🌈 색흐름"),
           ("pulse", "💫 빛남"), ("shimmer", "🫧 광택"), ("blur", "🌫 흐림(블러)"), ("flicker", "⚡ 네온"),
           ("rock", "🎲 3D 흔들")]
PER_PAGE = 6               # 색상·움직임 많으면 페이지로 나눔 (다음/이전)
# 타일 배치 (오너 '가로 1줄 조각타일 이모지는?'). row=가로 한 줄 전광판 · auto=비율대로 격자.
TILES_TEXT = [("row", "↔️ 가로 1줄 (전광판)"), ("auto", "▦ 자동 격자")]
TILES_PHOTO = [("row", "↔️ 가로 1줄"), ("auto", "▦ 자동 격자")]

_MAT_LABEL = dict(MATERIALS)
_MOT_LABEL = dict(MOTIONS)
_TILE_LABEL = {"row": "가로 1줄", "auto": "자동 격자"}
_COLOR_LABEL = {n: lab for cs in COLORS.values() for lab, n in cs}   # 템플릿번호 → 색 라벨

TTL = 1800
_TASKS: set = set()
FOOTER = "\n\n💬 다르게 원하면 <b>이 카드에 답장</b>해서 말해줘 (사진 첨부하면 그걸로 만들어요)"


def _b(label: str, tok: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=f"m:k:{tok}")


async def _tok(svc, uid: int, cid: int, draft: dict) -> str:
    return await menu.lasting_token(svc, uid, cid, "ewz", draft, TTL)


def _step_of(d: dict) -> str:
    """다음에 물을 축 하나. 사진은 재질·색상 건너뜀(사진 자체가 디자인)."""
    t = d.get("type")
    if not t:
        return "type"
    if t == "photo":
        if "motion" not in d:
            return "motion"
        if "tiles" not in d:
            return "tiles"
        return "confirm"
    # text / billboard (글자 기반)
    if not d.get("material"):
        return "material"
    if not d.get("design"):            # 색 아직 (무지개는 재질 고를 때 design 자동 설정 → 이 단계 건너뜀)
        return "color"
    if "motion" not in d:
        return "motion"
    if t == "text" and "tiles" not in d:   # 전광판은 타일=가로1줄 고정이라 안 물음
        return "tiles"
    return "confirm"


def _grid(d: dict, uid: int, cid: int, items: list, key: str, per_row: int, maker):
    """공통: 항목들을 per_row 개씩 버튼 줄로 (maker(item) → (라벨, 다음draft))."""
    rows: list = []
    pair: list = []
    for it in items:
        lab, nxt = maker(it)
        pair.append((lab, nxt))
        if len(pair) == per_row:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    return rows


async def _render(svc, cid: int, d: dict) -> tuple[str, InlineKeyboardMarkup]:
    """현재 draft 상태의 카드 (글+버튼). 각 버튼은 '다음 상태' 토큰."""
    uid = d["u"]
    step = _step_of(d)
    rows: list[list[InlineKeyboardButton]] = []

    async def pack(items, per_row, maker):
        out: list = []
        pair: list = []
        for it in items:
            lab, nxt = maker(it)
            pair.append(_b(lab, await _tok(svc, uid, cid, nxt)))
            if len(pair) == per_row:
                out.append(pair)
                pair = []
        if pair:
            out.append(pair)
        return out

    async def back(drop_keys: set):
        return [_b("⬅ 뒤로", await _tok(svc, uid, cid, {k: v for k, v in d.items() if k not in drop_keys}))]

    async def nav(pg: int, total: int):
        """⬅ 이전 / 다음 ➡ 페이지 버튼 (pg 만 바꿈). 많을 때만."""
        row: list = []
        base = {k: v for k, v in d.items() if k != "pg"}
        if pg > 0:
            row.append(_b("⬅ 이전", await _tok(svc, uid, cid, {**base, "pg": pg - 1})))
        if (pg + 1) * PER_PAGE < total:
            row.append(_b("다음 ➡", await _tok(svc, uid, cid, {**base, "pg": pg + 1})))
        return row

    if step == "type":
        head = "🧩 <b>어떤 이모지로 만들까?</b>"
        rows += await pack(TYPES, 3, lambda kv: (kv[1], {**d, "type": kv[0]}))
    elif step == "material":
        head = "🔩 <b>재질 골라</b>"

        def mat_next(kv):
            key = kv[0]
            nxt = {k: v for k, v in d.items() if k != "pg"}
            nxt["material"] = key
            if len(COLORS.get(key, [])) == 1:       # 색이 하나뿐인 재질(불)은 색 단계 건너뜀 → design 바로
                nxt["design"] = COLORS[key][0][1]
            return kv[1], nxt
        rows += await pack(MATERIALS, 3, mat_next)
        rows.append(await back({"type"}))
    elif step == "color":
        mat = d.get("material", "chrome")
        items = COLORS.get(mat, COLORS["chrome"])
        pg = int(d.get("pg", 0))
        chunk = items[pg * PER_PAGE:(pg + 1) * PER_PAGE]
        head = f"🎨 <b>색 골라</b>  ({_MAT_LABEL.get(mat, mat)})"
        rows += await pack(chunk, 3, lambda c: (c[0], {**{k: v for k, v in d.items() if k != "pg"}, "design": c[1]}))
        nv = await nav(pg, len(items))
        if nv:
            rows.append(nv)
        rows.append(await back({"material", "design", "pg"}))
    elif step == "motion":
        pg = int(d.get("pg", 0))
        chunk = MOTIONS[pg * PER_PAGE:(pg + 1) * PER_PAGE]
        head = "🎬 <b>움직임·효과?</b>  (정지면 안 움직여)"
        rows += await pack(chunk, 3, lambda kv: (kv[1], {**{k: v for k, v in d.items() if k != "pg"}, "motion": kv[0]}))
        nv = await nav(pg, len(MOTIONS))
        if nv:
            rows.append(nv)
        drop = {"type", "pg"} if d["type"] == "photo" else {"design", "pg"}   # 사진은 앞이 종류, 글자는 색
        rows.append(await back(drop))
    elif step == "tiles":
        items = TILES_PHOTO if d["type"] == "photo" else TILES_TEXT
        head = "🧩 <b>타일 배치?</b>  (가로 1줄 = 이어 붙이는 전광판)"
        rows += await pack(items, 2, lambda kv: (kv[1], {**d, "tiles": kv[0]}))
        rows.append(await back({"motion"}))
    else:   # confirm
        parts = ["· 종류: " + dict(TYPES).get(d["type"], d["type"])]
        if d.get("design"):
            parts.append("· 색/재질: " + _COLOR_LABEL.get(d["design"], "") + " " + _MAT_LABEL.get(d.get("material"), ""))
        parts.append("· 움직임: " + _MOT_LABEL.get(d.get("motion", "none"), "정지"))
        til = d.get("tiles") or ("row" if d["type"] == "billboard" else "")
        if til:
            parts.append("· 타일: " + _TILE_LABEL.get(til, til))
        head = "🧩 <b>이대로 만들까?</b>\n" + "\n".join(parts)
        rows.append([_b("✅ 만들기", await _tok(svc, uid, cid, {**d, "go": 1}))])
        drop = "tiles" if (d["type"] == "text") else "motion"
        rows.append([_b("⬅ 뒤로", await _tok(svc, uid, cid, {k: v for k, v in d.items() if k != drop}))])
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
    try:                                    # 진짜 역할로 (오너는 하루 한도 면제 — MEMBER 로 박으면 오너가 한도에 걸림)
        role = await svc.perms.role(bot, cid, uid)
    except Exception:                        # noqa: BLE001
        role = Role.MEMBER
    ctx = ToolCtx(svc, bot, cid, caller, role, s)
    typ = d.get("type", "text")
    a: dict = {"_picked": True, "text": d.get("tx", "")}
    a["source"] = "photo" if typ == "photo" else "text"
    if typ != "photo" and d.get("design"):
        a["design"] = d["design"]
    mo = d.get("motion", "none")
    if mo and mo != "none":
        a["motion"] = mo
    # 타일 배치: 전광판=가로1줄 고정 · 사진=고른 값(기본 격자) · 글자=고른 값(있으면)
    if typ == "billboard":
        a["tiles"] = "row"
    elif typ == "photo":
        a["tiles"] = d.get("tiles", "auto")
    elif d.get("tiles"):
        a["tiles"] = d["tiles"]
    try:
        res = await t_make_emoji(ctx, a)
        # 성공하면 t_make_emoji 가 스스로 미리보기·링크를 보내고 ctx.quiet=True 로 둠.
        # 한도 초과·꺼짐·실패는 안내 문자열만 돌려주고 아무 것도 안 보냄 → 그걸 버리지 말고 사용자에게 보여줌
        # (예전엔 버려서 '만들기 눌렀는데 몇 분째 아무 말 없음' — 2026-12-10 오너).
        if res and not getattr(ctx, "quiet", False):
            try:
                await bot.send_message(cid, res[:400])
            except Exception:                # noqa: BLE001
                pass
    except Exception:
        log.exception("emoji wizard build failed chat=%s", cid)


menu.register_token_action("ewz", _wz, need=menu.PUBLIC)
# 자유 답장(다르게 요청·레퍼런스 사진)은 따로 훅이 필요 없다 — 카드가 소담 메시지라 거기에 답장하면
# addressed_to_bot 이 '소담에게 한 말'로 보고 AI 가 그 글·사진대로 다시 만든다 (소담 글 답장 = 호출).
