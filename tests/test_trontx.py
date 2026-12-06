"""🔎 트론 거래 추적 (sodam/trontx.py) — python tests/run_all.py trontx

base58 주소 변환·사기테더 판정·표 카드·해시 추출·명령/AI도구. 네트워크는 가짜(track 교체)."""
from types import SimpleNamespace

from fakes import FakeMsg, fake_user, make_db, make_svc, runner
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


# ── base58 주소 변환 ─────────────────────────────────────────
@test
async def hex_to_addr_decodes_usdt_contract():
    # 공식 USDT 컨트랙트 hex (21바이트 41…)
    assert trontx.hex_to_addr("41a614f803b6fd780986a42c78ec9c7f77e6ded13c") == USDT
    # 32바이트 패딩(TRC20 data 워드)도 같은 주소
    assert trontx.hex_to_addr("000000000000000000000000a614f803b6fd780986a42c78ec9c7f77e6ded13c") == USDT
    assert trontx.hex_to_addr("") == "" and trontx.hex_to_addr("zz") == ""


@test
async def num_strips_trailing_zeros():
    assert trontx._num(215.0) == "215" and trontx._num(0.345) == "0.345"
    assert trontx._num(1.5) == "1.5"


# ── 사기 판정 ────────────────────────────────────────────────
@test
async def verdict_real_vs_fake_vs_failed():
    icon, v = trontx.verdict(_info())
    assert icon == "✅" and "진짜 테더" in v, v
    icon, v = trontx.verdict(_info(contract="TXYZfake0000000000000000000000000000"))   # USDT 심볼인데 딴 컨트랙트
    assert icon == "🚨" and "가짜" in v, v
    icon, v = trontx.verdict(_info(ok=False, ret="REVERT"))
    assert icon == "🚨" and "실패" in v, v
    icon, v = trontx.verdict(_info(symbol="TRX", kind="trx", contract=""))
    assert icon == "✅", v


# ── 표 카드 ──────────────────────────────────────────────────
@test
async def card_shows_all_fields_and_seconds():
    c = trontx.card(_info())
    assert "215 USDT" in c and "진짜 테더" in c, c
    assert "TNpoL1s6Uf7H89L67mUzysUcnWmCFDdzfY" in c and "TAPp56ZSmgeo63VmZLsMAga3rLgGWCxq8s" in c
    assert "2026-12-07 01:00:09" in c, c          # 초까지
    assert "0.345 TRX" in c and "88,632,768" in c and "4,404" in c, c
    assert "tronscan.org/#/transaction/" + TX in c
    assert USDT in c                               # 컨트랙트 표시


# ── 해시 추출 + lookup ───────────────────────────────────────
@test
async def lookup_needs_hash_and_handles_missing(monkeypatch=None):
    out = await trontx.lookup(None, "안녕 트젝 추적")
    assert "64자리" in out, out                     # 해시 없으면 안내
    orig = trontx.track

    async def none(txid, cfg=None):
        return None
    trontx.track = none
    try:
        miss = await trontx.lookup(None, TX)
        assert "못 찾았어" in miss and TX in miss, miss
    finally:
        trontx.track = orig


@test
async def ai_tool_finds_hash_in_reply():
    orig = trontx.track

    async def fake(txid, cfg=None):
        return _info(txid=txid)
    trontx.track = fake
    try:
        # 요청엔 해시 없고 답장 메시지에 해시 → 자동으로 찾아 추적
        reply = SimpleNamespace(text=f"입금 {TX}", caption="")
        rm = SimpleNamespace(text="소담아 이거 트젝 추적해줘", caption="", reply_to_message=reply)
        ctx = SimpleNamespace(svc=SimpleNamespace(cfg=None), request_msg=rm)
        out = await trontx.t_track(ctx, {})
        assert "트론 거래 추적" in out and "215 USDT" in out, out
    finally:
        trontx.track = orig


# ── 명령 ─────────────────────────────────────────────────────
@test
async def command_posts_card():
    db = await make_db()
    svc = await make_svc(db, admins=())
    await db.ensure_chat(CHAT, "방")
    orig = trontx.track

    async def fake(txid, cfg=None):
        return _info(txid=txid)
    trontx.track = fake
    try:
        msg = FakeMsg(CHAT, fake_user(1, "손님"), f".트젝 {TX}", message_id=1)
        ctx = commands.CmdCtx(svc=svc, bot=None, msg=msg, chat_id=CHAT,
                              user=fake_user(1, "손님"), role=Role.MEMBER, args=[TX], argstr=TX)
        await trontx.c_track(ctx)
        assert msg.replies and "트론 거래 추적" in msg.replies[-1] and "215 USDT" in msg.replies[-1], msg.replies
    finally:
        trontx.track = orig


@test
async def command_and_tool_registered():
    for name in ("트젝", "추적", "tx"):
        assert name in commands._INDEX, name
    from sodam import tools
    assert any(t.name == "track_tx" for t in tools.TOOLS), "track_tx 도구 등록"
    assert "track_tx" in tools.READ_ONLY


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_all())
