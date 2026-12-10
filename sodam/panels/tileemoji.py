"""🧩 소담이 말로 분할 커스텀 이모지 자동 제작 (오너 전용, 2026-10-22 '챗지피티처럼·자율모드').

'소담아 로얄클럽 금색으로 이모지 만들어' → banner + stylefx 로 글자 한 개씩 타일 렌더 → 봇이 오너 팩에 올림 →
t.me/addemoji 링크. 하드코딩 아님: text·style·frame·font 전부 값. IM 없으면 PIL 폴백(금색은 그대로).
"""
from __future__ import annotations

import asyncio
import html
import io
import logging
import re
from datetime import datetime

from PIL import Image
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyParameters, User
from telegram.error import TelegramError

from .. import cssfx, emojipack, emojiv3, menu
from ..menu import PanelCtx, Screen
from ..permissions import Role
from ..settings import register_setting
from ..stickerforge import banner, emoji as emojifx, layout, stylefx
from ..tools import Tool, ToolCtx, register_tool

log = logging.getLogger(__name__)

STYLES = ("gold", "chrome", "fire", "neon", "glass")

# ── 🎬 움직이는(GIF) 이모지 (cssfx 엔진, 서버 크로미움 필요) ──────────────────────
# 옛 style(gold·chrome·fire·neon·glass) → emojiv3 재질 템플릿 번호. 손님이 재질을 말하면 그대로, 아니면 기본 골드.
_STYLE_TO_TMPL = {"gold": 2, "chrome": 4, "silver": 4, "blue": 3, "purple": 9, "fire": 1, "red": 1,
                  "neon": 8, "holo": 8, "glass": 5, "mint": 7, "pink": 6}
# 움직임(motion) 사람말 → cssfx 효과. sweep=빛쓸기(shine), flip=순차 뒤집기(타일별). none 이면 정지.
_MOTION_MAP = {"sweep": "shine", "빛쓸기": "shine", "shine": "shine", "flow": "flow", "색흐름": "flow",
               "pulse": "pulse", "flicker": "flicker", "네온": "flicker", "shimmer": "shimmer", "rock": "rock",
               "blur": "blur", "흐림": "blur", "블러": "blur",
               "flip": "flip", "뒤집기": "flip", "뒤집": "flip",
               "drop": "drop", "떨어": "drop", "낙하": "drop", "뚝뚝": "drop",
               "stream": "stream", "스트리밍": "stream", "타자": "stream", "한글자": "stream", "한 글자": "stream", "나타": "stream",
               "wave": "wave", "물결": "wave", "출렁": "wave", "파도": "wave",
               "rise": "rise", "솟": "rise", "솟기": "rise", "올라": "rise"}
_ANIM_MOTIONS = set(_MOTION_MAP) | {"gif", "움직", "애니", "영상", "동영상", "animate", "animated"}


def _tmpl_of(a: dict, style: str) -> int:
    """디자인 번호(design, emojiv3 템플릿 1~10)가 있으면 그걸로, 없으면 style→템플릿 매핑."""
    d = a.get("design")
    if d:
        try:
            return int(d)
        except (TypeError, ValueError):
            pass
    return _STYLE_TO_TMPL.get(style, emojiv3.DEFAULT_TEMPLATE)

# ── 🧩 사진 → 조각(타일) 썰기 (cssfx, PIL·크로미움 불필요) ───────────────────────
# 손님이 '조각·타일·여러개·잘라·전광판' 이라 하면 사진 한 장을 100×100 격자로 썰어 여러 이모지로 (이어 치면 큰 그림 복원).
_TILE_WORDS = re.compile(r"조각|타일|여러\s*개|여러장|잘라|쪼개|나눠|전광판|배너")


def _tile_requested(ctx: ToolCtx, a: dict) -> bool:
    """손님이 조각/타일/여러개로 만들어 달라 했나 (사진·글자 공용). tiles 인자 또는 요청 글 낱말."""
    t = str(a.get("tiles") or "").strip()
    if re.match(r"(\d+)\s*[xX×]\s*(\d+)", t):
        return True
    if t and t.lower() not in ("single", "one", "1", "no", "off"):
        return True
    rm = getattr(ctx, "request_msg", None)
    txt = ((getattr(rm, "text", "") or getattr(rm, "caption", "") or "")) if rm else ""
    return bool(_TILE_WORDS.search(txt))


def _tile_grid(ctx: ToolCtx, a: dict, img: Image.Image) -> tuple[int, int] | None:
    """조각/타일 요청이면 (cols, rows), 아니면 None. 'NxM' 지정 또는 사진 비율로 자동 (타일 대략 정사각)."""
    t = str(a.get("tiles") or "").strip()
    m = re.match(r"(\d+)\s*[xX×]\s*(\d+)", t)
    if m:
        return max(1, min(cssfx.MAX_COLS, int(m.group(1)))), max(1, min(cssfx.MAX_ROWS, int(m.group(2))))
    if t.lower() in ("row", "가로", "1줄", "billboard", "전광판"):   # 가로 1줄 전광판 (오너 2026-12-10)
        ar = img.width / max(1, img.height)
        return max(2, min(cssfx.MAX_COLS, round(ar) or 2)), 1
    if not _tile_requested(ctx, a):
        return None
    ar = img.width / max(1, img.height)
    if ar >= 2.5:                               # 진짜 가로 전광판 → 한 줄
        return min(cssfx.MAX_COLS, max(3, round(ar * 2))), 1
    # 나머지(정사각·세로·보통): 타일 대략 정사각 + 디테일 살게 ~16~20조각 (레퍼런스 수준)
    target = 18
    cols = max(2, min(cssfx.MAX_COLS, round((target * ar) ** 0.5)))
    rows = max(2, min(cssfx.MAX_ROWS, round(cols / max(ar, 0.1))))
    return cols, rows


# ── 🧩 역질문 카드를 띄울까 (애매한 요청이면) ──────────────────────────────────────
_MOTION_WORDS = re.compile(r"움직|gif|움짤|뒤집|빛쓸|색\s*흐름|정지|네온|반짝|애니메?이?션?", re.I)


def _wants_wizard(ctx: ToolCtx, a: dict, source: str) -> bool:
    """손님이 재질·움직임을 안 정한 애매한 요청이면 카드로 되물음. 카드로 고른 것(_picked)·명시 요청·내부호출은 바로 제작."""
    if a.get("design") or a.get("motion"):
        return False
    rm = getattr(ctx, "request_msg", None)
    if rm is None:
        return False
    txt = (getattr(rm, "text", "") or getattr(rm, "caption", "") or "")
    if _STYLE_WORDS.search(txt) or _MOTION_WORDS.search(txt):
        return False                                 # 느낌·움직임을 이미 말함 → 바로 제작
    return True


# 하루 한도: 커스텀 이모지 제작은 AI 토큰 0원(크로미움·PIL·ffmpeg 렌더만, OpenAI 안 씀) — 2026-12-10 오너 '토큰 안 나가면 풀어'.
# 그래서 기본을 넉넉히(30). 완전 무제한(0=끔 아님)은 안 함: 토큰이 아니라 ① 렌더 CPU(장당 7~20초) ② 텔레그램 팩 도배 밴 위험 때문.
register_setting("emoji_daily", 30, "하루 커스텀 이모지 만들기(개)", range_=(0, 100))   # 0 = 끔. 오너는 면제(무제한)
MAX_TILES = 24
FIRST_MAX = 50                      # createNewStickerSet 한 번에 올리는 최대

# 프레임(타일 배지) 테마 — ChatGPT 로얄클럽 역설계 토큰
FRAMES = {
    "gold": {"fill": [17, 18, 20], "border": 0.05, "border_color": [172, 143, 47], "radius": 0.11, "inset": [213, 173, 19], "gap": 0.08},
    "silver": {"fill": [18, 20, 24], "border": 0.05, "border_color": [150, 165, 190], "radius": 0.11, "inset": [210, 225, 245], "gap": 0.08},
    "neon": {"fill": [10, 12, 22], "border": 0.045, "border_color": [90, 220, 255], "radius": 0.14, "inset": [150, 240, 255], "gap": 0.08},
    "none": None,
}
_HANGUL = re.compile(r"[가-힣㄰-㆏]")

# 🧩 스타일 질문 카드 (2026-12-09 오너 '맥락 모르니 질문카드로 바로 주문'): 손님이 느낌(금색·크롬 등)을 안 말하면
# 버튼을 띄우고, 누르면 그 스타일로 바로 제작. 모델 판단이 아니라 요청 글자로 코드가 판정 → 확실히 뜸.
_STYLE_WORDS = re.compile(
    r"금색|골드|gold|금속|metal|크롬|chrome|실버|은색|silver|불|파이어|fire|네온|neon|유리|글래스|glass|무지개", re.I)
_STYLE_PICK = [("✨ 금색", "gold"), ("🔩 크롬", "chrome"), ("🔥 불", "fire"), ("🌈 네온", "neon"), ("💎 유리", "glass")]
_PICK_TTL = 1800
_TASKS: set = set()


def _should_ask_style(ctx: ToolCtx, a: dict) -> bool:
    """글자 모드인데 손님이 스타일 낱말을 안 썼으면(요청 글 기준) 버튼으로 물어본다. 버튼을 눌러 온 요청(_picked)은 바로 만든다."""
    if a.get("_picked"):
        return False
    rm = getattr(ctx, "request_msg", None)
    if rm is None:        # 요청 메시지가 없으면(내부 호출·음성 등) 답장할 카드도 못 올리니 묻지 않고 그대로 만든다
        return False
    txt = (getattr(rm, "text", None) or getattr(rm, "caption", None) or "")
    return not _STYLE_WORDS.search(txt)


async def _ask_style_card(ctx: ToolCtx, text: str, frame: str, emoji: str, a: dict) -> None:
    svc, uid, cid = ctx.svc, ctx.caller.id, ctx.chat_id
    base = {"c": cid, "u": uid, "n": (getattr(ctx.caller, "first_name", "") or "")[:40],
            "un": getattr(ctx.caller, "username", None), "r": int(ctx.role),
            "t": text[:MAX_TILES * 2], "fr": frame, "fo": a.get("font"), "em": emoji, "ti": a.get("title")}
    rows: list = []
    pair: list = []
    try:
        for label, st in _STYLE_PICK:
            tok = await menu.lasting_token(svc, uid, cid, "emo_pick", {**base, "st": st}, _PICK_TTL)
            pair.append(InlineKeyboardButton(label, callback_data=f"m:k:{tok}"))
            if len(pair) == 3:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        rm = getattr(ctx, "request_msg", None)
        rid = getattr(rm, "message_id", None)
        await ctx.bot.send_message(
            cid, f"🧩 <b>{html.escape(text[:40])}</b> 이모지 — 어떤 느낌으로 만들까요?",
            parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows),
            reply_parameters=ReplyParameters(rid, allow_sending_without_reply=True) if rid else None)
    except Exception as e:   # noqa: BLE001 — 카드 전송 실패해도 답은 죽지 않게
        log.warning("emoji style card failed chat=%s: %s", cid, e)


async def _emo_rerun(svc, bot, spec: dict) -> None:
    """버튼으로 고른 스타일로 실제 제작 (뒤에서)."""
    cid, uid = int(spec["c"]), int(spec["u"])
    s = await svc.db.get_settings(cid)
    caller = User(uid, spec.get("n") or "님", False, username=spec.get("un"))
    ctx = ToolCtx(svc, bot, cid, caller, Role(int(spec.get("r", int(Role.MEMBER)))), s)
    a = {"source": "text", "text": spec.get("t", ""), "style": spec.get("st"), "frame": spec.get("fr"),
         "font": spec.get("fo"), "emoji": spec.get("em"), "title": spec.get("ti"), "_picked": True}
    try:
        await t_make_emoji(ctx, a)
    except Exception:
        log.exception("emoji pick rerun failed chat=%s", cid)


async def t_style_pick(c: PanelCtx, spec) -> Screen:
    """스타일 버튼을 누르면 그 스타일로 바로 제작 (요청한 사람만)."""
    spec = spec if isinstance(spec, dict) else {}
    if int(spec.get("u", 0) or 0) != c.uid:
        return menu.EXPIRED
    st = spec.get("st")
    if st not in STYLES:
        return menu.EXPIRED
    task = asyncio.create_task(_emo_rerun(c.svc, c.bot, spec))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    label = {s: lab for lab, s in _STYLE_PICK}.get(st, st)
    return Screen(f"🧩 <b>{label}</b> 로 만드는 중…", None, toast=f"{label} 로 만들어요")


menu.register_token_action("emo_pick", t_style_pick, need=menu.PUBLIC)


def _font_for(ch: str, style: str) -> str:
    """글자에 맞는 글꼴: 한글=굵은 제목체, 영문=스타일에 맞춰(금=로열세리프·나머지=블록)."""
    if _HANGUL.search(ch):
        return "bold"
    if style == "gold":
        return "royal"                  # 영문 럭셔리 = Cinzel 로열 세리프
    return "heavy"                       # 네온·불 등 임팩트 = Anton


def build_spec(text: str, style: str = "gold", frame: str = "gold", font: str | None = None) -> dict:
    """글자들을 한 칸당 하나씩 타일로. cols≤10, 넘으면 다음 줄. 전부 값(요청마다 달라짐)."""
    chars = [c for c in text if not c.isspace()][:MAX_TILES]
    if not chars:
        return {"cols": 1, "rows": 1, "bg": "transparent", "layers": []}
    cols = min(10, len(chars))
    rows = (len(chars) + cols - 1) // cols
    h = 0.62 if rows == 1 else 0.6 / rows * 1.6
    layers = []
    for i, ch in enumerate(chars):
        at = [((i % cols) + 0.5) / cols, ((i // cols) + 0.5) / rows]
        layers.append({"type": "text", "text": ch, "style": style, "font": font or _font_for(ch, style),
                       "at": at, "height": h})
    return {"cols": cols, "rows": rows, "bg": "transparent", "frames": FRAMES.get(frame, FRAMES["gold"]), "layers": layers}


def _webp(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "WEBP", lossless=True)
    return buf.getvalue()


async def create_pack(bot, user_id: int, name: str, title: str, tiles: list, emoji: str = "⭐") -> str:
    """오너 계정에 커스텀 이모지 팩 생성 → t.me/addemoji 링크. (emoji_pack.py 와 같은 길, 봇 안에서 바로.)"""
    from telegram import InputFile, InputSticker
    me = await bot.get_me()
    set_name = f"{name}_by_{me.username}"
    stickers = [InputSticker(InputFile(_webp(t), filename=f"{i:02d}.webp"), [emoji], "static") for i, t in enumerate(tiles)]
    await bot.create_new_sticker_set(user_id=user_id, name=set_name, title=title[:64],
                                     stickers=stickers[:FIRST_MAX], sticker_type="custom_emoji")
    for s in stickers[FIRST_MAX:]:
        await bot.add_sticker_to_set(user_id=user_id, name=set_name, sticker=s)
    return f"https://t.me/addemoji/{set_name}"


async def t_make_tile_emoji(ctx: ToolCtx, a: dict) -> str:
    text = str(a.get("text", "")).strip()
    if not text:
        return "만들 글자(text)가 필요해요. 예: text='로얄클럽'"
    style = a.get("style") if a.get("style") in STYLES else "gold"
    frame = a.get("frame") if a.get("frame") in FRAMES else "gold"
    font = a.get("font") if a.get("font") in {**layout.FONTS, **layout.DISPLAY_FONTS} else None
    name = str(a.get("name", "")).strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,24}", name):
        return "name 은 영문으로 시작·영문/숫자/_ 만 (팩 주소). 예: name='royalclub'"
    spec = build_spec(text, style, frame, font)
    if not spec["layers"]:
        return "만들 글자가 없어요."
    r = await asyncio.to_thread(banner.build_tiles, spec)   # ImageMagick·PIL 렌더가 무거워 메인 루프를 막지 않게
    # 미리보기 먼저
    try:
        await ctx.bot.send_photo(ctx.caller.id, photo=_png(r["preview"]),
                                 caption=f"🧩 미리보기 — '{text}' {style} ({r['count']}개 타일). 팩 올리는 중…")
    except Exception:
        pass
    try:
        link = await create_pack(ctx.bot, ctx.caller.id, name, str(a.get("title") or text), r["tiles"])
    except Exception as e:
        msg = str(e)
        if "occupied" in msg or "STICKERSET" in msg or "already" in msg.lower():
            return f"'{name}' 팩 이름이 이미 있어요. 다른 name 으로 다시 (또는 그 팩에 덧붙이기는 다음 작업)."
        if "PEER_ID_INVALID" in msg or "initiate" in msg.lower():
            return "먼저 소담 1:1 을 한 번 열어야 팩을 만들 수 있어요 (오너가 /start)."
        return f"팩 만들기 실패: {msg[:120]}"
    await ctx.bot.send_message(ctx.caller.id, f"✅ '{text}' 이모지 팩 준비됐어요 ({r['count']}개)\n{link}\n"
                               "추가한 뒤 이모지 칸에서 순서대로 이어 치면 한 줄 배너가 돼요. (쓰는 사람은 텔레그램 프리미엄 필요)")
    ctx.quiet = True
    return f"분할 이모지 팩 {r['count']}개를 만들어 오너 1:1 에 링크를 보냈어요: {link}"


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.convert("RGBA").save(buf, "PNG")
    return buf.getvalue()


# ── 일반 make_emoji (멤버도·방/1:1·글자 또는 사진) ─────────────────────────────
async def _demo_inline(bot, chat_id: int, ids: list) -> bool:
    """봇 주인 프리미엄이면 방에 실제 커스텀 이모지를 인라인으로 시연 (Bot API 9.4). 안 되면 조용히 False."""
    if chat_id >= 0 or not ids:                 # 채널·1:1 은 인라인 커스텀 이모지 불가 (9.4: 그룹·슈퍼그룹만)
        return False
    tag = "".join(f'<tg-emoji emoji-id="{i}">⭐</tg-emoji>' for i in ids[:5])
    try:
        await bot.send_message(chat_id, f"{tag} ← 이렇게 채팅 옆에 붙여 써요 (쓰는 사람은 프리미엄 필요)", parse_mode="HTML")
        return True
    except TelegramError:
        return False                            # 봇 주인이 프리미엄 아님 → 링크만


async def _make_animated(ctx: ToolCtx, a: dict, *, style: str, emoji: str, motion: str, day: str) -> str:
    """🎬 움직이는 커스텀 이모지 (cssfx: 글자 배너 애니 렌더 → 타일별 WebM → 동영상 팩). 서버 크로미움 필요."""
    uid, db, chat_id = ctx.caller.id, ctx.svc.db, ctx.chat_id
    text = str(a.get("text", "")).strip()
    if not text:
        return "움직이는 이모지도 글자(text)가 필요해요. 예: text='일루왕', motion='flip'"
    if not cssfx.have_cssfx():
        return ("움직이는 이모지는 서버에 그림 엔진(크로미움)이 깔려야 돼요 — 지금 설치 중이라 곧 됩니다. "
                "지금은 정지 이모지로 만들지 손님에게 물어봐 주세요.")
    tmpl = _tmpl_of(a, style)
    eff = _MOTION_MAP.get(motion, "shine")      # gif·움직 등 두루뭉술하면 기본 빛쓸기
    chars = [c for c in text if not c.isspace()][:emojiv3.MAX_LINE]
    cols = min(cssfx.MAX_COLS, max(1, len(chars)))
    spec = emojiv3.render_spec(text, tmpl, size=200)
    spec["scale"] = 2
    try:
        if eff in cssfx.SEQ_MOTIONS:                 # 타일 순차 모션 (뒤집기·떨어지기·스트리밍·물결)
            webms = await cssfx.make_motion_tiles(spec, cols, 1, mode="billboard", motion=eff)
        else:                                        # 배너 전체 효과 (빛쓸기·색흐름·네온…)
            spec["effect"], spec["frames"] = eff, 24
            webms = await cssfx.make_anim_tiles(spec, cols, 1, mode="billboard")
    except Exception as e:                       # noqa: BLE001
        return f"움직이는 이모지 렌더 실패: {str(e)[:120]}. 글자를 줄이거나 정지로 다시."
    if not webms:
        return "움직이는 이모지 렌더가 안 됐어요 (서버 엔진 확인 필요). 정지로 할지 손님에게 물어봐 주세요."
    try:
        await ctx.bot.send_message(chat_id, f"🎬 움직이는 이모지 {len(webms)}개 만드는 중… ({style} · {motion})")
    except TelegramError:
        pass
    title = str(a.get("title") or text)
    try:
        name, total, ids = await emojipack.add_emojis(ctx.bot, db, uid, title, webms, emoji, fmt="video")
    except emojipack.NeedsDM:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("▶️ 1:1 열고 다시 만들기", url=f"https://t.me/{ctx.bot.username}")]])
        try:
            await ctx.bot.send_message(chat_id, "먼저 소담 1:1 을 한 번 열어야 이모지 팩을 만들 수 있어요 (텔레그램 규칙). "
                                                "아래 버튼으로 열고 다시 만들어 주세요.", reply_markup=kb)
        except TelegramError:
            pass
        ctx.quiet = True
        return "이 사람이 소담 1:1 을 안 열어 팩을 못 만들었어요 (1:1 열기 버튼을 방에 보냈음). 짧게 안내만."
    except Exception as e:                       # noqa: BLE001
        return f"움직이는 이모지 팩에 못 올렸어요: {str(e)[:140]}. 정지로 다시 할지 물어봐 주세요."
    await db.bump(day, 0, f"emo:{uid}")
    link = emojipack.add_url(name)
    try:
        await ctx.bot.send_message(chat_id, f"✅ 움직이는 커스텀 이모지 {len(webms)}개 준비됐어요 (내 팩 {total}개)\n{link}\n"
                                   "추가하면 채팅 글자 옆에 붙여 쓸 수 있어요 (쓰는 사람은 텔레그램 프리미엄 필요).")
    except TelegramError:
        pass
    await _demo_inline(ctx.bot, chat_id, ids)
    ctx.quiet = True
    return (f"움직이는 커스텀 이모지 {len(webms)}개를 만들어 팩 링크를 방에 보냈어요: {link}. "
            "글자당 한 칸씩이라 이모지 칸에서 순서대로 이어 치면 움직이는 한 줄이 돼요. 한마디만 짧게.")


async def t_make_emoji(ctx: ToolCtx, a: dict) -> str:
    uid, db, chat_id = ctx.caller.id, ctx.svc.db, ctx.chat_id
    source = str(a.get("source") or ("photo" if a.get("photo_of") else "text")).strip().lower()
    style = a.get("style") if a.get("style") in STYLES else "gold"
    frame = a.get("frame") if a.get("frame") in FRAMES else ("none" if source == "photo" else "gold")
    emoji = (str(a.get("emoji") or "⭐").strip() or "⭐")[:8]

    # 하루 한도 (글자는 거의 공짜지만 팩 도배 방지, 사진은 특히) — 오너는 면제
    cap = int(ctx.settings.get("emoji_daily", 5) or 0)
    if cap <= 0 and ctx.role < Role.OWNER:
        return "이 방은 커스텀 이모지 만들기가 꺼져 있어요 (emoji_daily 0). 방 관리자·오너만 켤 수 있어요."
    day = datetime.now(ctx.svc.cfg.tz).strftime("%Y-%m-%d")
    if ctx.role < Role.OWNER and await db.counter(day, 0, f"emo:{uid}") >= cap:
        return f"커스텀 이모지는 한 사람 하루 {cap}개까지예요. 내일 다시 된다고 안내."

    # 🧩 애매하면(재질·움직임 안 정함) 역질문 카드 — 막 뱉지 말고 버튼으로 고르게 (오너 2026-12-10)
    if not a.get("_picked") and _wants_wizard(ctx, a, source):
        from .emojiwizard import start as _wiz_start
        await _wiz_start(ctx.svc, ctx.bot, chat_id, ctx.caller, getattr(ctx, "request_msg", None),
                         text=str(a.get("text", "")),
                         has_photo=(source == "photo" or getattr(ctx, "image", None) is not None))
        ctx.quiet = True
        return "역질문 카드를 띄웠어요 (손님이 버튼으로 종류·디자인·움직임을 고르면 그대로 만들어져요). 한마디만 짧게."

    # 🎬 움직이는(GIF) 요청이면 cssfx 엔진으로 움짤 타일 → 동영상 팩 (손님이 'GIF·움직이는·뒤집기' 라 했을 때만)
    motion = str(a.get("motion") or "").strip().lower()
    if source == "text" and motion and motion in _ANIM_MOTIONS:
        return await _make_animated(ctx, a, style=style, emoji=emoji, motion=motion, day=day)

    # 렌더: 사진 모드 = 배경 빼고 100×100 한 장 · 글자 모드 = 글자당 타일. fmt=static(기본)/video(움직이는 소스)
    fmt = "static"
    try:
        if source == "photo":
            from .avatar import source_photo
            # 🎬 움직이는 소스는 원본 바이트(ctx.image.data)로 — source_photo 는 애니를 한 프레임만 줄 수 있음
            raw = getattr(getattr(ctx, "image", None), "data", None)
            aframes = await asyncio.to_thread(cssfx.frames_from_bytes, raw) if raw else None
            if aframes:                                  # 🎬 움직이는 GIF·영상 → 움직이는 이모지 (애니 유지)
                base = aframes[0]
                grid = _tile_grid(ctx, a, base)
                cols, rows = grid or (1, 1)
                md = "grid" if (rows > 1 or not grid) else "billboard"
                webps = await asyncio.to_thread(cssfx.tiles_from_frames, aframes, cols, rows, mode=md)
                if not webps:
                    return "움직이는 이모지를 못 만들었어요 (프레임 처리 실패). 정지로 할지 손님에게 물어봐 주세요."
                fit = cssfx.billboard_fit(base, cols, rows) if md == "billboard" else cssfx.grid_fit(base, cols, rows)
                preview, count, fmt = fit, len(webps), "video"
                title = str(a.get("title") or "소담 움짤")
            else:
                src, err = await source_photo(ctx, a)
                if not src:
                    return err or "원본 사진이 없어요."
                base = Image.open(io.BytesIO(src)).convert("RGBA")
                grid = _tile_grid(ctx, a, base)
                if grid:                                 # 🧩 정지 조각: 사진을 격자로 썰어 여러 타일 (이어 치면 큰 그림)
                    cols, rows = grid
                    fit = (cssfx.billboard_fit(base, cols, rows) if rows == 1 else cssfx.grid_fit(base, cols, rows))
                    webps = [cssfx.to_webp(t) for t in cssfx.slice_grid(fit)]
                    preview, count = fit, len(webps)
                    title = str(a.get("title") or "소담 조각")
                else:                                    # 단일: 배경 빼고 100×100 한 장 (프사 이모지)
                    img = await asyncio.to_thread(emojifx.image_to_emoji, src)
                    webps, preview, count = [emojifx.to_webp(img)], img, 1
                    title = str(a.get("title") or "소담 이모지")
        else:
            text = str(a.get("text", "")).strip()
            if not text:
                return "만들 글자(text)나 사진(source='photo')이 필요해요. 예: text='제휴업체' / '🔥HOT' / '?'"
            if (_tile_requested(ctx, a) or a.get("design")) and cssfx.have_cssfx():
                # 🧩 글자도 조각/전광판: 고퀄 배너를 cssfx 로 크게 그려 → 격자로 썰기 (오도야 홍보 스타일, 스타일 연속)
                # design(색상 템플릿)이 있으면 짧은 글자도 이 경로로 — build_spec 은 style(골드)만 봐서 색을 무시하기 때문 (오너 2026-12-10 '노란색 하드코딩')
                tmpl = _tmpl_of(a, style)
                bspec = emojiv3.render_spec(text, tmpl, size=200)
                bspec["scale"] = 2
                png = await cssfx.render_spec(bspec)
                if not png:
                    return "글자 배너 그리기 실패 (서버 엔진 확인). 글자당 타일로 할지 손님에게 물어봐 주세요."
                bimg = Image.open(io.BytesIO(png)).convert("RGBA")
                grid = _tile_grid(ctx, a, bimg) or \
                    (min(cssfx.MAX_COLS, max(2, len([c for c in text if not c.isspace()]))), 1)
                cols, rows = grid
                fit = (cssfx.billboard_fit(bimg, cols, rows) if rows == 1 else cssfx.grid_fit(bimg, cols, rows))
                webps = [cssfx.to_webp(t) for t in cssfx.slice_grid(fit)]
                preview, count = fit, len(webps)
                title = str(a.get("title") or text)
            else:
                if _should_ask_style(ctx, a):   # 손님이 느낌을 안 정함 → 스타일 버튼으로 물어본 뒤 만든다
                    await _ask_style_card(ctx, text, frame, emoji, a)
                    ctx.quiet = True
                    return ("스타일을 안 정해서 방에 스타일 버튼을 띄웠어요 (손님이 누르면 그 스타일로 바로 만들어져요). 한마디만 짧게.")
                font = a.get("font") if a.get("font") in {**layout.FONTS, **layout.DISPLAY_FONTS} else None
                spec = build_spec(text, style, frame, font)
                if not spec["layers"]:
                    return "만들 글자가 없어요."
                r = await asyncio.to_thread(banner.build_tiles, spec)   # IM·PIL 렌더가 무거워 메인 루프 안 막게
                webps = [_webp(t) for t in r["tiles"]]
                preview, count = r["preview"], r["count"]
                title = str(a.get("title") or text)
    except Exception as e:                       # noqa: BLE001 — 렌더 실패는 사용자에게 한 줄로
        return f"이모지 그리기 실패: {str(e)[:120]}. 글자를 줄이거나 다른 사진으로 다시."

    # 미리보기 먼저 (방에 보이게 — 작으면 커 보이게)
    try:
        pv = preview.convert("RGBA")
        if max(pv.size) < 160:
            pv = pv.resize((pv.width * 3, pv.height * 3))
        await ctx.bot.send_photo(chat_id, photo=_png(pv),
                                 caption=f"🧩 {'움직이는 ' if fmt == 'video' else ''}커스텀 이모지 {count}개 만드는 중… "
                                         f"({'움짤' if fmt == 'video' else ('사진' if source == 'photo' else style)})")
    except TelegramError:
        pass

    # 커스텀 이모지 팩에 올리기 (움직이는 소스면 video 팩)
    try:
        name, total, ids = await emojipack.add_emojis(ctx.bot, db, uid, title, webps, emoji, fmt=fmt)
    except emojipack.NeedsDM:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("▶️ 1:1 열고 다시 만들기", url=f"https://t.me/{ctx.bot.username}")]])
        try:
            await ctx.bot.send_message(chat_id, "먼저 소담 1:1 을 한 번 열어야 이모지 팩을 만들 수 있어요 (텔레그램 규칙). "
                                                "아래 버튼으로 열고 다시 '이모지 만들어줘' 해 주세요.", reply_markup=kb)
        except TelegramError:
            pass
        ctx.quiet = True
        return "이 사람이 소담 1:1 을 안 열어 팩을 못 만들었어요 (1:1 열기 버튼을 방에 보냈음). 짧게 안내만."
    except Exception as e:                       # noqa: BLE001
        return f"이모지 팩에 못 올렸어요: {str(e)[:140]}. 다른 name·사진으로 다시 하자고 안내."

    await db.bump(day, 0, f"emo:{uid}")
    link = emojipack.add_url(name)
    try:
        await ctx.bot.send_message(chat_id, f"✅ 커스텀 이모지 {count}개 준비됐어요 (내 팩 {total}개)\n{link}\n"
                                   "추가하면 채팅 글자 옆에 붙여 쓸 수 있어요 (쓰는 사람은 텔레그램 프리미엄 필요).")
    except TelegramError:
        pass
    await _demo_inline(ctx.bot, chat_id, ids)
    ctx.quiet = True
    return (f"커스텀 이모지 {count}개를 만들어 팩 링크를 방에 보냈어요: {link}. "
            + ("글자당 한 칸씩이라 이모지 칸에서 순서대로 이어 치면 한 줄이 돼요. " if source == "text" and count > 1 else "")
            + "한마디만 짧게.")


_EDESC = ("커스텀 이모지(채팅 글자 옆에 붙여 쓰는 100×100 프리미엄 이모지)를 만들어 팩 링크를 방에 보낸다 — "
          "'제휴업체 이모지 만들어'·'🔥HOT 금색 이모지'·'일루왕 움직이는 이모지'·'내 프사로 이모지'. source='text'(기본)면 text 를 한 글자씩 타일로 "
          "style(gold 금속·chrome·fire·neon·glass)·frame(gold 금테·silver·neon·none)로 꾸밈. source='photo'면 "
          "photo_of(이 방 누구 프사)·붙은·답장한 사진의 배경을 빼서 한 장. "
          "🧩 손님이 사진을 '조각·타일·여러개로 잘라·전광판' 으로 만들라고 하면 tiles 를 넣어라 → 사진을 100×100 격자로 썰어 "
          "여러 이모지로 (이어 치면 큰 그림 복원). 안 넣으면 사진은 한 장짜리 이모지. "
          "🎬 손님이 'GIF·움직이는·움짤·뒤집기·빛나게' 라고 하면 motion 을 넣어라 → 움직이는(동영상) 이모지가 됨. "
          "누구나 쓸 수 있고 하루 한도가 있다(emoji_daily). 쓰는 사람은 텔레그램 프리미엄 필요. "
          "여러 글자는 이모지 칸에서 이어 치면 한 줄 배너가 됨. 스티커(512)와 다름(이모지는 글 속에 붙음).")
EMOJI_TOOL = Tool("make_emoji", _EDESC,
                  {"text": {"type": "string", "description": "글자 모드: 타일로 만들 글자/단어 (한 글자당 한 타일, 최대 24자). 기호·?·!·HOT 도 됨"},
                   "source": {"type": "string", "enum": ["text", "photo"], "description": "text(기본, 글자 꾸미기) 또는 photo(사진 배경 빼서 이모지)"},
                   "photo_of": {"type": "string", "description": "photo 모드: 이 방 멤버 프사로 — 이름·@아이디·ID (없으면 붙은·답장한 사진 > 요청자 프사)"},
                   "tiles": {"type": "string", "description": "🧩 조각으로 썰기 (사진·글자 공용). 손님이 '조각·타일·여러개·전광판' 이라 하면 'row'(↔️ 가로 1줄 전광판)·'auto'(비율대로 자동)·'NxM'(예 '6x2' = 가로6 세로2). 안 주면 사진=한 장·글자=글자당 1칸"},
                   "style": {"type": "string", "enum": list(STYLES), "description": "글자 스타일. 손님이 느낌(금색·크롬·불·네온·유리)을 말했을 때만 넣어라 — 안 말했으면 생략하면 소담이 방에 스타일 버튼을 띄워 물어본다"},
                   "motion": {"type": "string", "enum": ["flip", "drop", "stream", "wave", "sweep", "flow", "pulse", "flicker", "shimmer", "rock"],
                              "description": "🎬 움직임(글자 모드만). 손님이 'GIF·움직이는·움짤·떨어지게·한글자씩' 이라 하면 넣어라 → 동영상 이모지. flip=순차 뒤집기·drop=위에서 떨어지기·stream=한 글자씩 나타남(타자기)·wave=출렁·sweep=빛이 쓸고감·flow=색 흐름·pulse=빛남·flicker=네온. 안 말했으면 생략(정지)"},
                   "frame": {"type": "string", "enum": list(FRAMES), "description": "타일 테두리 배지 (기본 글자=gold·사진=none)"},
                   "font": {"type": "string", "description": "글꼴 (안 주면 한글=굵게·영문=스타일에 맞춰 자동)"},
                   "emoji": {"type": "string", "description": "이 이모지의 뜻(검색용 기준 이모지 1개, 기본 ⭐)"},
                   "title": {"type": "string", "description": "팩 제목 (안 주면 글자/‘소담 이모지’)"}},
                  [], t_make_emoji, Role.MEMBER)   # setting 으로 숨기지 않음(캐시 일관성) — 0 한도는 핸들러가 안내
register_tool(EMOJI_TOOL, read_only=False)


_DESC = ("[오너] 분할 커스텀 이모지 팩을 만든다 — '로얄클럽 금색 이모지 만들어'. text 를 한 글자씩 타일로 쪼개 "
         "style(gold 금속·chrome 크롬·fire 불·neon 네온·glass 유리)·frame(gold 금테·silver·neon·none)로 꾸며 "
         "오너 팩에 올리고 t.me/addemoji 링크를 1:1 로 보냄. name 은 팩 주소(영문). 전부 값이라 요청마다 달라짐.")
TOOL = Tool("make_tile_emoji", _DESC,
            {"text": {"type": "string", "description": "타일로 만들 글자/단어 (한 글자당 한 타일, 최대 24자)"},
             "name": {"type": "string", "description": "팩 주소 앞부분 (영문 시작·영문/숫자/_). 예: royalclub"},
             "style": {"type": "string", "enum": list(STYLES), "description": "글자 스타일 (기본 gold)"},
             "frame": {"type": "string", "enum": list(FRAMES), "description": "타일 테두리 배지 (기본 gold)"},
             "font": {"type": "string", "description": "글꼴 (안 주면 한글=굵게·영문=스타일에 맞춰 자동)"},
             "title": {"type": "string", "description": "팩 제목 (안 주면 text)"}},
            ["text", "name"], t_make_tile_emoji, Role.OWNER, where="owner_dm")
register_tool(TOOL, read_only=False)
