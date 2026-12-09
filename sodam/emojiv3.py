"""🎨 소담 이모지 v3 — 템플릿 값 라이브러리 + 주문서 파서 (설계 docs/EMOJI_V3_DESIGN.md).

손님은 '주문서'를 복사해 칸만 채운다(사람이 쉽게). 소담이 파싱 → 템플릿 값으로 cssfx 렌더 → 100×100 타일 → 팩.
템플릿 = 값(하드코딩 아님): 색 그라데이션·외곽선·입체·글로우·강조색·효과. 새 템플릿 = 여기 한 줄 추가.
"""
from __future__ import annotations

import re

MAX_LINE = 16            # 한 줄 글자 수 (DGPT 와 같음)
MAX_CONTENT = 4          # 내용 줄 최대

# ── 템플릿 값 라이브러리 (번호 → 값) ──────────────────────────────────────
# grad=금속 세로 그라데이션(반사띠 포함) · accent=*강조* 글자색 · effect=기본 움직임
TEMPLATES: dict[int, dict] = {
    1: {"name": "🔴 레드 크롬", "font": "BlackHanSans", "effect": "shine", "accent": "#ff5252",
        "grad": "#ffffff 0%,#ffe0e0 12%,#ff8f8f 26%,#ff3d3d 40%,#ffffff 49%,#ffd0d0 52%,#ff2626 60%,#c20000 78%,#6e0000 100%",
        "stroke": "3px #2a0505", "depth": 8, "depthColor": "#6a0000", "glow": 13, "glowColor": "rgba(255,70,70,.55)"},
    2: {"name": "👑 로열 골드", "font": "BlackHanSans", "effect": "shine", "accent": "#ffd23a",
        "grad": "#fffef2 0%,#fff3b0 16%,#ffe25a 32%,#f6c417 46%,#fffbe8 50%,#f2bc12 56%,#b8891c 76%,#6a4e12 100%",
        "stroke": "3px #241a05", "depth": 8, "depthColor": "#4a3608", "glow": 12, "glowColor": "rgba(255,205,60,.5)"},
    3: {"name": "🔵 블루 크롬", "font": "BlackHanSans", "effect": "shine", "accent": "#5aacff",
        "grad": "#ffffff 0%,#e6f3ff 14%,#8ec6ff 28%,#2e86ff 42%,#ffffff 49%,#bfe0ff 52%,#1a74ea 60%,#0a4bae 80%,#032256 100%",
        "stroke": "3px #04122e", "depth": 8, "depthColor": "#06234f", "glow": 13, "glowColor": "rgba(90,180,255,.55)"},
    4: {"name": "💠 네온 판", "font": "BlackHanSans", "effect": "pulse", "accent": "#7dffd6",
        "grad": "#ffffff 0%,#d9fff3 16%,#6effd0 34%,#15e6a8 50%,#eafff8 54%,#10c793 64%,#0a7d5c 84%,#044033 100%",
        "stroke": "3px #022b20", "depth": 7, "depthColor": "#064a38", "glow": 16, "glowColor": "rgba(70,255,210,.6)"},
    5: {"name": "🌌 퍼플 스페이스", "font": "BlackHanSans", "effect": "shine", "accent": "#c79bff",
        "grad": "#ffffff 0%,#efe3ff 14%,#c79bff 30%,#9a5cff 46%,#ffffff 50%,#b78aff 56%,#7a33e6 70%,#3f1486 88%,#1c0640 100%",
        "stroke": "3px #15062e", "depth": 8, "depthColor": "#2a0a52", "glow": 14, "glowColor": "rgba(170,100,255,.55)"},
    6: {"name": "⚪ 실버 크롬", "font": "BlackHanSans", "effect": "shine", "accent": "#dfe8f5",
        "grad": "#ffffff 0%,#eef3fa 16%,#b9c6d8 32%,#7e90a8 46%,#ffffff 50%,#aab8cc 56%,#6a7a90 74%,#38424f 100%",
        "stroke": "3px #171b22", "depth": 8, "depthColor": "#2a313b", "glow": 10, "glowColor": "rgba(200,215,235,.5)"},
}
DEFAULT_TEMPLATE = 1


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


# ── 주문서 → 제목 렌더 spec (cssfx) ──────────────────────────────────────────
def title_spec(order: dict, *, size: int = 200) -> dict | None:
    """주문서의 상호(제목)를 템플릿 값으로 cssfx 스펙에. 제목 없으면 None. (멀티줄 배너 레이아웃은 다음 단계)"""
    title = strip_marks(order.get("title") or "")
    if not title:
        return None
    t = template(order.get("template"))
    return {"text": title[:MAX_LINE], "size": size, "font": t["font"], "grad": t["grad"],
            "stroke": t["stroke"], "depth": t["depth"], "depthColor": t["depthColor"],
            "glow": t["glow"], "glowColor": t["glowColor"], "effect": t["effect"]}
