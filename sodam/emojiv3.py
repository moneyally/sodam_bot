"""🎨 소담 이모지 v3 — 템플릿 값 라이브러리 + 주문서 파서 (설계 docs/EMOJI_V3_DESIGN.md).

손님은 '주문서'를 복사해 칸만 채운다(사람이 쉽게). 소담이 파싱 → 템플릿 값으로 cssfx 렌더 → 100×100 타일 → 팩.
템플릿 = 값(하드코딩 아님): 색 그라데이션·외곽선·입체·글로우·강조색·효과. 새 템플릿 = 여기 한 줄 추가.
"""
from __future__ import annotations

import re

MAX_LINE = 16            # 한 줄 글자 수 (DGPT 와 같음)
MAX_CONTENT = 4          # 내용 줄 최대

# ── 템플릿 값 라이브러리 (번호 → 값) ──────────────────────────────────────
# 재질(style): chrome(금속 반사·뒤 입체) · glass(반투명 유리·Frutiger Aero) · holo(홀로그램 무지개)
# name 빼고 전부 cssfx 렌더 스펙 키(style·grad/glassGrad·stroke·glow…·effect) → title_spec 이 그대로 넘김.
# accent = *강조* 글자색(멀티줄 레이아웃용). 새 템플릿 = 여기 한 줄 (재질은 3종 조합).
TEMPLATES: dict[int, dict] = {
    # ── 크롬 (금속) ──
    1: {"name": "🔴 레드 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#ff5252",
        "grad": "#ffffff 0%,#ffe0e0 12%,#ff8f8f 26%,#ff3d3d 40%,#ffffff 49%,#ffd0d0 52%,#ff2626 60%,#c20000 78%,#6e0000 100%",
        "stroke": "3px #2a0505", "depth": 8, "depthColor": "#6a0000", "glow": 13, "glowColor": "rgba(255,70,70,.55)"},
    2: {"name": "👑 로열 골드", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#ffd23a",
        "grad": "#fffef2 0%,#fff3b0 16%,#ffe25a 32%,#f6c417 46%,#fffbe8 50%,#f2bc12 56%,#b8891c 76%,#6a4e12 100%",
        "stroke": "3px #241a05", "depth": 8, "depthColor": "#4a3608", "glow": 12, "glowColor": "rgba(255,205,60,.5)"},
    3: {"name": "🔵 블루 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#5aacff",
        "grad": "#ffffff 0%,#e6f3ff 14%,#8ec6ff 28%,#2e86ff 42%,#ffffff 49%,#bfe0ff 52%,#1a74ea 60%,#0a4bae 80%,#032256 100%",
        "stroke": "3px #04122e", "depth": 8, "depthColor": "#06234f", "glow": 13, "glowColor": "rgba(90,180,255,.55)"},
    4: {"name": "⚪ 실버 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#dfe8f5",
        "grad": "#ffffff 0%,#eef3fa 16%,#b9c6d8 32%,#7e90a8 46%,#ffffff 50%,#aab8cc 56%,#6a7a90 74%,#38424f 100%",
        "stroke": "3px #171b22", "depth": 8, "depthColor": "#2a313b", "glow": 10, "glowColor": "rgba(200,215,235,.5)"},
    # ── 글래스 (반투명 유리, 요즘 트렌드) ──
    5: {"name": "💎 블루 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#2a6bff",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(228,240,255,.82) 20%,rgba(150,190,255,.5) 46%,rgba(70,130,255,.42) 56%,rgba(30,80,220,.62) 100%)",
        "glowCore": "#2a6bff", "stroke": "2px rgba(255,255,255,.55)", "glow": 16, "glowColor": "rgba(90,150,255,.55)"},
    6: {"name": "🩷 핑크 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#ff4fa0",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(255,232,244,.82) 20%,rgba(255,170,210,.5) 46%,rgba(255,110,175,.44) 56%,rgba(220,40,120,.62) 100%)",
        "glowCore": "#ff5fae", "stroke": "2px rgba(255,255,255,.6)", "glow": 16, "glowColor": "rgba(255,130,190,.55)"},
    7: {"name": "💚 민트 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#17d99a",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(228,255,246,.82) 20%,rgba(150,255,215,.5) 46%,rgba(60,225,175,.44) 56%,rgba(10,160,115,.62) 100%)",
        "glowCore": "#1fe3a6", "stroke": "2px rgba(255,255,255,.6)", "glow": 16, "glowColor": "rgba(80,240,195,.55)"},
    # ── 홀로그램 (무지개, Y2K) ──
    8: {"name": "🌈 홀로그램", "style": "holo", "font": "BlackHanSans", "effect": "flow", "accent": "#b98aff",
        "grad": "#ff5fd2 0%,#9b6bff 22%,#58d7ff 44%,#5effc4 62%,#fff07a 80%,#ff7ad1 100%",
        "stroke": "2px rgba(255,255,255,.7)", "glow": 15, "glowColor": "rgba(190,140,255,.6)"},
    9: {"name": "🌌 퍼플 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#c79bff",
        "grad": "#ffffff 0%,#efe3ff 14%,#c79bff 30%,#9a5cff 46%,#ffffff 50%,#b78aff 56%,#7a33e6 70%,#3f1486 88%,#1c0640 100%",
        "stroke": "3px #15062e", "depth": 8, "depthColor": "#2a0a52", "glow": 14, "glowColor": "rgba(170,100,255,.55)"},
    10: {"name": "💠 민트 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "pulse", "accent": "#7dffd6",
        "grad": "#ffffff 0%,#d9fff3 16%,#6effd0 34%,#15e6a8 50%,#eafff8 54%,#10c793 64%,#0a7d5c 84%,#044033 100%",
        "stroke": "3px #022b20", "depth": 7, "depthColor": "#064a38", "glow": 16, "glowColor": "rgba(70,255,210,.6)"},
    # ── 크롬 추가 색 (2026-12-10 오너 '색 더') ──
    11: {"name": "🟠 오렌지 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#ff9d2e",
        "grad": "#fffaf2 0%,#ffe6c0 16%,#ffb866 32%,#ff8a1e 46%,#fff4e6 50%,#f57a12 56%,#b85a0c 76%,#5a2e06 100%",
        "stroke": "3px #2e1505", "depth": 8, "depthColor": "#5a3208", "glow": 13, "glowColor": "rgba(255,150,40,.55)"},
    12: {"name": "🩷 핑크 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#ff5aa6",
        "grad": "#fff5fa 0%,#ffd9ec 16%,#ff9ec8 32%,#ff5aa6 46%,#fff0f7 50%,#f03d8e 56%,#b01a5e 76%,#5a0a2e 100%",
        "stroke": "3px #2e0518", "depth": 8, "depthColor": "#5a0a30", "glow": 13, "glowColor": "rgba(255,90,170,.55)"},
    13: {"name": "💚 그린 크롬", "style": "chrome", "font": "BlackHanSans", "effect": "shine", "accent": "#2ee65a",
        "grad": "#f4fff6 0%,#d0ffd9 16%,#7cffa0 32%,#1ee65a 46%,#eafff0 50%,#12c74a 56%,#0a7d30 76%,#04401a 100%",
        "stroke": "3px #052e12", "depth": 8, "depthColor": "#085a28", "glow": 13, "glowColor": "rgba(60,230,90,.55)"},
    # ── 글래스 추가 색 ──
    14: {"name": "🟣 퍼플 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#8a4cff",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(240,232,255,.82) 20%,rgba(190,150,255,.5) 46%,rgba(140,80,255,.44) 56%,rgba(90,30,200,.62) 100%)",
        "glowCore": "#8a4cff", "stroke": "2px rgba(255,255,255,.6)", "glow": 16, "glowColor": "rgba(150,100,255,.55)"},
    15: {"name": "🟡 골드 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#f2bc12",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(255,248,224,.82) 20%,rgba(255,225,130,.5) 46%,rgba(245,195,30,.46) 56%,rgba(180,130,20,.62) 100%)",
        "glowCore": "#f2bc12", "stroke": "2px rgba(255,255,255,.6)", "glow": 16, "glowColor": "rgba(255,210,90,.55)"},
    16: {"name": "❤️ 레드 글래스", "style": "glass", "font": "BlackHanSans", "effect": "pulse", "accent": "#ff3d3d",
        "glassGrad": "linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(255,230,230,.82) 20%,rgba(255,150,150,.5) 46%,rgba(255,70,70,.46) 56%,rgba(200,20,20,.62) 100%)",
        "glowCore": "#ff3d3d", "stroke": "2px rgba(255,255,255,.6)", "glow": 16, "glowColor": "rgba(255,90,90,.55)"},
    # ── 💡 네온 (흰 코어 + 색 테두리 + 다중 글로우) ──
    17: {"name": "🩵 네온 사이안", "style": "neon", "font": "BlackHanSans", "effect": "flicker", "accent": "#2bf5ff",
        "neon": "#2bf5ff", "glow": 14, "glowColor": "rgba(43,245,255,.8)"},
    18: {"name": "💗 네온 핑크", "style": "neon", "font": "BlackHanSans", "effect": "flicker", "accent": "#ff4fd0",
        "neon": "#ff4fd0", "glow": 14, "glowColor": "rgba(255,80,210,.8)"},
    # ── 🔥 불 ──
    19: {"name": "🔥 불꽃", "style": "fire", "font": "BlackHanSans", "effect": "flicker", "accent": "#ff7a1e",
        "grad": "#fff7d6 0%,#ffe08a 18%,#ffb02e 38%,#ff6a14 58%,#ff2e0e 78%,#b31400 100%",
        "stroke": "3px #5a1400", "glow": 18, "glowColor": "rgba(255,120,30,.72)"},
    # ── 🌸 홀로 변형 ──
    20: {"name": "🌸 파스텔 홀로", "style": "holo", "font": "BlackHanSans", "effect": "flow", "accent": "#d1a0ff",
        "grad": "#ffd1ec 0%,#d1c4ff 25%,#c4f0ff 50%,#d1ffe0 72%,#fff6c4 100%",
        "stroke": "2px rgba(255,255,255,.7)", "glow": 15, "glowColor": "rgba(210,160,255,.6)"},
}
DEFAULT_TEMPLATE = 2

# 재질 설명 (주문 메뉴용)
STYLE_LABEL = {"chrome": "금속", "glass": "유리", "holo": "무지개", "fire": "불", "neon": "네온"}
# 효과 사람말 이름 (주문 메뉴·안내). flip·sweep 은 타일 단위 순차 효과(anim.js EFFECTS 아님 — make_flip_tiles/빛쓸기).
EFFECT_LABEL = {
    "flip": "순차 뒤집기", "sweep": "빛쓸기", "shine": "빛 흐름", "shimmer": "광택",
    "pulse": "숨쉬는 글로우", "blur": "흐림↔선명", "flicker": "네온 깜빡", "flow": "색 흐름",
    "rock": "3D 흔들", "none": "정지",
}
EFFECTS = ("shine", "shimmer", "pulse", "blur", "flicker", "flow", "rock", "none")
_RENDER_SKIP = {"name", "accent"}   # title_spec 이 템플릿에서 안 넘기는 키


def template(n) -> dict:
    """번호 → 템플릿 값 (없으면 기본). 숫자 아니어도 안전."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DEFAULT_TEMPLATE
    return TEMPLATES.get(n, TEMPLATES[DEFAULT_TEMPLATE])


# ── 주문서 파서 (사람이 쉽게 쓴 칸 채우기 → 구조화) ───────────────────────────
_KEYS = {
    "상호": "title", "제목": "title", "이름": "title", "타이틀": "title",
    "한줄": "sub", "부제": "sub", "소개": "sub", "슬로건": "sub",
    "문의": "contact", "연락": "contact", "상담": "contact",
    "코드": "code", "가입코드": "code", "추천코드": "code",
}
_CONTENT = re.compile(r"^내용\s*([1-4])$")
_TEMPLATE_KEY = re.compile(r"^(템플릿|디자인|번호)$")
_LEAD_NUM = re.compile(r"^\s*(\d{1,2})\s*$")        # 맨 앞 줄에 번호만 (예: 3)
_SKIP = {"", "-", "—", "–", "(없음)", "없음"}


def _clip(v: str) -> str:
    return v.strip()[:MAX_LINE]


def strip_marks(s: str) -> str:
    """*강조* 별표를 떼고 순수 글자만 (렌더 글자 길이·제목용)."""
    return s.replace("*", "")


def spans(s: str) -> list[tuple[str, bool]]:
    """'가입 *즉시* 지급' → [('가입 ',False),('즉시',True),(' 지급',False)] (강조 구간 표시, 레이아웃 렌더가 색 입힘)."""
    out, emph = [], False
    for part in re.split(r"(\*)", s):
        if part == "*":
            emph = not emph
            continue
        if part:
            out.append((part, emph))
    return out


def parse_order(text: str) -> dict:
    """주문서 글 → {template, title, sub, lines[], contact, code}. 칸은 어떤 순서든·일부만 있어도 됨. 빈 줄/'-' 는 건너뜀."""
    order: dict = {"template": None, "title": "", "sub": "", "lines": [], "contact": "", "code": ""}
    content: dict[int, str] = {}
    for i, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line:
            continue
        if order["template"] is None and (m := _LEAD_NUM.match(line)):   # 맨 앞 '3' = 템플릿 번호
            order["template"] = int(m.group(1))
            continue
        # '키: 값' (콜론 전각/반각)
        m = re.match(r"^([^:：]{1,8})[:：]\s*(.*)$", line)
        if not m:
            # 콜론 없는 줄: 제목이 아직 없으면 제목으로 (관대하게)
            if not order["title"] and len(line) <= MAX_LINE * 2:
                order["title"] = _clip(line)
            continue
        key, val = m.group(1).strip(), m.group(2).strip()
        if _TEMPLATE_KEY.match(key):
            order["template"] = val
            continue
        if val in _SKIP:
            continue
        if (cm := _CONTENT.match(key)):
            content[int(cm.group(1))] = _clip(val)
        elif key in _KEYS:
            order[_KEYS[key]] = _clip(val)
    order["lines"] = [content[k] for k in sorted(content) if content[k]][:MAX_CONTENT]
    return order


# ── 복사용 주문서 + 안내 (사람이 쉽게) ───────────────────────────────────────
ORDER_FORM = (
    "상호: 일루왕\n"
    "한줄: 업계 1위 소통방\n"
    "내용1: 신규 *가입머니* 지급\n"
    "내용2: 페이백 최대 *20%*\n"
    "내용3: 24시간 *콜센터* 운영\n"
    "내용4: 매일 *출석* 이벤트\n"
    "문의: @illuwang\n"
    "코드: 7777")

HOWTO = (
    "📋 <b>전광판 주문서</b> — 위 예시를 복사해서 <b>칸만 바꿔</b> 보내면 돼요.\n"
    "· <b>*별표*</b> 로 감싼 글자만 <b>색 강조</b> → 배너 <b>*30%*</b> 할인\n"
    "· 안 쓸 줄은 비우거나 <b>-</b> → 내용4: -\n"
    "· 한 줄 <b>16자</b>까지 · 맨 위에 <b>번호</b>만 쓰면 그 디자인 (예: 2)\n"
    "· 간단히는 <b>번호 + 글자</b> 한 줄도 돼요 → <code>2 일루왕</code>")


def catalog_text() -> str:
    """번호 카탈로그 (템플릿 목록)."""
    rows = "\n".join(f"{n}. {t['name']}" for n, t in sorted(TEMPLATES.items()))
    return "✨ <b>전광판 디자인</b> (번호 고르기)\n" + rows + "\n\n" + HOWTO


# ── 🅱️ 시네마틱 조각 테마 (AI 배경 + 글자 → 타일, 트랙 B) — 주문서 프리셋 ───────────
# 하드코딩 아님: 손님 말 → 이 중 하나 골라 AI(grok 영상/gpt-image)로 배경 생성 → 글자 얹고 → 타일.
# prompt = AI 배경 프롬프트(영어·글자 없음 — 글자는 소담이 깔끔히 얹음). motion = 기본 움직임.
CINEMATIC: dict[int, dict] = {
    1: {"name": "☁️ 황금 구름·빛", "emoji": "☁️", "motion": "flip",
        "prompt": "cinematic luminous golden clouds with god rays, floating gold dust particles, dark luxury background, highly detailed, no text"},
    2: {"name": "🗿 황금 신상", "emoji": "🗿", "motion": "flip",
        "prompt": "majestic golden greek god statue, glowing divine clouds, dramatic god rays, cinematic, ornate, no text"},
    3: {"name": "🐉 금룡·동양 운무", "emoji": "🐉", "motion": "sweep",
        "prompt": "golden oriental dragon coiling through misty clouds, east asian fantasy, gold particles, dramatic, no text"},
    4: {"name": "🌃 네온 사이버 도시", "emoji": "🌃", "motion": "flicker",
        "prompt": "futuristic neon cyberpunk city skyline at night, glowing blue and magenta lights, rain reflections, cinematic, no text"},
    5: {"name": "🌌 우주·성운", "emoji": "🌌", "motion": "flow",
        "prompt": "deep space nebula, swirling purple and blue galaxy, stars and cosmic dust, cinematic, no text"},
    6: {"name": "🔥 화염·에너지", "emoji": "🔥", "motion": "flicker",
        "prompt": "explosive golden fire energy aura, flying embers and sparks, dark dramatic background, powerful, cinematic, no text"},
    7: {"name": "💎 보석 궁전", "emoji": "💎", "motion": "shimmer",
        "prompt": "luxurious diamond and gold palace hall, glittering jewels, crystal chandeliers, opulent, cinematic, no text"},
    8: {"name": "🌊 물·파도 청량", "emoji": "🌊", "motion": "flow",
        "prompt": "clean turquoise ocean waves with light caustics, water splash, fresh bright cinematic, no text"},
    9: {"name": "🛡️ 왕관·엠블럼", "emoji": "🛡️", "motion": "sweep",
        "prompt": "golden royal crown and heraldic emblem, luxury gold crest, dark velvet background, cinematic, no text"},
    10: {"name": "🎨 커스텀(원하는 대로)", "emoji": "✨", "motion": "flip", "prompt": ""},   # 손님 말을 그대로 AI 배경 프롬프트로
}
DEFAULT_CINEMATIC = 1


def cinematic(n) -> dict:
    """번호 → 시네마틱 테마 (없으면 기본). 숫자 아니어도 안전."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DEFAULT_CINEMATIC
    return CINEMATIC.get(n, CINEMATIC[DEFAULT_CINEMATIC])


def design_catalog_text() -> str:
    """🎨 두 트랙 전체 — 번호로 고르는 선택형 카탈로그 + '이렇게 말하면 됨' 예시 (버튼 메뉴·AI·도움말 공용)."""
    a = "\n".join(f"A{n}. {t['name']}" for n, t in sorted(TEMPLATES.items()))
    b = "\n".join(f"B{n}. {c['name']}" for n, c in sorted(CINEMATIC.items()))
    motions = " · ".join(EFFECT_LABEL[e] for e in ("flip", "sweep", "flow", "flicker", "shimmer") if e in EFFECT_LABEL)
    return (
        "🎨 <b>소담 이모지 디자인</b> — 번호로 골라요\n\n"
        "🅰️ <b>글자 타일</b> (상호·문구, 바로 됨·무료)\n" + a + "\n\n"
        "🅱️ <b>시네마틱 조각</b> (AI 배경 + 글자, 고퀄·움직임)\n" + b + "\n\n"
        f"🎬 <b>움직임</b>: {motions}\n\n"
        "💬 <b>이렇게 말하면 돼요</b>\n"
        "· <code>일루왕 골드로 움직이는 이모지</code> (A2 + 뒤집기)\n"
        "· <code>청담 홀로그램 이모지</code> (A8)\n"
        "· <code>대문팀 황금신상 전광판 만들어</code> (B2)\n"
        "· <code>OTC방 금룡 느낌 움직이는 전광판</code> (B3 + 빛쓸기)")


# ── 주문서 → 제목 렌더 spec (cssfx) ──────────────────────────────────────────
def render_spec(text: str, tmpl, *, size: int = 200, effect: str | None = None) -> dict:
    """글자 + 템플릿 번호 → cssfx 렌더 스펙 (재질별 필드 전부 자동). effect 로 움직임 덮어쓰기."""
    t = template(tmpl)
    spec = {k: v for k, v in t.items() if k not in _RENDER_SKIP}   # style·grad/glassGrad·stroke·glow… 통째로
    spec["text"] = strip_marks(text)[:MAX_LINE]
    spec["size"] = size
    if effect in EFFECTS:
        spec["effect"] = effect
    return spec


def title_spec(order: dict, *, size: int = 200, effect: str | None = None) -> dict | None:
    """주문서의 상호(제목)를 템플릿 값으로 cssfx 스펙에. 제목 없으면 None. (멀티줄 배너 레이아웃은 다음 단계)"""
    title = order.get("title") or ""
    if not strip_marks(title):
        return None
    return render_spec(title, order.get("template"), size=size, effect=effect or order.get("effect"))
