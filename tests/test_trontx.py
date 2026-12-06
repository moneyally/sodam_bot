"""🔎 트론 거래 추적 (sodam/trontx.py) — python tests/run_all.py trontx

base58·사기판정·표카드·해시추출·카드 직접올림(quiet)·DB 캐시/기록·명령/AI도구. 네트워크는 가짜(track 교체)."""
from types import SimpleNamespace

from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner
import sodam.handlers  # noqa: F401  (명령·AI도구 등록)
from sodam import commands, trontx
from sodam.permissions import Role

test, run_all = runner()
CHAT = -100800
TX = "6dfc7cd847f0d597ee590f621fa3df2afa6f10655828d4ebc282fc2d66422bd8"
USDT = trontx.USDT_CONTRACT


def _info(**kw):
    base = dict(txid=TX, ret="SUCCESS", ok=True, confirmed=True, ts=1796572809000,
                block=88632768, confirmations=4404, fee_trx=0.345, kind="trc20",
                symbol="USDT", name="Tether USD", contract=USDT, amount=215.0,
                frm="TNpoL1s6Uf7H89L67mUzysUcnWmCFDdzfY", to="TAPp56ZSmgeo63VmZLsMAga3rLgGWCxq8s")
    base.update(kw)
    return base


def _fake_track(info_fn, counter=None):
    async def fake(txid, cfg=None):
        if counter is not None:
            counter.append(txid)
        return info_fn(txid)
    return fake


# ── base58 / 포맷 / 판정 / 카드 ───────────────────────────────
@test
async def hex_to_addr_decodes_usdt_contract():
    assert trontx.hex_to_addr("41a614f803b6fd780986a42c78ec9c7f77e6ded13c") == USDT
    assert trontx.hex_to_addr("000000000000000000000000a614f803b6fd780986a42c78ec9c7f77e6ded13c") == USDT
    assert trontx.hex_to_addr("") == "" and trontx.hex_to_addr("zz") == ""


@test
async def num_strips_trailing_zeros():
    assert trontx._num(215.0) == "215" and trontx._num(0.345) == "0.345" and trontx._num(1.5) == "1.5"


@test
async def verdict_real_vs_fake_vs_failed():
    assert trontx.verdict(_info())[0] == "✅" and "진짜 테더" in trontx.verdict(_info())[1]
    icon, v = trontx.verdict(_info(contract="TXYZfake0000000000000000000000000000"))
    assert icon == "🚨" and "가짜" in v, v
    assert trontx.verdict(_info(ok=False, ret="REVERT"))[0] == "🚨"
    assert trontx.verdict(_info(symbol="TRX", kind="trx", contract=""))[0] == "✅"


@test
async def card_shows_all_fields_and_seconds():
    c = trontx.card(_info())
    assert "215 USDT" in c and "진짜 테더" in c and USDT in c, c
    assert "TNpoL1s6Uf7H89L67mUzysUcnWmCFDdzfY" in c and "TAPp56ZSmgeo63VmZLsMAga3rLgGWCxq8s" in c
    assert "2026-12-07 01:00:09" in c and "0.345 TRX" in c and "88,632,768" in c, c   # 초까지
    assert "tronscan.org/#/transaction/" + TX in c


# ── DB: 저장·캐시·기록 ───────────────────────────────────────
async def _svc():
    db = await make_db()
    svc = await make_svc(db, admins=())
    await db.ensure_chat(CHAT, "방")
    return db, svc


@test
async def resolve_saves_and_caches_confirmed():
    db, svc = await _svc()
    calls = []
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t), calls)
    try:
        r1 = await trontx.resolve(svc, CHAT, 7, TX)
        assert isinstance(r1, dict) and r1["amount"] == 215.0
        assert len(calls) == 1                              # 한 번 조회
        # 확정 거래는 DB 캐시 → 두 번째는 재조회 안 함
        r2 = await trontx.resolve(svc, CHAT, 7, f"입금 {TX} 확인")
        assert isinstance(r2, dict) and len(calls) == 1, calls
        row = await db._one("SELECT hits, is_scam, to_addr, confirmed FROM tron_tx WHERE txid=?", (TX,))
        assert row["hits"] == 2 and row["is_scam"] == 0 and row["confirmed"] == 1
        assert row["to_addr"] == "TAPp56ZSmgeo63VmZLsMAga3rLgGWCxq8s"
    finally:
        trontx.track = orig


@test
async def unconfirmed_not_cached():
    db, svc = await _svc()
    calls = []
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t, confirmed=False), calls)
    try:
        await trontx.resolve(svc, CHAT, 7, TX)
        await trontx.resolve(svc, CHAT, 7, TX)
        assert len(calls) == 2, "미확정은 캐시 안 하고 매번 재조회"
    finally:
        trontx.track = orig


@test
async def history_recent_and_by_address():
    db, svc = await _svc()
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t))
    try:
        await trontx.resolve(svc, CHAT, 7, TX)
        rec = await trontx.recent(db, CHAT)
        assert len(rec) == 1
        hit = await trontx.by_address(db, "TAPp56ZSmgeo63VmZLsMAga3rLgGWCxq8s")
        assert len(hit) == 1
        assert await trontx.by_address(db, "TXnobody") == []
        txt = trontx._history_text(rec, "최근")
        assert "215 USDT" in txt and TX[:12] in txt, txt
        assert "기록이 없어" in trontx._history_text([], "x")
    finally:
        trontx.track = orig


# ── AI 도구: 카드 직접 올림 + quiet ──────────────────────────
@test
async def ai_tool_posts_card_and_goes_quiet():
    db, svc = await _svc()
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t))
    try:
        bot = FakeBot()
        # 해시는 사진(캡션 없음)이라 AI 가 txid 로 넘겨줬다고 가정
        rm = SimpleNamespace(message_id=5, text="소담아 트젝추적해줘", caption="", reply_to_message=None)
        ctx = SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(7, "자이"),
                              request_msg=rm, quiet=False)
        out = await trontx.t_track(ctx, {"txid": TX})
        assert ctx.quiet is True, "카드 올렸으면 AI 입 다물어야"
        sent = [c for c in bot.calls if c[0] == "send_message"]
        assert sent and "215 USDT" in sent[-1][2] and "진짜 테더" in sent[-1][2], sent
        assert "방에 그대로 올렸음" in out                    # AI 에겐 짧은 안내만
    finally:
        trontx.track = orig


@test
async def ai_tool_relays_when_not_found():
    db, svc = await _svc()
    orig = trontx.track

    async def none(txid, cfg=None):
        return None
    trontx.track = none
    try:
        ctx = SimpleNamespace(svc=svc, bot=FakeBot(), chat_id=CHAT, caller=fake_user(7, "자이"),
                              request_msg=SimpleNamespace(message_id=1, text="", caption="", reply_to_message=None),
                              quiet=False)
        out = await trontx.t_track(ctx, {"txid": TX})
        assert "못 찾았어" in out and ctx.quiet is False       # 못 찾으면 AI 가 전함
        out2 = await trontx.t_track(ctx, {})
        assert "64자리" in out2                                # 해시 없음 안내
    finally:
        trontx.track = orig


@test
async def ai_tool_finds_hash_in_reply():
    db, svc = await _svc()
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t))
    try:
        bot = FakeBot()
        reply = SimpleNamespace(text=f"입금 {TX}", caption="")
        rm = SimpleNamespace(message_id=9, text="소담아 이거 추적해줘", caption="", reply_to_message=reply)
        ctx = SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(7, "자이"), request_msg=rm, quiet=False)
        await trontx.t_track(ctx, {})
        assert ctx.quiet and any(c[0] == "send_message" and "215 USDT" in c[2] for c in bot.calls)
    finally:
        trontx.track = orig


@test
async def track_tx_is_terminal():
    from sodam import agent
    assert "track_tx" in agent.TERMINAL


# ── 명령 ─────────────────────────────────────────────────────
@test
async def command_posts_card():
    db, svc = await _svc()
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t))
    try:
        msg = FakeMsg(CHAT, fake_user(1, "손님"), f".트젝 {TX}", message_id=1)
        ctx = commands.CmdCtx(svc=svc, bot=FakeBot(), msg=msg, chat_id=CHAT,
                              user=fake_user(1, "손님"), role=Role.MEMBER, args=[TX], argstr=TX)
        await trontx.c_track(ctx)
        assert msg.replies and "트론 거래 추적" in msg.replies[-1] and "215 USDT" in msg.replies[-1], msg.replies
    finally:
        trontx.track = orig


@test
async def command_history_lists():
    db, svc = await _svc()
    orig = trontx.track
    trontx.track = _fake_track(lambda t: _info(txid=t))
    try:
        await trontx.resolve(svc, CHAT, 1, TX)
        msg = FakeMsg(CHAT, fake_user(1, "손님"), ".트젝기록", message_id=2)
        ctx = commands.CmdCtx(svc=svc, bot=FakeBot(), msg=msg, chat_id=CHAT,
                              user=fake_user(1, "손님"), role=Role.MEMBER, args=[], argstr="")
        await trontx.c_history(ctx)
        assert msg.replies and "215 USDT" in msg.replies[-1], msg.replies
    finally:
        trontx.track = orig


@test
async def command_and_tools_registered():
    for name in ("트젝", "추적", "tx", "트젝기록"):
        assert name in commands._INDEX, name
    from sodam import tools
    assert any(t.name == "track_tx" for t in tools.TOOLS) and "track_tx" in tools.READ_ONLY
    assert any(t.name == "tron_history" for t in tools.TOOLS)


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_all())
