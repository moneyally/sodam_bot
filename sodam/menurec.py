"""🍽 메뉴 추천 (점메추·저메추·야메추·뭐먹지). 2026-12-13 오너 요청.

배민·요기요는 공개 API 가 없고 크롤링은 법적 위험이라 안 씀. 대신 **프레임워크**:
메뉴마다 태그(카테고리·분위기·시간대)를 달아 두고, 코드가 시간대·기분(mood) 가중 랜덤으로 뽑는다
(AI 비용 0·즉시). '요즘 뜨는 인기 메뉴'는 소담이 이미 가진 web_search 로 (지도에 안내).

- 명령: .점메추 / .저메추 / .야메추 / .아메추 / .메뉴추천(=.뭐먹지, 지금 시각으로 시간대 자동)
- AI 도구 food_pick(slot, mood, count): '해장되는 야식 추천' → mood=해장 가중.
- 새 메뉴는 MENUS 에 (이름, 시간대들, 태그들) 한 줄 추가하면 끝. 하드코딩 '정해진 3개 프리셋'이 아니라
  부품(태그)+값(시간대·mood)으로 조합. 날씨 가중은 다음 단계(오너 결정 2026-12-13 '일단 시간대만').
"""
from __future__ import annotations

import random
import time

from .permissions import Role

# 시간대: 아침 점심 저녁 야식
SLOTS = ("아침", "점심", "저녁", "야식")

# (이름, 어울리는 시간대들, 태그들). 태그 = 카테고리·분위기 자유(해장·국물·매움·든든·가벼움·느끼·면·밥·고기·
# 분식·튀김·술안주·혼밥·디저트·한식·중식·일식·양식·아시안·치킨·해산물…). mood 는 이 태그와 맞춰 가중.
MENUS: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    # 한식 밥/국물
    ("김치찌개", ("점심", "저녁"), ("한식", "국물", "밥", "든든", "해장")),
    ("된장찌개", ("점심", "저녁"), ("한식", "국물", "밥", "든든")),
    ("순두부찌개", ("아침", "점심", "저녁"), ("한식", "국물", "밥", "해장", "가벼움")),
    ("부대찌개", ("점심", "저녁"), ("한식", "국물", "밥", "든든", "매움")),
    ("뼈해장국", ("아침", "점심", "야식"), ("한식", "국물", "해장", "든든")),
    ("콩나물국밥", ("아침", "점심", "야식"), ("한식", "국물", "해장", "가벼움")),
    ("순대국밥", ("아침", "점심", "저녁"), ("한식", "국물", "해장", "든든")),
    ("설렁탕", ("아침", "점심", "저녁"), ("한식", "국물", "든든", "가벼움")),
    ("육개장", ("점심", "저녁"), ("한식", "국물", "매움", "든든")),
    ("비빔밥", ("점심", "저녁"), ("한식", "밥", "가벼움", "혼밥")),
    ("제육볶음", ("점심", "저녁"), ("한식", "밥", "매움", "고기", "든든")),
    ("불고기", ("점심", "저녁"), ("한식", "밥", "고기", "든든")),
    ("김치볶음밥", ("점심", "저녁", "야식"), ("한식", "밥", "혼밥", "든든")),
    ("낙지볶음", ("저녁",), ("한식", "매움", "해산물", "술안주")),
    ("감자탕", ("저녁", "야식"), ("한식", "국물", "든든", "술안주")),
    # 고기/구이
    ("삼겹살", ("저녁",), ("한식", "고기", "술안주", "든든")),
    ("곱창", ("저녁", "야식"), ("한식", "고기", "술안주", "느끼")),
    ("닭갈비", ("점심", "저녁"), ("한식", "매움", "고기", "든든")),
    ("족발", ("저녁", "야식"), ("한식", "고기", "술안주", "든든")),
    ("보쌈", ("저녁", "야식"), ("한식", "고기", "술안주", "가벼움")),
    # 면
    ("냉면", ("점심", "저녁"), ("한식", "면", "가벼움")),
    ("칼국수", ("점심", "저녁"), ("한식", "면", "국물", "가벼움")),
    ("잔치국수", ("아침", "점심"), ("한식", "면", "국물", "가벼움", "혼밥")),
    ("라면", ("아침", "야식"), ("분식", "면", "국물", "혼밥", "야식")),
    ("비빔면", ("점심", "야식"), ("분식", "면", "매움", "혼밥")),
    # 분식
    ("떡볶이", ("점심", "저녁", "야식"), ("분식", "매움", "야식", "혼밥")),
    ("김밥", ("아침", "점심"), ("분식", "밥", "가벼움", "혼밥")),
    ("순대", ("저녁", "야식"), ("분식", "야식", "술안주")),
    ("튀김", ("저녁", "야식"), ("분식", "튀김", "느끼", "야식")),
    ("만두", ("점심", "야식"), ("분식", "든든", "혼밥")),
    # 중식
    ("짜장면", ("점심", "저녁"), ("중식", "면", "든든", "혼밥")),
    ("짬뽕", ("점심", "저녁"), ("중식", "면", "국물", "매움", "해장")),
    ("탕수육", ("저녁",), ("중식", "튀김", "느끼", "든든")),
    ("마라탕", ("점심", "저녁", "야식"), ("중식", "국물", "매움", "야식", "혼밥")),
    ("마라샹궈", ("저녁", "야식"), ("중식", "매움", "든든", "야식")),
    ("볶음밥", ("점심", "저녁"), ("중식", "밥", "든든", "혼밥")),
    # 일식
    ("초밥", ("점심", "저녁"), ("일식", "해산물", "가벼움")),
    ("돈까스", ("점심", "저녁"), ("일식", "튀김", "든든", "혼밥")),
    ("우동", ("아침", "점심", "야식"), ("일식", "면", "국물", "가벼움")),
    ("라멘", ("점심", "저녁", "야식"), ("일식", "면", "국물", "든든", "야식")),
    ("규동", ("점심", "저녁"), ("일식", "밥", "고기", "혼밥")),
    ("회", ("저녁",), ("일식", "해산물", "술안주", "가벼움")),
    # 양식
    ("파스타", ("점심", "저녁"), ("양식", "면", "느끼", "데이트")),
    ("피자", ("저녁", "야식"), ("양식", "느끼", "야식", "술안주")),
    ("스테이크", ("저녁",), ("양식", "고기", "든든", "데이트")),
    ("햄버거", ("점심", "야식"), ("양식", "튀김", "느끼", "혼밥", "야식")),
    ("리조또", ("점심", "저녁"), ("양식", "밥", "느끼", "가벼움")),
    # 치킨/야식
    ("후라이드치킨", ("저녁", "야식"), ("치킨", "튀김", "느끼", "야식", "술안주")),
    ("양념치킨", ("저녁", "야식"), ("치킨", "매움", "느끼", "야식", "술안주")),
    ("닭발", ("야식",), ("한식", "매움", "야식", "술안주")),
    ("곱창전골", ("저녁", "야식"), ("한식", "국물", "든든", "술안주")),
    # 아시안/기타
    ("쌀국수", ("점심", "저녁"), ("아시안", "면", "국물", "가벼움")),
    ("팟타이", ("점심", "저녁"), ("아시안", "면", "가벼움")),
    ("분짜", ("점심", "저녁"), ("아시안", "면", "가벼움")),
    ("카레", ("점심", "저녁"), ("아시안", "밥", "든든", "혼밥")),
    # 아침/가벼움
    ("샌드위치", ("아침", "점심"), ("양식", "가벼움", "혼밥")),
    ("토스트", ("아침",), ("분식", "가벼움", "혼밥")),
    ("죽", ("아침", "야식"), ("한식", "가벼움", "해장")),
    ("샐러드", ("점심",), ("양식", "가벼움", "혼밥")),
    # 디저트/간식
    ("빙수", ("저녁",), ("디저트", "가벼움")),
    ("와플", ("저녁",), ("디저트", "가벼움")),
]

COOLDOWN = 4.0            # 한 사람 쿨다운(초)
_last: dict[tuple[int, int], float] = {}   # (chat, user) → 마지막 시각 (메모리, 재시작 무해)
KST_OFFSET = 9 * 3600


def slot_now(now: float | None = None) -> str:
    """지금 한국 시각으로 시간대 자동: 야식(22~5)·아침(5~11)·점심(11~15)·저녁(15~22)."""
    h = int(((now if now is not None else time.time()) + KST_OFFSET) // 3600 % 24)
    if h < 5 or h >= 22:
        return "야식"
    if h < 11:
        return "아침"
    if h < 15:
        return "점심"
    return "저녁"


def pick(slot: str | None, moods=(), n: int = 3, rng: random.Random | None = None) -> list[str]:
    """시간대(slot, None=아무때나) + 기분(moods, 태그와 맞으면 가중) 가중 랜덤 n개(중복 없이)."""
    r = rng or random
    moodset = {m.strip() for m in moods if m and m.strip()}
    pool = [(name, tags) for name, slots, tags in MENUS if slot is None or slot in slots]
    if not pool:
        pool = [(name, tags) for name, _s, tags in MENUS]
    weighted = []
    for name, tags in pool:
        hits = sum(1 for m in moodset if any(m in t or t in m for t in tags))
        weighted.append((name, 1 + 3 * hits))   # mood 맞을수록 잘 뽑힘
    out: list[str] = []
    picks = weighted[:]
    for _ in range(min(n, len(picks))):
        total = sum(w for _n, w in picks)
        x = r.uniform(0, total)
        acc = 0.0
        for i, (name, w) in enumerate(picks):
            acc += w
            if x <= acc:
                out.append(name)
                picks.pop(i)
                break
    return out


def _format(slot: str, names: list[str]) -> str:
    emoji = {"아침": "🌅", "점심": "🍚", "저녁": "🍖", "야식": "🌙"}.get(slot, "🍽")
    body = "\n".join(f"{i}. <b>{n}</b>" for i, n in enumerate(names, 1))
    return f"{emoji} <b>{slot} 추천!</b>\n{body}\n\n다시 뽑기: 같은 명령 또 쳐 👀"


async def _reco(ctx, slot: str | None) -> None:
    key = (ctx.chat_id, ctx.user.id)
    now = time.monotonic()
    if now - _last.get(key, -1e9) < COOLDOWN:
        return
    _last[key] = now
    s = slot or slot_now()
    names = pick(s, n=3)
    if names:
        await ctx.reply(_format(s, names))


async def c_lunch(ctx):
    await _reco(ctx, "점심")


async def c_dinner(ctx):
    await _reco(ctx, "저녁")


async def c_latenight(ctx):
    await _reco(ctx, "야식")


async def c_breakfast(ctx):
    await _reco(ctx, "아침")


async def c_any(ctx):
    await _reco(ctx, None)   # 지금 시각으로 자동


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu→panels 순환 피함)."""
    from . import commands
    if any(c.fn is c_any for c in commands.COMMANDS):
        return
    cmds = [
        commands.Cmd(("점메추", "점심추천", "점심뭐먹지"), c_lunch, Role.MEMBER,
                     help="점심 메뉴 추천", group="재미", dm_ok=True),
        commands.Cmd(("저메추", "저녁추천", "저녁뭐먹지"), c_dinner, Role.MEMBER,
                     help="저녁 메뉴 추천", group="재미", dm_ok=True),
        commands.Cmd(("야메추", "야식추천", "야식뭐먹지"), c_latenight, Role.MEMBER,
                     help="야식 메뉴 추천", group="재미", dm_ok=True),
        commands.Cmd(("아메추", "아침추천"), c_breakfast, Role.MEMBER,
                     help="아침 메뉴 추천", group="재미", dm_ok=True),
        commands.Cmd(("메뉴추천", "뭐먹지", "메추"), c_any, Role.MEMBER,
                     help="지금 시각에 맞는 메뉴 추천", group="재미", dm_ok=True),
    ]
    for cmd in cmds:
        commands.COMMANDS.append(cmd)
        for nm in cmd.names:
            commands._INDEX.setdefault(nm.lower(), cmd)


# ── AI 도구 (누구나, 방·1:1) ────────────────────────────────
from .tools import Tool, ToolCtx, register_tool   # noqa: E402


async def t_food_pick(ctx: ToolCtx, a: dict) -> str:
    raw_slot = str(a.get("slot", "") or "").strip()
    alias = {"점심": "점심", "lunch": "점심", "저녁": "저녁", "dinner": "저녁",
             "야식": "야식", "밤": "야식", "아침": "아침", "breakfast": "아침"}
    slot = alias.get(raw_slot) or (None if raw_slot in ("", "아무때나", "지금", "all") else None)
    if slot is None and raw_slot not in ("", "아무때나", "지금", "all"):
        slot = slot_now()
    if slot is None:
        slot = slot_now()
    mood = a.get("mood", [])
    if isinstance(mood, str):
        mood = [m for m in mood.replace(",", " ").split() if m]
    try:
        n = max(1, min(5, int(a.get("count", 3))))
    except (TypeError, ValueError):
        n = 3
    names = pick(slot, mood, n)
    if not names:
        return "추천할 메뉴를 못 골랐어요."
    label = "·".join(mood) if mood else ""
    head = f"{slot}{(' · ' + label) if label else ''} 추천"
    return f"{head}: " + ", ".join(names) + " (취향 알려주면 더 맞춰서 골라줄게요)"


register_tool(Tool(
    "food_pick",
    "메뉴를 추천한다 — '점메추/저메추/야메추/뭐먹지/오늘 뭐먹지'. slot=점심·저녁·야식·아침(없으면 지금 시각 자동), "
    "mood=기분·취향 낱말 목록(해장·국물·매움·든든·가벼움·느끼·면·밥·고기·분식·튀김·술안주·혼밥·디저트 등), count=개수(1~5). "
    "'요즘 인기/뜨는 메뉴'처럼 실시간 유행을 물으면 이 도구 말고 web_search 로 찾는다.",
    {"slot": {"type": "string", "description": "점심·저녁·야식·아침 (없으면 지금 시각 자동)"},
     "mood": {"type": "array", "items": {"type": "string"}, "description": "기분·취향 낱말 (해장·매움·가벼움 등)"},
     "count": {"type": "integer", "description": "추천 개수 1~5 (기본 3)"}},
    [], t_food_pick, Role.MEMBER), read_only=True)
