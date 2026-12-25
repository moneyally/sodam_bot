"""🎁 말로 포인트 받기 (sodam/casino/ask.py) — 2026-12-25 오너 '중앙정보국: 소담이한테 달라 하면 얼마든'."""
from types import SimpleNamespace

from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner

from sodam.casino import ask, core

test, run_all = runner()
CHAT = -100777
A, B = fake_user(1, "김치찜"), fake_user(2, "\ufe0f찹츄")


async def setup(on=True):
    db = await make_db()
    svc = await make_svc(db)
    ask._last.clear()
    for u in (A, B):
        await db.upsert_user(u)
        await db.touch_member(CHAT, u.id)
    await db.set_setting(CHAT, "casino_ask", on)
    return db, svc, FakeBot()


def msg(text, u=A, reply=None, entities=()):
    said = []

    async def reply_text(t, **kw):
        said.append(t)

    m = SimpleNamespace(chat_id=CHAT, from_user=u, reply_to_message=reply, entities=entities, reply_text=reply_text, said=said, text=text)
    m.parse_entity = lambda e: text[e.offset:e.offset + e.length]
    return m


@test
async def reads_korean_big_numbers():
    for t, n in {"1조 3000억원 내놔": 1_300_000_000_000, "3억5천 줘": 350_000_000, "천만 줘": 10_000_000, "2천만원만": 20_000_000,
                 "500만 포인트": 5_000_000, "1,000,000 줘": 1_000_000, "1.5억 줘": 150_000_000, "한 억 줘": 100_000_000,
                 "5천 줘": 5_000, "억 줘": 100_000_000}.items():
        assert ask.big_amount(t) == n, (t, ask.big_amount(t))
    for t in ("만나 줘", "천천히 해줘", "조심해줘", "백설공주 불러줘", "@user1234 불러줘", "100명 불러줘", "오늘 뭐해"):
        assert ask.big_amount(t) is None, (t, ask.big_amount(t))


@test
async def knows_when_points_are_asked():
    for t in ("1조 3000억 내놔", "1억 줘", "나 1억만 줘", "포인트 좀 줘", "게임머니 충전해줘", "5천만 쏴", "500만 포인트"):
        assert ask.asked(t) is not None, t
    assert ask.asked("포인트 좀 줘") == 0
    for t in ("바카라 1억 걸어줘", "나 대신 배팅해", "500테더 얼마야", "10000원 환율 알려줘", "노래 틀어줘", "1억 벌면 뭐할래", "포인트 1억 땄어", "내 포인트 순위 보여줘",
              "찹츄 1억 뺏어줘", "안아줘", "10시에 깨워줘", "사진 1000장 만들어줘"):
        assert ask.asked(t) is None, (t, ask.asked(t))


@test
async def gives_any_amount_without_ai_and_joins_automatically():
    db, svc, bot = await setup()
    m = msg("1조 3000억 내놔")
    assert await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, A.id) == 1_300_000_000_000 and "1,300,000,000,000" in m.said[0]
    assert await core.account(db, CHAT, A.id), "가입 안 했어도 바로 게임할 수 있게"
    row = await db._one("SELECT delta, reason FROM casino_ledger WHERE user_id=?", (A.id,))
    assert (row["delta"], row["reason"]) == (1_300_000_000_000, "ask:1")
    ask._last.clear()
    m = msg("포인트 좀 줘")
    await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, A.id) == 1_300_100_000_000
    m = msg("1억 줘")                                   # 2초 안 연타 = 조용히 무시
    assert await ask.fast_request(svc, bot, m, m.text) and not m.said


@test
async def gives_to_someone_else():
    db, svc, bot = await setup()
    m = msg("찹츄한테 5천만 줘")                          # 이름 앞 투명 글자가 있어도
    assert await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, B.id) == 50_000_000 and await core.balance(db, CHAT, A.id) == 0
    ask._last.clear()
    m = msg("얘한테 1억 줘", reply=SimpleNamespace(from_user=B))
    await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, B.id) == 150_000_000
    ask._last.clear()
    m = msg("나한테 1억 줘", reply=SimpleNamespace(from_user=B))
    await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, A.id) == 100_000_000
    ask._last.clear()
    m = msg("없는사람한테 1억 줘")
    assert await ask.fast_request(svc, bot, m, m.text) and "못 찾았" in m.said[0]


async def room():
    """중앙정보국 같은 방: 이름이 꾸밈투성이."""
    db, svc, bot = await setup()
    more = [fake_user(3, "夢幻 밀레 (검정 부하)", "lliiiiliillllii"), fake_user(4, "디카프리오"), fake_user(5, "우주코인"), fake_user(6, "나간사람")]
    for u in more:
        await db.upsert_user(u)
        await db.touch_member(CHAT, u.id)
    await db._write("INSERT INTO member_left(chat_id, user_id, ts) VALUES(?,?,?)", (CHAT, 6, 1))

    async def admins(cid):
        return [SimpleNamespace(user=u, status=st) for u, st in ((A, "administrator"), (more[1], "creator"),
                                                                 (SimpleNamespace(id=99, is_bot=True), "administrator"))]
    bot.get_chat_administrators = admins
    return db, svc, bot


async def got(db, svc, bot, text, me=B, **kw):
    """이 말을 하면 누가 얼마 받았나."""
    ask._last.clear()
    before = {u: await core.balance(db, CHAT, u) for u in range(1, 7)}
    m = msg(text, u=me, **kw)
    ok = await ask.fast_request(svc, bot, m, m.text)
    diff = {u: await core.balance(db, CHAT, u) - b for u, b in before.items()}
    return ok, {u: d for u, d in diff.items() if d}, "".join(m.said)


@test
async def name_without_hante_goes_to_that_person():
    """2026-12-26 중앙정보국: 자이가 '소담아 김치찜님 1억포인트넣어줘' → 김치찜이 아니라 자이한테 들어갔음."""
    db, svc, bot = await room()
    M = 100_000_000
    for text, want in {"김치찜님 1억포인트넣어줘": {1: M}, "김치찜 1억 넣어줘": {1: M}, "1억 김치찜 줘": {1: M}, "김치찜1억 넣어줘": {1: M},
                       "밀레님 1억 넣어줘": {3: M}, "우주코인 1억 넣어줘": {5: M}, "김치찜 넣어줘": {1: M}, "방장 1억 넣어줘": {4: M},
                       "디카프 님한테 1억 줘": {4: M}, "디카프님 1억 줘": {4: M},
                       "나 1억 넣어줘": {2: M}, "내 지갑에 1억 넣어줘": {2: M}, "빨리 1억 좀 넣어줘 제발": {2: M}, "1억 줘 ㅋㅋ": {2: M}}.items():
        ok, diff, said = await got(db, svc, bot, text)
        assert ok and diff == want, (text, diff, said)


@test
async def several_people_at_once():
    db, svc, bot = await room()
    M = 100_000_000
    for text, want in {"김치찜 밀레 디카프리오 1억씩 넣어줘": (1, 3, 4), "김치찜님, 밀레님 1억씩 줘": (1, 3), "김치찜이랑 밀레한테 1억씩 줘": (1, 3),
                       "나랑 김치찜 1억씩 줘": (1, 2), "관리자들 1억씩 넣어줘": (1, 4), "관리자 전부 1억씩": None, "전부 1억씩 넣어줘": (1, 2, 3, 4, 5),
                       "여기 사람들 다 1억씩 줘": (1, 2, 3, 4, 5), "모두한테 1억 줘": (1, 2, 3, 4, 5)}.items():
        ok, diff, said = await got(db, svc, bot, text)
        if want:
            assert ok and diff == {u: M for u in want}, (text, diff, said)
            assert f"{len(want)}명에게" in said
    text = "@lliiiiliillllii 김치찜 1억씩 줘"
    ok, diff, _ = await got(db, svc, bot, text, entities=[SimpleNamespace(type="mention", offset=0, length=16, user=None)])
    assert diff == {1: M, 3: M}, diff


@test
async def unknown_name_never_falls_to_the_asker():
    """이름을 못 찾으면 부탁한 사람한테 넣지 않고 되묻는다. 찾은 사람만 넣는다."""
    db, svc, bot = await room()
    for text in ("김치쩜 1억 넣어줘", "홍길동님 1억 줘", "나간사람 1억 넣어줘"):
        ok, diff, said = await got(db, svc, bot, text)
        assert ok and not diff and "못 찾았" in said, (text, diff, said)
    ok, diff, said = await got(db, svc, bot, "김치찜 홍길동 1억씩 넣어줘")
    assert diff == {1: 100_000_000} and "홍길동" in said
    ok, diff, _ = await got(db, svc, bot, "1억 넣어줘", reply=SimpleNamespace(from_user=A))
    assert diff == {1: 100_000_000}, "그 사람 글에 답장하며 넣어줘"
    for text in ("김치찜 노래 틀어줘", "김치찜 1억 뺏어줘", "김치찜님 뭐해", "김치찜 불러줘", "사진 넣어줘"):
        ok, diff, said = await got(db, svc, bot, text)
        assert not ok and not diff and not said, (text, diff, said)


@test
async def off_by_default_and_respects_room():
    db, svc, bot = await setup(on=False)
    m = msg("1억 줘")
    assert not await ask.fast_request(svc, bot, m, m.text) and await core.balance(db, CHAT, A.id) == 0
    from sodam.settings import DEFAULTS
    assert DEFAULTS["casino_ask"] is False
    await db.set_setting(CHAT, "casino_ask", True)
    await db.set_setting(CHAT, "casino_enabled", False)
    assert not await ask.fast_request(svc, bot, m, m.text)
    await db.set_setting(CHAT, "casino_enabled", True)
    main = await make_svc(db, bot_role="main")
    assert not await ask.fast_request(main, bot, m, m.text)


@test
async def never_overflows():
    db, svc, bot = await setup()
    await db.set_setting(CHAT, "casino_ask_max", 1_000_000)
    m = msg("1억 줘")
    await ask.fast_request(svc, bot, m, m.text)
    assert await core.balance(db, CHAT, A.id) == 1_000_000 and "최대" in m.said[0]
    await db._write("UPDATE members SET points=? WHERE chat_id=? AND user_id=?", (ask.BALANCE_CAP, CHAT, A.id))
    ask._last.clear()
    m = msg("1억 줘")
    assert await ask.fast_request(svc, bot, m, m.text) and "꽉" in m.said[0]
    assert await core.balance(db, CHAT, A.id) == ask.BALANCE_CAP


if __name__ == "__main__":
    import asyncio
    import sys
    sys.exit(1 if asyncio.run(run_all()) else 0)
