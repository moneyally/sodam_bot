"""💱 실시간 USDT ↔ 원 시세 (업자방용).

- 방에서 `50테더`·`249 usdt`·`150000원`·`100만원`·`5만테더` 처럼 치면 소담이 바로 변환해서 답한다
  (방 설정 rate_enabled 켜진 방만, 그룹 메시지 훅). 오탐 방지: 메시지 전체가 "숫자+단위"일 때만.
- `.시세`(별칭 환율·rate): 인자 있으면 변환, 없으면 현재가 3개(빗썸·업비트·구글=국제시장가). 설정과 무관하게 명령은 항상 됨 (1:1 도).
- AI 도구 rate_convert (panels/rates.py 에서 등록) — "소담아 500테더 얼마야".
- 시세 = 빗썸 USDT_KRW(주) → 업비트(폴백) → 코인게코. 전역 60초 캐시(외부 호출 분당 1회 = 레이트리밋 0.2%).
  거래소 약관상 '복제·배포'는 회색지대라 **참고용**으로만 표시, 지어내지 않음(sanity 800~2500원 밖·전부 실패면 "확인 불가").
  업비트는 Origin 헤더 붙이면 느려지므로 안 붙인다.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

import httpx

from . import hooks
from .permissions import Role
from .settings import register_setting

log = logging.getLogger(__name__)

UPBIT = "https://api.upbit.com/v1/ticker?markets=KRW-USDT"
BITHUMB = "https://api.bithumb.com/public/ticker/USDT_KRW"
COINGECKO = "https://api.coingecko.com/api/v3/simple/price?ids=tether&vs_currencies=krw"

MIN_KRW, MAX_KRW = 800.0, 2500.0     # 말도 안 되는 값 버리기 (오픈소스 공통 sanity)
CACHE_TTL = 60                        # 전역 캐시(초) — 외부 호출을 분당 1회로
STALE_OK = 300                        # 갱신 실패해도 이 안이면 직전 값 (초)
TIMEOUT = 5.0
TAIL = " (빗썸 기준·참고용)"

register_setting("rate_enabled", False, "💱 시세 조회")   # 토글 (bool) — UI 는 panels/rates.py register_toggle

_cache: dict = {"rate": None, "ts": 0.0}
_lock = asyncio.Lock()
_client: httpx.AsyncClient | None = None
_last: dict[tuple[int, int], float] = {}   # (방,사람) → 마지막 답 시각 (도배 방지)
USER_GAP = 2.0

# `.시세`(현재가)는 세 곳을 같이 보여 준다 (국내 거래소 2 + 국제시장가). 실측(2026-12-05): 빗썸 1378·업비트 1377·
# 코인게코 1316.73 ≈ 구글 파이낸스 테더 1316.37 → 코인게코가 구글이 쓰는 글로벌 집계가라 '구글(국제시장가)' 로 표기.
# 국내 거래소는 김치프리미엄으로 ~4% 비쌈. 변환(50테더→원)은 OTC 기준인 빗썸 1순위 그대로.
_DISPLAY = (("빗썸", "🟢 빗썸가"), ("업비트", "🔵 업비트가"), ("코인게코", "🌐 구글가"))
_all_cache: dict = {"rows": None, "ts": 0.0}


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True)   # Origin 헤더 없음 (업비트 느려짐 방지)
    return _client


def _sane(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if MIN_KRW <= v <= MAX_KRW else None


async def _fetch_upbit(c: httpx.AsyncClient) -> float | None:
    r = await c.get(UPBIT)
    r.raise_for_status()
    return _sane(r.json()[0]["trade_price"])


async def _fetch_bithumb(c: httpx.AsyncClient) -> float | None:
    r = await c.get(BITHUMB)
    r.raise_for_status()
    return _sane(r.json()["data"]["closing_price"])


async def _fetch_coingecko(c: httpx.AsyncClient) -> float | None:
    r = await c.get(COINGECKO)
    r.raise_for_status()
    return _sane(r.json()["tether"]["krw"])


SOURCES = (("빗썸", _fetch_bithumb), ("업비트", _fetch_upbit), ("코인게코", _fetch_coingecko))


async def fetch_rate() -> float | None:
    """외부 거래소에서 한 번 가져오기 (빗썸→업비트→코인게코 폴백). 캐시 안 씀."""
    c = await _get_client()
    for name, fn in SOURCES:
        try:
            v = await fn(c)
        except Exception as e:   # noqa: BLE001 — 어떤 오류든 다음 소스로
            log.warning("시세 소스 실패 %s: %s", name, e)
            continue
        if v is not None:
            return v
    return None


async def get_rate() -> tuple[float | None, bool]:
    """(1 USDT 당 원, stale). 60초 캐시 → 만료 시 새로. 실패해도 5분 안 캐시는 stale=True 로 씀. 둘 다 없으면 (None, False)."""
    now = time.time()
    async with _lock:
        if _cache["rate"] is not None and now - _cache["ts"] < CACHE_TTL:
            return _cache["rate"], False
        v = await fetch_rate()
        if v is not None:
            _cache["rate"], _cache["ts"] = v, now
            return v, False
        if _cache["rate"] is not None and now - _cache["ts"] < STALE_OK:
            return _cache["rate"], True
        return None, False


async def all_rates() -> dict[str, float | None]:
    """{소스이름: 원가 or None} — 세 곳 동시 조회, 60초 캐시. 현재가 3개 표시용 (변환은 get_rate 그대로)."""
    now = time.time()
    async with _lock:
        if _all_cache["rows"] is not None and now - _all_cache["ts"] < CACHE_TTL:
            return _all_cache["rows"]
        c = await _get_client()

        async def _one(fn):
            try:
                return await fn(c)
            except Exception as e:   # noqa: BLE001 — 한 곳 실패해도 나머지는 보여 줌
                log.warning("시세 소스 실패(현재가): %s", e)
                return None

        vals = await asyncio.gather(*(_one(fn) for _, fn in SOURCES))
        rows = {name: v for (name, _), v in zip(SOURCES, vals)}
        if any(v is not None for v in rows.values()):   # 전부 실패면 캐시 안 함 (지어내지 않음)
            _all_cache["rows"], _all_cache["ts"] = rows, now
        return rows


# ── 입력 파싱 ─────────────────────────────────────────────
_USDT_UNITS = ("usdt", "테더", "달러", "불", "tether")
_KRW_UNITS = ("원", "won", "krw", "₩")
_UNIT_RE = "|".join(re.escape(u) for u in (*_USDT_UNITS, *_KRW_UNITS))
# 금액(숫자 + 한글 자릿수 억·만·천·백·십 조합) + 단위. strict=True 면 메시지 전체가 이것뿐일 때만 (오탐 방지).
# 예전엔 만·억만 돼서 '3천원'·'1만3천원'·'5백테더' 가 안 먹혔음 (2026-12 오너).
_BODY = rf"((?:[\d,]+(?:\.\d+)?|[억만천백십])+)\s*({_UNIT_RE})"
_RE_STRICT = re.compile(rf"^\s*{_BODY}\s*[?!.]*$", re.I)
_RE_LOOSE = re.compile(_BODY, re.I)


def _parse_amount(s: str) -> float | None:
    """'3천'·'1만3천'·'70만'·'5백'·'십'·'1.5만'·'13,000' → 숫자. 한글 자릿수(억만천백십) 조합 지원."""
    s = s.replace(",", "").replace(" ", "")
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):   # 순수 숫자
        return float(s)
    toks = re.findall(r"\d+(?:\.\d+)?|[억만천백십]", s)
    if not toks or "".join(toks) != s:      # 알 수 없는 글자 섞이면 거절
        return None
    total = man = low = 0.0
    num: float | None = None
    for t in toks:
        if t == "억":
            total += ((man + low + (num or 0)) or 1) * 10 ** 8
            man = low = 0.0
            num = None
        elif t == "만":
            man += ((low + (num or 0)) or 1) * 10 ** 4
            low = 0.0
            num = None
        elif t in ("천", "백", "십"):
            low += (num if num is not None else 1) * {"천": 1000, "백": 100, "십": 10}[t]
            num = None
        else:
            num = float(t)
    return total + man + low + (num or 0)


def parse_query(text: str, *, strict: bool) -> tuple[float, str] | None:
    """-> (금액, 방향). 방향: 'u2k'=USDT→원, 'k2u'=원→USDT. 못 읽으면 None."""
    if not text:
        return None
    m = (_RE_STRICT.match if strict else _RE_LOOSE.search)(text.strip())
    if not m:
        return None
    amount = _parse_amount(m.group(1))
    if amount is None or amount <= 0:
        return None
    unit = m.group(2).lower()
    direction = "k2u" if unit in _KRW_UNITS else "u2k"
    return amount, direction


def _fmt_usdt(v: float) -> str:
    return f"{v:,.4f}".rstrip("0").rstrip(".")


def _won(v: float) -> str:
    """원화 — 반올림 없이 소수점까지 (정수면 소수점 생략). 구글가(코인게코)는 1316.73 처럼 소수 있음."""
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def answer(amount: float, direction: str, rate: float, stale: bool = False) -> str:
    tail = TAIL + (" · 갱신 실패로 직전 값" if stale else "")
    if direction == "u2k":
        return f"{_fmt_usdt(amount)} USDT는 약 {_won(amount * rate)}원 입니다.{tail}"
    return f"{_won(amount)}원은 약 {_fmt_usdt(amount / rate)} USDT 입니다.{tail}"


FAIL = "지금 시세를 못 가져왔어요 (거래소 응답 없음). 잠시 뒤 다시 해 줘."


async def convert_block(amount: float, direction: str, note: bool = True) -> str | None:
    """변환을 두 기준(빗썸가·구글가)으로 보여 줌. 예: 300테더 → 빗썸 413,400원 / 구글 395,100원.
    둘 다 못 가져오면 None. note=True 면 끝에 '· 참고용' 한 줄 (현재가 헤더와 같이 쓸 땐 False)."""
    rows = await all_rates()
    dom_name = "빗썸" if rows.get("빗썸") is not None else ("업비트" if rows.get("업비트") is not None else None)
    bases: list[tuple[str, float]] = []
    if dom_name:
        bases.append((f"🟢 {dom_name}가 기준", rows[dom_name]))      # 국내(거래소)
    if rows.get("코인게코") is not None:
        bases.append(("🌐 구글가 기준", rows["코인게코"]))            # 국제시장가
    if not bases:
        return None
    head = f"👉 {_fmt_usdt(amount)} USDT" if direction == "u2k" else f"👉 {_won(amount)}원"
    lines = [head]
    for label, rate in bases:
        val = f"{_won(amount * rate)}원" if direction == "u2k" else f"{_fmt_usdt(amount / rate)} USDT"
        lines.append(f"{label}  <b>{val}</b>")
    if note:
        lines.append("<i>· 참고용</i>")
    return "\n".join(lines)


async def reply_for(text: str, *, strict: bool) -> str | None:
    """입력 → 답 문자열 (매칭 안 되면 None). 명령·훅·AI 공통. 변환은 빗썸·구글 두 기준."""
    q = parse_query(text, strict=strict)
    if q is None:
        return None
    block = await convert_block(*q, note=True)
    return block or FAIL


async def current_line() -> str:
    """현재가 — 빗썸·업비트·구글(국제) 세 줄. 살아있는 소스만. 전부 실패면 FAIL."""
    rows = await all_rates()
    if not any(v is not None for v in rows.values()):
        return FAIL
    g = rows.get("코인게코")   # 국제시장가 = 김프(김치프리미엄) 기준
    lines = ["💱 <b>지금 1 USDT 시세</b>"]
    for name, label in _DISPLAY:
        v = rows.get(name)
        if v is None:
            continue
        kimp = ""
        if name != "코인게코" and g and g > 0:   # 국내가가 국제가보다 몇 % 비싼가
            kimp = f"  <i>(김프 {(v - g) / g * 100:+.1f}%)</i>"
        lines.append(f"{label}  <b>{_won(v)}원</b>{kimp}")
    lines.append("<i>· 참고용</i>")
    return "\n".join(lines)


# ── 즉답 (호칭·'얼마'가 붙어도 AI 안 거치고 코드로) ────────
# "소담아 500테더 얼마야" 처럼 소담을 불러도 순수 시세 질문이면 AI 왕복 없이 바로 답한다.
# 호칭·물음말을 떼고 남은 게 '금액+단위'뿐일 때만 (다른 낱말이 섞이면 None → 일반 대화로 AI 로 넘김 = 오탐 0).
_CALL_RE = re.compile(r"소담아|소담이|소담", re.I)
_ASK_RE = re.compile(
    r"얼마에요|얼마예요|얼마냐|얼만가요?|얼마야|얼마는|얼만|얼마|시세가|시세는|시세|환율이|환율은|환율|"
    r"몇\s*원|지금|요즘|현재가?|알려줘|알려|변환해?\s*줘?|변환|바꿔\s*줘?|바꿔|좀|이야|인가요?|해\s*줘|줘", re.I)
_TRAIL_RE = re.compile(r"[\s?!~.]+$")


def fast_body(text: str) -> str | None:
    """호칭·물음말을 뗀 뒤 남은 게 순수 '금액+단위'면 그 조각, 아니면 None."""
    t = (text or "").strip()
    if not t:
        return None
    t = _CALL_RE.sub(" ", t)
    t = _ASK_RE.sub(" ", t)
    t = _TRAIL_RE.sub("", " ".join(t.split())).strip()
    return t if t and _RE_STRICT.match(t) else None


async def fast_reply(svc, bot, msg, text: str) -> bool:
    """그룹에서 호칭+시세질문이면 AI 전에 코드로 즉답. True 면 handlers 가 AI 를 안 부른다."""
    if msg.chat_id > 0 or not msg.from_user or msg.from_user.is_bot:
        return False
    s = await svc.db.get_settings(msg.chat_id)
    if not s.get("rate_enabled"):
        return False
    body = fast_body(text)
    if body is None:
        return False
    # 호칭·물음 없는 '맨 숫자'(50테더)는 그룹훅 on_message 가 전담한다. handlers 가 훅을 asyncio.create_task 로
    # 메인 핸들러와 동시에 돌려서, 여기서도 답하면 _last 쿨다운을 둘 다 통과해 두 번 떴다 (2026-11-01 테더정산방).
    if not (_CALL_RE.search(text) or _ASK_RE.search(text)):
        return False
    now = time.time()
    key = (msg.chat_id, msg.from_user.id)
    if now - _last.get(key, 0.0) < USER_GAP:
        return True   # 쿨다운: 조용히 삼킴 (AI 로 안 넘김)
    out = await reply_for(body, strict=True)
    if out is None:
        return False
    _last[key] = now
    try:
        await msg.reply_text(out, parse_mode="HTML")
    except Exception as e:   # noqa: BLE001
        log.warning("시세 즉답 못 보냄 %s: %s", msg.chat_id, e)
    return True


# ── 그룹 훅 (맨 숫자) ─────────────────────────────────────
async def on_message(svc, bot, msg, role) -> None:
    if msg.chat_id > 0 or not msg.from_user or msg.from_user.is_bot or not (msg.text or "").strip():
        return
    s = await svc.db.get_settings(msg.chat_id)
    if not s.get("rate_enabled"):
        return
    now = time.time()
    key = (msg.chat_id, msg.from_user.id)
    if now - _last.get(key, 0.0) < USER_GAP:
        return
    out = await reply_for(_TRAIL_RE.sub("", (msg.text or "").strip()), strict=True)   # 끝 ?!~. 떼고 (맨 숫자+물음표도)
    if out is None:
        return
    _last[key] = now
    try:
        await msg.reply_text(out, parse_mode="HTML")
    except Exception as e:   # noqa: BLE001
        log.warning("시세 답 못 보냄 %s: %s", msg.chat_id, e)


hooks.add_group_message_hook(on_message)


# ── 다른 코인 (트론 TRX 등) — .시세(USDT) 와 별개, 같은 3소스·표시 틀 재사용 ──
# USDT 경로(위)는 하나도 안 건드린다. 코인마다 거래소 심볼·단위·sanity 범위만 다르다.
_COIN_UNITS = {"trx": ("trx", "트론", "트론코인", "트륵", "tron")}
COIN_CFG = {
    "trx": {"name": "TRX", "label": "트론", "upbit": "KRW-TRX", "bithumb": "TRX_KRW", "cg": "tron",
            "lo": 50.0, "hi": 5000.0},   # TRX 는 수백 원대 → USDT sanity(800~2500) 와 다름
}
_coin_cache: dict = {}   # coin → {"rows":…, "ts":…}


def _sane_range(v, lo: float, hi: float) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


async def _coin_rates(coin: str) -> dict:
    """{소스: 원가 or None} — 그 코인 세 곳 동시 조회, 60초 캐시 (코인별)."""
    cfg = COIN_CFG[coin]
    now = time.time()
    cache = _coin_cache.setdefault(coin, {"rows": None, "ts": 0.0})
    async with _lock:
        if cache["rows"] is not None and now - cache["ts"] < CACHE_TTL:
            return cache["rows"]
        c = await _get_client()

        async def one(kind: str):
            try:
                if kind == "빗썸":
                    r = await c.get(f"https://api.bithumb.com/public/ticker/{cfg['bithumb']}")
                    r.raise_for_status()
                    return _sane_range(r.json()["data"]["closing_price"], cfg["lo"], cfg["hi"])
                if kind == "업비트":
                    r = await c.get(f"https://api.upbit.com/v1/ticker?markets={cfg['upbit']}")
                    r.raise_for_status()
                    return _sane_range(r.json()[0]["trade_price"], cfg["lo"], cfg["hi"])
                r = await c.get(f"https://api.coingecko.com/api/v3/simple/price?ids={cfg['cg']}&vs_currencies=krw")
                r.raise_for_status()
                return _sane_range(r.json()[cfg["cg"]]["krw"], cfg["lo"], cfg["hi"])
            except Exception as e:   # noqa: BLE001
                log.warning("코인 시세 실패 %s %s: %s", coin, kind, e)
                return None

        vals = await asyncio.gather(one("빗썸"), one("업비트"), one("코인게코"))
        rows = dict(zip(("빗썸", "업비트", "코인게코"), vals))
        if any(v is not None for v in rows.values()):
            cache["rows"], cache["ts"] = rows, now
        return rows


def _coin_parse(text: str, coin: str) -> tuple[float, str] | None:
    units = "|".join(re.escape(u) for u in (*_COIN_UNITS[coin], *_KRW_UNITS))
    m = re.search(rf"((?:[\d,]+(?:\.\d+)?|[억만천백십])+)\s*({units})", (text or "").strip(), re.I)
    if not m:
        return None
    amount = _parse_amount(m.group(1))
    if amount is None or amount <= 0:
        return None
    return amount, ("k2u" if m.group(2).lower() in _KRW_UNITS else "u2k")


async def coin_line(coin: str) -> str:
    cfg = COIN_CFG[coin]
    rows = await _coin_rates(coin)
    if not any(v is not None for v in rows.values()):
        return FAIL
    g = rows.get("코인게코")
    lines = [f"💎 <b>지금 1 {cfg['name']} 시세</b>"]
    for name, label in _DISPLAY:
        v = rows.get(name)
        if v is None:
            continue
        kimp = f"  <i>(김프 {(v - g) / g * 100:+.1f}%)</i>" if (name != "코인게코" and g and g > 0) else ""
        lines.append(f"{label}  <b>{_won(v)}원</b>{kimp}")
    lines.append("<i>· 참고용</i>")
    return "\n".join(lines)


async def coin_convert(amount: float, direction: str, coin: str, note: bool = True) -> str | None:
    cfg = COIN_CFG[coin]
    rows = await _coin_rates(coin)
    dom = "빗썸" if rows.get("빗썸") is not None else ("업비트" if rows.get("업비트") is not None else None)
    bases: list[tuple[str, float]] = []
    if dom:
        bases.append((f"🟢 {dom}가 기준", rows[dom]))
    if rows.get("코인게코") is not None:
        bases.append(("🌐 구글가 기준", rows["코인게코"]))
    if not bases:
        return None
    head = f"👉 {_fmt_usdt(amount)} {cfg['name']}" if direction == "u2k" else f"👉 {_won(amount)}원"
    lines = [head]
    for label, rate in bases:
        val = f"{_won(amount * rate)}원" if direction == "u2k" else f"{_fmt_usdt(amount / rate)} {cfg['name']}"
        lines.append(f"{label}  <b>{val}</b>")
    if note:
        lines.append("<i>· 참고용</i>")
    return "\n".join(lines)


async def coin_lookup(coin: str, text: str) -> str:
    """현재가(금액 없음) 또는 현재가 헤더 + 두 기준 변환(금액 있음)."""
    q = _coin_parse(text, coin)
    if q is None:
        return await coin_line(coin)
    head = await coin_line(coin)
    block = await coin_convert(*q, coin, note=(head == FAIL))
    if block is None:
        return FAIL
    return block if head == FAIL else f"{head}\n\n{block}"


# ── .트론 명령 (TRX, 설정 무관·1:1 도) ────────────────────
async def c_tron(ctx) -> None:
    arg = (ctx.argstr or "").strip()
    # 맨 숫자(.트론 100)는 '트론 100개'로 봄 (단위 없으면 변환 안 되니)
    if arg and _coin_parse(arg, "trx") is None and _parse_amount(arg.replace(",", "")) is not None:
        arg += "트론"
    now = time.time()
    key = (ctx.chat_id, ctx.user.id)
    if now - _last.get(key, 0.0) < USER_GAP:
        return
    _last[key] = now
    await ctx.reply(await coin_lookup("trx", arg))


# ── .시세 명령 (설정 무관·1:1 도) ─────────────────────────
async def c_rate(ctx) -> None:
    argstr = (ctx.argstr or "").strip()
    if not argstr:
        await ctx.reply(await current_line())
        return
    q = parse_query(argstr, strict=False)
    if q is None:
        await ctx.reply("예: <code>.시세 50테더</code> · <code>.시세 100만원</code> · <code>.시세</code>(현재가)")
        return
    head = await current_line()                      # 변환할 때도 3개(빗썸·업비트·구글)+김프 헤더 같이
    block = await convert_block(*q, note=(head == FAIL))
    if block is None:
        await ctx.reply(FAIL)
        return
    await ctx.reply(block if head == FAIL else f"{head}\n\n{block}")


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu→panels 순환 피함)."""
    from . import commands
    if any(c.fn is c_rate for c in commands.COMMANDS):
        return
    cmd = commands.Cmd(("시세", "환율", "rate"), c_rate, Role.MEMBER,
                       usage="50테더 | 100만원 | (없으면 현재가)", help="USDT↔원 실시간 시세", group="일반", dm_ok=True)
    tron = commands.Cmd(("트론", "trx", "트론시세"), c_tron, Role.MEMBER,
                        usage="100트론 | 10만원 | (없으면 현재가)", help="TRX(트론)↔원 실시간 시세", group="일반", dm_ok=True)
    commands.COMMANDS += [cmd, tron]
    for c in (cmd, tron):
        for name in c.names:
            commands._INDEX.setdefault(name.lower(), c)
