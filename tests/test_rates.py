"""💱 실시간 USDT↔원 시세 (rates.py): python tests/run_all.py rates

파싱(양방향·만/억·오탐)·포맷·sanity·캐시·폴백·rate_enabled 게이트·AI 도구. 외부 API 는 가짜(오프라인).
"""
import asyncio

from fakes import runner

import sodam.__main__  # noqa: F401  (전체 등록)
from sodam import rates
from sodam.panels import rates as rpanel

test, run_all = runner()


class FakeResp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


class FakeClient:
    """url 로 거래소 구분. fail 에 든 거래소는 예외."""
    def __init__(self, upbit=None, bithumb=None, coingecko=None, fail=()):
        self.upbit, self.bithumb, self.coingecko = upbit, bithumb, coingecko
        self.fail = set(fail)
        self.calls = []

    async def get(self, url):
        self.calls.append(url)
        if "upbit" in url:
            if "upbit" in self.fail:
                raise RuntimeError("upbit down")
            return FakeResp([{"trade_price": self.upbit}])
        if "bithumb" in url:
            if "bithumb" in self.fail:
                raise RuntimeError("bithumb down")
            return FakeResp({"data": {"closing_price": self.bithumb}})
        if "coingecko" in self.fail:
            raise RuntimeError("cg down")
        return FakeResp({"tether": {"krw": self.coingecko}})


def _reset(client):
    rates._client = client
    rates._cache.update(rate=None, ts=0.0)
    rates._all_cache.update(rows=None, ts=0.0)
    rates._last.clear()


# ── 파싱 ──────────────────────────────────────────────────
@test
async def parse_both_directions_and_scale():
    assert rates.parse_query("50테더", strict=True) == (50.0, "u2k")
    assert rates.parse_query("249 usdt", strict=True) == (249.0, "u2k")
    assert rates.parse_query("150000원", strict=True) == (150000.0, "k2u")
    assert rates.parse_query("100만원", strict=True) == (1_000_000.0, "k2u")
    assert rates.parse_query("5만테더", strict=True) == (50_000.0, "u2k")
    assert rates.parse_query("1억원", strict=True) == (100_000_000.0, "k2u")
    assert rates.parse_query("0.4테더", strict=True) == (0.4, "u2k")


@test
async def parse_korean_scale_units():
    """'천·백·십' 자릿수 조합 (2026-12 오너: 천원단위 안 먹힘)."""
    P = lambda t: rates.parse_query(t, strict=True)   # noqa: E731
    assert P("3천원") == (3000.0, "k2u"), P("3천원")
    assert P("천원") == (1000.0, "k2u")
    assert P("1만3천원") == (13000.0, "k2u")
    assert P("3만5천원") == (35000.0, "k2u")
    assert P("5백테더") == (500.0, "u2k")
    assert P("십원") == (10.0, "k2u")
    assert P("만원") == (10000.0, "k2u")
    assert P("1.5만원") == (15000.0, "k2u")
    assert P("1만3천5백원") == (13500.0, "k2u")
    assert rates._parse_amount("1억2천만") == 120000000.0
    # 숫자 없는 엉뚱한 한글은 안 걸림 (오탐 방지)
    assert P("삼천포 갈래") is None and P("천천히 해") is None


@test
async def parse_ignores_plain_chat():
    for t in ("안녕하세요", "50명", "밥 50000원 먹었어", "테더 언제 사", "ㅋㅋ 50"):
        assert rates.parse_query(t, strict=True) is None, t
    # 느슨(명령 인자)은 문장 속에서도 뽑음
    assert rates.parse_query("2만달러", strict=False) == (20_000.0, "u2k")


@test
async def format_matches_real_bot():
    # @ggigq_bot 실측값과 동일
    assert rates.answer(50, "u2k", 1346.0).startswith("50 USDT는 약 67,300원 입니다.")
    assert rates.answer(50_000, "u2k", 1353.0).startswith("50,000 USDT는 약 67,650,000원 입니다.")
    assert rates.answer(0.4, "u2k", 1347.5).startswith("0.4 USDT는 약 539원")
    assert rates.answer(150000, "k2u", 1346.0).startswith("150,000원은 약 111.4413 USDT 입니다.")
    assert "참고용" in rates.answer(1, "u2k", 1346.0)
    assert "직전 값" in rates.answer(1, "u2k", 1346.0, stale=True)


@test
async def sane_rejects_out_of_range():
    assert rates._sane(1346) == 1346.0
    assert rates._sane(50) is None          # 금액은 환율이 아님
    assert rates._sane(99999) is None       # 말도 안 되는 값
    assert rates._sane("x") is None


# ── 캐시·폴백·sanity ──────────────────────────────────────
@test
async def cache_avoids_second_external_call():
    c = FakeClient(bithumb=1346)
    _reset(c)
    r1, s1 = await rates.get_rate()
    r2, s2 = await rates.get_rate()
    assert r1 == 1346.0 and r2 == 1346.0 and not s1 and not s2
    assert c.calls.count(rates.BITHUMB) == 1, "60초 캐시 → 두 번째는 외부 호출 안 함"


@test
async def falls_back_to_upbit_when_bithumb_down():
    c = FakeClient(upbit=1346, bithumb=1345, fail=("bithumb",))
    _reset(c)
    r, _ = await rates.get_rate()
    assert r == 1346.0, "빗썸 실패 → 업비트"
    assert any("bithumb" in u for u in c.calls) and any("upbit" in u for u in c.calls)


@test
async def all_sources_insane_or_down_returns_none():
    c = FakeClient(upbit=99999, bithumb=1345, fail=("bithumb", "coingecko"))  # 업비트 범위 밖 + 나머지 다운
    _reset(c)
    r, s = await rates.get_rate()
    assert r is None and not s, "범위 밖·전부 실패면 지어내지 않고 None"


@test
async def serves_stale_within_5min_on_failure():
    import time
    c = FakeClient(fail=("upbit", "bithumb", "coingecko"))
    _reset(c)
    rates._cache.update(rate=1300.0, ts=time.time() - 100)   # 100초 전 값 (TTL 지났지만 5분 안)
    r, s = await rates.get_rate()
    assert r == 1300.0 and s is True, "갱신 실패해도 5분 안 직전 값 (stale)"


# ── 현재가 3개(빗썸·업비트·구글) ──────────────────────────
@test
async def all_rates_fetches_three_sources():
    c = FakeClient(bithumb=1378, upbit=1377, coingecko=1316)
    _reset(c)
    d = await rates.all_rates()
    assert d["빗썸"] == 1378.0 and d["업비트"] == 1377.0 and d["코인게코"] == 1316.0, d


@test
async def current_line_lists_three_as_google_label():
    c = FakeClient(bithumb=1378, upbit=1377, coingecko=1316)
    _reset(c)
    line = await rates.current_line()
    assert "빗썸가" in line and "1,378" in line, line
    assert "업비트가" in line and "1,377" in line, line
    assert "구글가" in line and "1,316" in line, line   # 코인게코가 아니라 '구글가'로
    assert "코인게코" not in line, "화면엔 코인게코 글자 안 보임"
    assert "참고용" in line


@test
async def won_format_keeps_decimals_no_rounding():
    assert rates._won(1316.73) == "1,316.73", rates._won(1316.73)   # 반올림 X
    assert rates._won(1378.0) == "1,378"                             # 정수는 소수점 생략
    assert rates._won(1316.5) == "1,316.5"
    assert rates._won(9646000.0) == "9,646,000"


@test
async def current_line_shows_decimals_for_google():
    c = FakeClient(bithumb=1378, upbit=1377, coingecko=1316.73)
    _reset(c)
    line = await rates.current_line()
    assert "1,316.73" in line and "1,317" not in line, line   # 구글가 소수점 그대로 (반올림 X)


@test
async def current_line_shows_kimchi_premium():
    c = FakeClient(bithumb=1378, upbit=1377, coingecko=1316)
    _reset(c)
    line = await rates.current_line()
    assert "김프" in line, line
    assert "+4.7%" in line, line            # (1378-1316)/1316 = +4.71%
    # 구글가(국제) 줄엔 김프 안 붙음
    g = [ln for ln in line.split("\n") if "구글가" in ln][0]
    assert "김프" not in g, g


@test
async def current_line_no_premium_when_global_dead():
    c = FakeClient(bithumb=1378, upbit=1377, fail=("coingecko",))
    _reset(c)
    line = await rates.current_line()
    assert "빗썸가" in line and "업비트가" in line, line
    assert "구글가" not in line and "김프" not in line, line   # 국제가 없으면 김프 계산 안 함


@test
async def current_line_skips_dead_source():
    c = FakeClient(bithumb=1378, coingecko=1316, fail=("upbit",))
    _reset(c)
    line = await rates.current_line()
    assert "빗썸가" in line and "구글가" in line and "업비트" not in line, line


@test
async def current_line_all_dead_is_fail():
    c = FakeClient(fail=("upbit", "bithumb", "coingecko"))
    _reset(c)
    assert await rates.current_line() == rates.FAIL


# ── 그룹 훅 (rate_enabled 게이트) ─────────────────────────
class _User:
    id = 7
    is_bot = False
    first_name = "손님"


class _Msg:
    def __init__(self, text, chat_id=-100):
        self.text, self.chat_id = text, chat_id
        self.from_user = _User()
        self.replies = []

    async def reply_text(self, t, **kw):
        self.replies.append(t)


class _DB:
    def __init__(self, enabled):
        self._e = enabled

    async def get_settings(self, cid):
        return {"rate_enabled": self._e}


class _Svc:
    def __init__(self, enabled):
        self.db = _DB(enabled)


@test
async def group_hook_respects_rate_enabled():
    _reset(FakeClient(upbit=1346))
    off = _Msg("50테더")
    await rates.on_message(_Svc(False), None, off, 0)
    assert off.replies == [], "꺼진 방은 무응답"

    on = _Msg("50테더")
    await rates.on_message(_Svc(True), None, on, 0)
    assert on.replies and "67,300원" in on.replies[0], on.replies

    # 일반 대화는 켜져 있어도 무응답
    chat = _Msg("오늘 50명 왔어")
    await rates.on_message(_Svc(True), None, chat, 0)
    assert chat.replies == []


@test
async def group_hook_user_cooldown():
    _reset(FakeClient(upbit=1346))
    svc = _Svc(True)
    m1 = _Msg("50테더")
    await rates.on_message(svc, None, m1, 0)
    assert m1.replies, "첫 번째는 답"
    m2 = _Msg("100테더")
    await rates.on_message(svc, None, m2, 0)
    assert m2.replies == [], "같은 사람 2초 안엔 또 안 답 (도배 방지)"


# ── 즉답 (호칭·'얼마'가 붙어도 코드로) ────────────────────
@test
async def fast_body_strips_call_and_question():
    # 호칭·물음말 떼면 순수 금액+단위 → 그 조각
    assert rates.fast_body("소담아 500테더 얼마야") == "500테더"
    assert rates.fast_body("소담아 500테더 얼마야").replace(" ", "") == "500테더"
    assert rates.fast_body("500테더 얼마") == "500테더"
    assert rates.fast_body("100만원 얼마야") == "100만원"
    assert rates.fast_body("소담아 0.4테더 시세") == "0.4테더"   # 소수점 안 깨짐
    assert rates.fast_body("2만달러 환율 알려줘") == "2만달러"


@test
async def fast_body_ignores_mixed_and_plain():
    for t in ("소담아 뭐해", "오늘 50명 왔어", "테더 어때 요즘", "소담아 500테더 사고싶어", "안녕"):
        assert rates.fast_body(t) is None, t


@test
async def fast_reply_answers_addressed_query():
    _reset(FakeClient(upbit=1346))
    m = _Msg("소담아 500테더 얼마야")
    done = await rates.fast_reply(_Svc(True), None, m, m.text)
    assert done is True and m.replies and "673,000원" in m.replies[0], m.replies

    # 꺼진 방은 즉답 안 함 → AI 로 넘어가게 False
    off = _Msg("소담아 500테더 얼마야")
    assert await rates.fast_reply(_Svc(False), None, off, off.text) is False
    assert off.replies == []

    # 섞인 말은 즉답 아님 → False (AI 가 판단)
    mixed = _Msg("소담아 500테더 사면 얼마 벌어?")
    assert await rates.fast_reply(_Svc(True), None, mixed, mixed.text) is False


@test
async def plain_number_only_hook_not_both_paths():
    # 2026-11-01 테더정산방: handlers 가 on_message(그룹훅)와 fast_reply(메인)를 asyncio.create_task 로 동시 실행 →
    # '맨 숫자'가 양쪽에 다 걸려 두 번 떴다. 역할 분리: 맨 숫자=훅 전담, 호칭/물음=fast_reply 전담.
    _reset(FakeClient(upbit=1346)); rates._last.clear()
    svc = _Svc(True)
    m = _Msg("50테더")
    assert await rates.fast_reply(svc, None, m, m.text) is False, "맨 숫자는 fast_reply 가 손 떼야(훅 전담 → 중복 방지)"
    assert m.replies == []
    rates._last.clear()
    await rates.on_message(svc, None, m, 0)
    assert m.replies and "67,300원" in m.replies[0], ("맨 숫자는 훅이 답", m.replies)
    # 호칭 질문은 fast_reply 전담
    _reset(FakeClient(upbit=1346)); rates._last.clear()
    svc2 = _Svc(True)
    a = _Msg("소담아 50테더 얼마야")
    assert await rates.fast_reply(svc2, None, a, a.text) is True and a.replies
    # 끝에 물음표 붙은 맨 숫자도 훅이 처리해야 (fast_reply 가 더는 안 잡으니)
    _reset(FakeClient(upbit=1346)); rates._last.clear()
    svc3 = _Svc(True)
    q = _Msg("50테더?")
    assert await rates.fast_reply(svc3, None, q, q.text) is False
    await rates.on_message(svc3, None, q, 0)
    assert q.replies and "67,300원" in q.replies[0], ("물음표 맨 숫자도 훅이 처리", q.replies)


@test
async def fast_reply_user_cooldown():
    _reset(FakeClient(upbit=1346))
    svc = _Svc(True)
    m1 = _Msg("소담아 500테더 얼마야")
    assert await rates.fast_reply(svc, None, m1, m1.text) is True and m1.replies
    m2 = _Msg("소담아 100테더 얼마야")
    done = await rates.fast_reply(svc, None, m2, m2.text)
    assert done is True and m2.replies == [], "2초 안엔 조용히 삼킴(AI 로도 안 넘김)"


# ── AI 도구 ───────────────────────────────────────────────
@test
async def convert_block_shows_both_bases():
    c = FakeClient(bithumb=1378, upbit=1377, coingecko=1317)
    _reset(c)
    b = await rates.convert_block(300, "u2k")
    assert "빗썸가 기준" in b and "413,400원" in b, b   # 300×1378
    assert "구글가 기준" in b and "395,100원" in b, b   # 300×1317
    b2 = await rates.convert_block(30000, "k2u")        # 원→테더도 두 기준
    assert b2.count("USDT") == 2, b2


@test
async def convert_block_google_only_when_domestic_down():
    c = FakeClient(coingecko=1317, fail=("bithumb", "upbit"))
    _reset(c)
    b = await rates.convert_block(300, "u2k")
    assert "구글가 기준" in b and "빗썸" not in b and "업비트" not in b, b


@test
async def ai_tool_rate_convert():
    _reset(FakeClient(bithumb=1378, upbit=1377, coingecko=1317))
    out = await rpanel.t_rate(None, {"amount": 300, "unit": "usdt"})
    assert "빗썸가 기준" in out and "413,400원" in out, out     # 두 기준 변환
    assert "구글가 기준" in out and "395,100원" in out, out
    assert "현재가" in out and "김프" in out, out               # 현재가+김프도
    out2 = await rpanel.t_rate(None, {"amount": 1_000_000, "unit": "krw"})
    assert "USDT" in out2, out2
    bad = await rpanel.t_rate(None, {"amount": "abc"})
    assert "필요" in bad


class _Ctx:
    def __init__(self, argstr):
        self.argstr = argstr
        self.replies = []

    async def reply(self, t, **kw):
        self.replies.append(t)


@test
async def command_conversion_includes_three_source_header():
    _reset(FakeClient(bithumb=1378, upbit=1377, coingecko=1316))
    ctx = _Ctx("7000테더")
    await rates.c_rate(ctx)
    r = ctx.replies[-1]
    assert "빗썸가" in r and "업비트가" in r and "구글가" in r, r   # 3개 헤더
    assert "김프" in r, r
    assert "9,646,000원" in r and "👉" in r, r                      # 변환 결과도 (7000×1378)


@test
async def command_bare_shows_current_without_arrow():
    _reset(FakeClient(bithumb=1378, upbit=1377, coingecko=1316))
    ctx = _Ctx("")
    await rates.c_rate(ctx)
    r = ctx.replies[-1]
    assert "빗썸가" in r and "👉" not in r, r


# ── 트론(TRX) — .트론 ────────────────────────────────────
class CoinFake:
    """코인별 fake — 코인게코 응답 키가 코인마다 다름(tron)."""
    def __init__(self, bithumb=None, upbit=None, cg=None, cg_id="tron", fail=()):
        self.bithumb, self.upbit, self.cg, self.cg_id, self.fail = bithumb, upbit, cg, cg_id, set(fail)
        self.calls = []

    async def get(self, url):
        self.calls.append(url)
        if "bithumb" in url:
            if "bithumb" in self.fail:
                raise RuntimeError("x")
            return FakeResp({"data": {"closing_price": self.bithumb}})
        if "upbit" in url:
            if "upbit" in self.fail:
                raise RuntimeError("x")
            return FakeResp([{"trade_price": self.upbit}])
        if "coingecko" in self.fail:
            raise RuntimeError("x")
        return FakeResp({self.cg_id: {"krw": self.cg}})


def _reset_coin(client):
    rates._client = client
    rates._coin_cache.clear()
    rates._last.clear()


@test
async def tron_parse_units_and_bare_number():
    assert rates._coin_parse("100트론", "trx") == (100.0, "u2k")
    assert rates._coin_parse("5천트론", "trx") == (5000.0, "u2k")
    assert rates._coin_parse("10만원", "trx") == (100_000.0, "k2u")
    assert rates._coin_parse("trx 50", "trx") is None          # 단위 뒤 숫자 아님
    assert rates._coin_parse("안녕", "trx") is None


@test
async def tron_current_line_three_sources():
    _reset_coin(CoinFake(bithumb=405, upbit=404, cg=388))
    line = await rates.coin_line("trx")
    assert "TRX" in line and "405원" in line and "404원" in line, line
    assert "388원" in line and "구글가" in line and "김프" in line, line


@test
async def tron_convert_both_bases():
    _reset_coin(CoinFake(bithumb=400, upbit=401, cg=380))
    b = await rates.coin_convert(100, "u2k", "trx")
    assert "빗썸가 기준" in b and "40,000원" in b, b          # 100×400
    assert "구글가 기준" in b and "38,000원" in b, b          # 100×380
    b2 = await rates.coin_convert(40000, "k2u", "trx")
    assert b2.count("TRX") == 2, b2


@test
async def tron_lookup_current_vs_convert():
    _reset_coin(CoinFake(bithumb=400, upbit=401, cg=380))
    cur = await rates.coin_lookup("trx", "")
    assert "지금 1 TRX 시세" in cur and "👉" not in cur, cur
    _reset_coin(CoinFake(bithumb=400, upbit=401, cg=380))
    conv = await rates.coin_lookup("trx", "100트론")
    assert "지금 1 TRX 시세" in conv and "👉" in conv and "40,000원" in conv, conv


@test
async def command_registered():
    from sodam import commands
    assert any(c.fn is rates.c_rate for c in commands.COMMANDS), ".시세 명령 등록됨"
    assert "시세" in commands._INDEX and "환율" in commands._INDEX
    assert any(c.fn is rates.c_tron for c in commands.COMMANDS), ".트론 명령 등록됨"
    assert "트론" in commands._INDEX and "trx" in commands._INDEX


if __name__ == "__main__":
    import sys
    sys.exit(1 if asyncio.run(run_all()) else 0)
