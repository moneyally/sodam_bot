"""🎁 말로 포인트 받기 — '소담아 1억 줘' · '소담아 1조 3000억 내놔' · '김치찜님 1억 넣어줘'
· '김치찜 찹츄 밀레 1억씩'·'전부 1억씩'·'관리자들 1억씩' (이름·@태그·답장).

2026-12-25 오너 '중앙정보국 — 소담이한테 포인트 요청하면 게임 포인트 얼마든 줄 수 있게'. 실제로 AI 에 맡기니
'1조? 내 지갑은 아직 생성도 안 됐는데 ㅋㅋ' 하고 농담만 했음 → 코드로 바로 (AI 0원, handlers 의 fast_request 자리).

방 설정 casino_ask **기본 꺼짐** (켠 방만, 누구나). 한 번에 casino_ask_max 까지, 금액 없이 '포인트 줘' 는 casino_ask_default.
포인트(P)는 이 방 게임 점수일 뿐 — 돈·환전 없음. 원장엔 'ask:<부탁한 사람>' 으로 남음.
"""
from __future__ import annotations

import logging
import re
import time
from types import SimpleNamespace

from ..settings import register_setting
from ..util import esc, mention, name_key, user_name
from . import core
from .core import fmt

register_setting("casino_ask", False, "말로 포인트 받기 ('소담아 1억 줘', 누구나)")
register_setting("casino_ask_max", 1_000_000_000_000_000, "말로 포인트 받기 — 한 번에 최대", range_=(1_000, 1_000_000_000_000_000))
register_setting("casino_ask_default", 100_000_000, "말로 포인트 받기 — 금액을 안 말했을 때", range_=(1_000, 1_000_000_000_000))

log = logging.getLogger(__name__)
BALANCE_CAP = 9 * 10 ** 17      # 저장 칸(64비트) 넘지 않게
GAP = 2.0                       # 같은 사람 연타 간격(초)
_last: dict[tuple[int, int], float] = {}

_UNIT = {"조": 10 ** 12, "억": 10 ** 8, "만": 10 ** 4, "천": 1_000, "백": 100}
_HEAD = {"천": 1_000, "백": 100, "십": 10, "": 1}
_PART = re.compile(r"(\d+(?:\.\d+)?|한|두|세|네)?\s?(천|백|십)?(조|억|만)|(\d+(?:\.\d+)?)?\s?(천|백)(?![가-힣]*(?:만|억|조))")
_BARE = re.compile(r"\s?(?=$|[원점씩pP]|포인|줘|주|내|달|좀|만\s|정도|을|\s)")   # 숫자 없는 '천만 줘'·'1억만' 뒤에 올 수 있는 것
_WORD = {"한": 1, "두": 2, "세": 3, "네": 4}
_GIVE = re.compile(r"줘|주라|주세요|주십|줄래|주셈|주삼|줍|달라|다오|내놔|내놓|충전|쏴|쏘|넣어|채워|지급|플리즈|제발|ㄱㄱ|콜|필요해|죠|주떼|주쇼")
_NOUN = re.compile(r"포인트|포인|게임\s?머니|게임\s?돈|칩|(?<![가-힣])돈(?=\s|을|좀|도|$)")
# 베팅·게임·시세 이야기는 포인트 달라는 말이 아님
_OTHER = re.compile(r"배팅|베팅|벳|바카라|블랙잭|슬롯|홀짝|룰렛|주사위|사다리|경마|그래프|하이로우|가위바위보|걸어|테더|usdt|달러|환율|시세|"
                    r"코인|현금|원화|계좌|송금|환전|빼|뺏|가져|회수|노래|틀어|그려|만들|알려|사진|스티커|벌|땄|땀|잃|있어|있냐|모았|순위|랭킹", re.I)
_PUT = re.compile(r"넣어|충전|쏴|쏘|지급|채워|보내")       # '○○ 넣어줘' — 받을 사람을 말하는 부탁
_ME, _MY = {"나", "저", "me"}, {"내", "제", "우리"}
_THIS = re.compile(r"얘|쟤|걔|(?:이|그|저)\s?(?:사람|분|친구)")
_ADMINS = re.compile(r"(?:방\s?)?(?:관리자|운영진)(?:들)?(?:\s?(?:전부|모두|전원|다))?(?:님들|님)?(?:한테|에게|께)?")
_OWNER = re.compile(r"(?<![가-힣])(?:방장|소유자)(?:님)?(?:한테|에게|께)?(?![가-힣])")
_ALL = re.compile(r"(?:(?:여기|이\s?방|우리\s?방|방에?|모든)\s?(?:있는\s?)?)?(?:사람|인원|멤버|애|참가자)들?\s?(?:전부|모두|전원|다)(?:한테|에게)?|"
                  r"모든\s?(?:사람|인원|멤버|참가자)들?(?:한테|에게)?|(?:사람|멤버|애)들(?:한테|에게)?|(?<![가-힣])(?:전부|모두|전원|다들|여러분|전체)(?:한테|에게)?(?![가-힣])")
_MARK = re.compile(r"(?:님들|님|씨)?(?:한테도?|에게도?|께)$|(?:님들|님|씨)(?:이랑|랑|하고|과|와|도)?$|(?:이랑|랑|하고)$")
_TAIL = re.compile(r"(?:과|와|도|은|는|이|가|꺼|것)$")
# 이름이 아닌 말 (이걸 '못 찾은 사람'으로 안 봄)
_FILL = re.compile(r"^(?:소담\S*|형|누나|언니|오빠|사장|대표|선생|고객|회원|좀|쫌|빨리|얼른|지금|당장|바로|어서|더|또|다시|한번|한번만|그냥|제발|각각|각자|씩|각|"
                   r"정도|정도만|만|원|원만|을|를|은|는|이|가|도|에|로|아|야|님|또한|그리고|하고|및|같이|동시에|한꺼번에|일단|이제|아까|오늘|여기|게임\S*|포인트?\S*|머니\S*|돈\S*|칩\S*|지갑\S*|통장\S*|"
                   r"잔액\S*|보유금\S*|공짜\S*|무료\S*|선물\S*|크리스마스\S*|진짜|정말|아니|응|네|야야|해|해줘|해라|[ㄱ-ㅎㅏ-ㅣpP]+)$")
MAX_PEOPLE = 200


def big_amount(text: str) -> int | None:
    """'1조 3000억' · '3억5천' · '천만' · '500만원' · '1,000,000' → 숫자. 없으면 None."""
    return _amount(text)[0]


def _amount(text: str) -> tuple[int | None, str]:
    """(금액, 금액을 뺀 나머지 글)."""
    t = re.sub(r"(?<=\d),(?=\d{3})", "", re.sub(r"@\w+", " ", text))   # 아이디 속 숫자는 금액이 아님
    total, first, last_end, big = 0, 0, None, 0
    for m in _PART.finditer(t):
        if not (m.group(1) or m.group(4)) and not (_BARE.match(t, m.end()) and not re.match(r"[가-힣]", t[m.start() - 1:m.start()])
                                                  and (last_end is None or last_end != m.start())):
            continue                                # '만나 줘'·'천천히'·'조심해' 의 만·천·조
        if last_end is not None and t[last_end:m.start()].strip():
            break                                   # 떨어진 딴 숫자는 안 더함
        if m.group(3):
            n = _WORD.get(m.group(1) or "") or float(m.group(1) or 1)
            v = n * _HEAD[m.group(2) or ""] * _UNIT[m.group(3)]
            big = _UNIT[m.group(3)]
        else:
            v = float(m.group(4) or 1) * _UNIT[m.group(5)]
            if big == 10 ** 8:                      # '3억 5천' = 3억 5천만
                v *= 10 ** 4
        total += round(v)
        first = m.start() if last_end is None else first
        last_end = m.end()
    if total:
        return total, t[:first] + " " + t[last_end:]
    m = re.search(r"(?<![\d@#:/.])(\d{3,16})(?!\d|\s?(?:명|시|분|개|초|일|번|위|살|년|월|판|%|등))", t)
    return (int(m.group(1)), t[:m.start()] + " " + t[m.end():]) if m else (None, t)


def asked(request: str) -> int | None:
    """포인트를 달라는 말이면 금액 (금액을 안 말했으면 0), 아니면 None."""
    t = " ".join((request or "").split())
    if not t or len(t) > 60 or _OTHER.search(t):
        return None
    n = big_amount(t)
    noun = bool(_NOUN.search(t))
    if not _GIVE.search(t) and not (n and noun):    # '500만 포인트' 만 말해도 달라는 말
        return None
    if n:
        return n
    return 0 if noun else None


async def _people(svc, bot, msg, request: str) -> tuple[dict[int, object], list[str], list[str], str]:
    """(받을 사람들, 못 찾은 이름, 여러 명이라 못 고른 이름, 이름을 뺀 나머지 글). 아무도 안 말했으면 빈 dict (→ 본인)."""
    found: dict[int, object] = {}
    missing: list[str] = []
    twice: list[str] = []
    cid, t = msg.chat_id, request

    def add(u) -> None:
        found.setdefault(u.id, u)

    rows = await svc.db._all(
        "SELECT u.user_id, u.username, u.first_name, u.last_name FROM users u JOIN members m ON m.user_id=u.user_id "
        "WHERE m.chat_id=? AND u.is_bot=0 AND u.user_id NOT IN (SELECT user_id FROM member_left WHERE chat_id=?)", (cid, cid))
    for e in msg.entities or ():
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            add(e.user)
            t = t.replace(msg.parse_entity(e), " ")
        elif e.type == "mention":
            name = msg.parse_entity(e).lstrip("@")
            row = next((r for r in rows if (r["username"] or "").lower() == name.lower()), None)
            if row:
                add(_user(row))
            elif not name.lower().endswith("bot"):
                missing.append("@" + name)
    t = re.sub(r"@\w+", " ", t)
    t = re.sub(r"\s+(?=(?:님들|님|씨|한테|에게)(?:한테도?|에게도?|께|이랑|랑|하고|과|와|도)?(?:[\s,]|$))", "", t)   # '밀레 님한테'
    # ① 이름 그대로 (띄어쓰기·숫자·'코인' 이 든 이름도) — 긴 이름부터
    for r in sorted(rows, key=lambda r: -len(r["first_name"] or "")):
        nm = " ".join((r["first_name"] or "").split())
        if len(name_key(nm)) < 2 or _FILL.match(nm) or sum(name_key(x["first_name"]) == name_key(nm) for x in rows) > 1:
            continue
        m = re.search(r"(?<![0-9A-Za-z가-힣])" + re.escape(nm) + r"(?=$|[^0-9A-Za-z가-힣]|님|씨|한테|에게|께|이랑|랑|하고|과|와|도(?:\s|$)|\d)", t, re.I)
        if m:
            add(_user(r))
            t = t[:m.start()] + " " + re.sub(r"^(?:님|씨)?(?:한테도?|에게도?|께|이랑|랑|하고|과|와|도)?", "", t[m.end():], count=1)
    # ② 관리자들·방장·전부
    admins, owner = _ADMINS.search(t), _OWNER.search(t)
    if admins or owner:
        t = _OWNER.sub(" ", _ADMINS.sub(" ", t))
        try:
            people = await bot.get_chat_administrators(cid)
        except Exception as e:                      # 연결·권한 문제 → 못 찾은 것으로 (부탁한 사람한테 안 넣음)
            log.info("ask admins failed: %r", e)
            people = []
            missing.append("관리자")
        for a in people:
            if not a.user.is_bot and (admins or a.status == "creator"):
                add(a.user)
    elif _ALL.search(t):
        t = _ALL.sub(" ", t)
        for r in rows[:MAX_PEOPLE]:
            add(_user(r))
    # ③ 남은 낱말 하나씩
    r = msg.reply_to_message
    who = r.from_user if r and r.from_user and not r.from_user.is_bot else None
    if _THIS.search(t):
        t = re.sub(_THIS.pattern + r"(?:한테도?|에게도?|께|이랑|랑|도)?", " ", t)
        if who:
            add(who)
    keep = []
    for tok in re.split(r"[\s,·/&+~!?.]+", _amount(t)[1]):
        bare = _MARK.sub("", tok)
        marked = bare != tok
        if not tok or _GIVE.search(tok):
            keep.append(tok)
            continue
        if not bare:                                # '1억 나한테' 처럼 이름은 앞에서 이미 뺌
            continue
        if bare in _ME or (marked and bare in _MY):
            add(msg.from_user)
            continue
        hit = _match(rows, tok, False) or _match(rows, bare, marked) or _match(rows, _TAIL.sub("", bare), False)
        if len(hit) == 1:
            add(_user(hit[0]))
        elif hit:
            twice.append(bare)
        elif _FILL.match(bare) or _NOUN.search(bare) or bare in _MY or not (marked or _PUT.search(t)):
            keep.append(tok)
        else:
            missing.append(bare)
    if not (found or missing or twice) and who and _PUT.search(t):
        add(who)                                    # 그 사람 글에 답장하며 '1억 넣어줘'
    # 나머지 글 = 금액 + 이름 아닌 말 (이름 속 '코인'·숫자에 안 속게)
    n = _amount(t)[0]
    return found, missing, twice, " ".join(([f"{n}원"] if n else []) + keep)


def _match(rows, word: str, loose: bool) -> list:
    """이름 = 낱말 (꾸밈 글꼴·투명 글자·이모지 빼고), 또는 이름 속 한 낱말('夢幻 밀레 (검정 부하)' 의 밀레). loose 면 일부만도."""
    key = name_key(word)
    if not key or (len(key) < 2 and not loose):
        return []
    hit = [r for r in rows if key in (name_key(r["first_name"]), (r["username"] or "").lower())]
    if not hit and len(key) >= 2:
        hit = [r for r in rows if key in {name_key(w) for w in re.split(r"[\s()\[\]|/_.-]+", r["first_name"] or "")}]
    if not hit and loose and len(key) >= 2:
        hit = [r for r in rows if key in name_key(r["first_name"])]
    return hit


def _user(row):
    return SimpleNamespace(id=row["user_id"], first_name=row["first_name"] or str(row["user_id"]), last_name=None,
                           full_name=row["first_name"] or str(row["user_id"]), username=row["username"], is_bot=False)


async def fast_request(svc, bot, msg, request: str) -> bool:
    """켠 방에서 '소담아 1억 줘' 면 바로 넣고 True. 아니면 False (→ AI 로)."""
    cid, user = msg.chat_id, msg.from_user
    if cid >= 0 or user is None or svc.cfg.bot_role == "main":
        return False
    s = await svc.db.get_settings(cid)
    if not (s.get("casino_ask") and s["casino_enabled"] and s["games_enabled"]):
        return False
    if len(request or "") > 200 or not (_GIVE.search(request) or _NOUN.search(request)):
        return False
    people, missing, twice, rest = await _people(svc, bot, msg, request)
    n = asked(rest)
    if n is None and people and _PUT.search(request) and not _OTHER.search(rest):
        n = 0                                       # '김치찜 넣어줘' — 금액 없이
    if n is None or not await svc.paid_features(cid):
        return False
    t = time.monotonic()
    if t - _last.get((cid, user.id), -1e9) < GAP:
        return True                                 # 연타는 조용히
    if len(_last) > 5000:
        _last.clear()
    _last[(cid, user.id)] = t
    note = "".join(f"\n'{esc(x)}' 님은 못 찾았어요." for x in missing) + "".join(f"\n'{esc(x)}' 님은 여러 명이에요." for x in twice)
    if note:
        note += " 그 사람 글에 답장하거나 @아이디로 말해 주세요!"
    if not people:
        if note:                                    # 못 찾았는데 부탁한 사람한테 넣어 버리지 않게
            await msg.reply_text(note.strip(), parse_mode="HTML")
            return True
        people = {user.id: user}
    cap = int(s.get("casino_ask_max") or 0)
    n = n or int(s.get("casino_ask_default") or 0)
    over = " (한 번에 최대)" if n > cap else ""
    n = min(n, cap)
    lines, last = [], 0
    for who in people.values():
        have = await core.balance(svc.db, cid, who.id)
        got = min(n, max(0, BALANCE_CAP - have))
        if got <= 0:
            lines.append(f"{mention(who.id, user_name(who))}님은 지갑이 꽉 찼어요")
            continue
        await svc.db._write("INSERT OR IGNORE INTO casino_accounts(chat_id, user_id, joined_at) VALUES(?,?,?)",
                            (cid, who.id, core.now()))
        last = await core.credit(svc.db, cid, who.id, got, f"ask:{user.id}")
        lines.append(f"{mention(who.id, user_name(who))}님 → {fmt(last)}")
    if len(people) == 1:
        text = (f"🎁 {mention(who.id, user_name(who))}님 <b>+{fmt(got)}</b>{over}\n잔액 {fmt(last)}" if last else lines[0] + ". 좀 쓰고 다시 와요!")
    else:
        text = f"🎁 {len(people)}명에게 <b>+{fmt(n)}</b>씩{over}\n" + "\n".join(lines[:20])
        if len(lines) > 20:
            text += f"\n외 {len(lines) - 20}명"
    await msg.reply_text(text + note, parse_mode="HTML")
    return True
