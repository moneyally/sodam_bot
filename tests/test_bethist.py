"""🎰 배팅내역 조회 (.배팅내역, sodam/panels/bethist.py) — python tests/run_all.py bethist

2026-12-05 오너(수리남 클론 정산): 1주일치 판별 수식표 + [◀이전][다음▶][✖닫기], 아무나·방 공개.
판별 묶기(승/무/패/취소)·합계·페이징·요청자만 버튼."""
import time

from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner
import sodam.handlers  # noqa: F401  (명령 등록: _bethist.register_commands 가 돎)
from sodam import commands
from sodam.panels import bethist as BH
from sodam.permissions import Role

test, run_all = runner()
CHAT = -100700
U = 5001          # 조회 대상(감자)
REQ = 9001        # 요청한 사람
OTHER = 9002      # 딴 사람


async def _led(db, delta, reason, ts, uid=U):
    await db._write("INSERT INTO casino_ledger(chat_id,user_id,delta,reason,ts) VALUES(?,?,?,?,?)",
                    (CHAT, uid, delta, reason, ts))


async def setup():
    db = await make_db()
    svc = await make_svc(db, admins=())
    await db.ensure_chat(CHAT, "방")
    await db.upsert_user(fake_user(U, "감자", "gamjayo"))
    return db, svc


async def _seed_mixed(db):
    """승·무(타이)·패·취소(환불) 각 1 + 리필 1. ts 오름차순 = id 오름차순(짝 맞추기)."""
    t = int(time.time()) - 3600
    await _led(db, -100000, "bet:baccarat", t);       await _led(db, 195000, "win:baccarat", t + 1)      # 승
    await _led(db, -100000, "bet:baccarat", t + 2);   await _led(db, 100000, "win:baccarat", t + 3)      # 무(타이)
    await _led(db, -100000, "bet:baccarat", t + 4)                                                        # 패(꽝)
    await _led(db, -100000, "bet:baccarat", t + 5);   await _led(db, 100000, "refund:baccarat", t + 6)   # 취소(환불)
    await _led(db, 50000, "bailout", t + 7)                                                               # 리필


# ── 판별 묶기 + 합계 ─────────────────────────────────────────────
@test
async def pairs_rounds_and_results():
    db, svc = await setup()
    await _seed_mixed(db)
    rounds = await BH._rounds(db, CHAT, U, int(time.time()) - BH.WEEK)
    res = [r["result"] for r in rounds]
    assert res.count("승") == 1 and res.count("무") == 1 and res.count("패") == 1 and res.count("취소") == 1, res
    win = next(r for r in rounds if r["result"] == "승")
    assert win["bet"] == 100000 and win["win"] == 195000 and win["net"] == 95000, win


@test
async def summary_totals_exact():
    db, svc = await setup()
    await _seed_mixed(db)
    s = await BH._summary(db, CHAT, U, int(time.time()) - BH.WEEK)
    assert s["plays"] == 4, s                      # bet: 4판 (리필·환불은 판 아님)
    assert s["bet"] == 400000, s                   # 총 베팅
    assert s["win"] == 295000, s                   # 총 당첨 (환불은 제외)
    assert s["net"] == -5000, s                    # 순손익 (bet+win+refund 합: +95k +0 -100k +0)
    assert s["refills"] == 1 and s["refill_sum"] == 50000, s


@test
async def card_shows_summary_and_marks():
    db, svc = await setup()
    await _seed_mixed(db)
    text, kb = await BH.card(svc, CHAT, U, "감자", 0, REQ)
    assert text and "감자" in text
    assert "판수 <b>4</b>" in text and "✅1" in text and "❌1" in text, text
    assert "-5,000" in text, text                   # 순손익
    assert "리필 1회" in text, text
    assert "✅승" in text and "❌패" in text, text   # 수식표 마크


@test
async def empty_history_returns_none():
    db, svc = await setup()
    text, kb = await BH.card(svc, CHAT, U, "감자", 0, REQ)
    assert text is None and kb is None


# ── 페이징 ──────────────────────────────────────────────────────
@test
async def pagination_pages_and_slice():
    db, svc = await setup()
    t = int(time.time()) - 3600
    for i in range(12):                              # 패 12판 → 2페이지(10+2)
        await _led(db, -1000, "bet:slot", t + i)
    text0, kb0 = await BH.card(svc, CHAT, U, "감자", 0, REQ)
    assert "(1/2페이지)" in text0, text0
    assert text0.count("❌패") == 10, "첫 페이지 10판"
    # 다음 ▶ 버튼 있음
    labels = [b.text for row in kb0.inline_keyboard for b in row]
    assert any("다음" in x for x in labels) and any("닫기" in x for x in labels), labels
    text1, _ = await BH.card(svc, CHAT, U, "감자", 1, REQ)
    assert "(2/2페이지)" in text1 and text1.count("❌패") == 2, text1


@test
async def nav_buttons_are_colored_and_requester_scoped():
    db, svc = await setup()
    t = int(time.time()) - 3600
    for i in range(12):
        await _led(db, -1000, "bet:slot", t + i)
    _, kb = await BH.card(svc, CHAT, U, "감자", 0, REQ)
    btns = [b for row in kb.inline_keyboard for b in row]
    nxt = next(b for b in btns if "다음" in b.text)
    close = next(b for b in btns if "닫기" in b.text)
    assert nxt.style == "primary" and close.style == "danger", (nxt.style, close.style)   # 색 입힘
    assert nxt.callback_data.endswith(f":{REQ}"), nxt.callback_data                        # 요청자 실림


# ── 콜백 (요청자만) ──────────────────────────────────────────────
@test
async def callback_paging_requester_only():
    db, svc = await setup()
    t = int(time.time()) - 3600
    for i in range(12):
        await _led(db, -1000, "bet:slot", t + i)
    bot = FakeBot()
    from fakes import FakeQuery
    # 딴 사람이 넘기면 거절
    q = FakeQuery(CHAT, fake_user(OTHER, "딴놈"), f"bh:p:{CHAT}:{U}:1:{REQ}")
    await BH.on_cb(svc, bot, q, ["p", str(CHAT), str(U), "1", str(REQ)])
    assert q.answers and q.answers[-1][1] is True and not q.edits, "딴 사람은 거절·수정 안 됨"
    # 요청자가 넘기면 2페이지로 edit
    q2 = FakeQuery(CHAT, fake_user(REQ, "요청자"), f"bh:p:{CHAT}:{U}:1:{REQ}")
    await BH.on_cb(svc, bot, q2, ["p", str(CHAT), str(U), "1", str(REQ)])
    assert q2.edits and "(2/2페이지)" in q2.edits[-1], q2.edits


@test
async def callback_close_requester_only():
    db, svc = await setup()
    bot = FakeBot()
    from fakes import FakeQuery
    q = FakeQuery(CHAT, fake_user(OTHER, "딴놈"), f"bh:x:{REQ}")
    await BH.on_cb(svc, bot, q, ["x", str(REQ)])
    assert q.answers[-1][1] is True, "딴 사람은 못 닫음"
    q2 = FakeQuery(CHAT, fake_user(REQ, "요청자"), f"bh:x:{REQ}")
    await BH.on_cb(svc, bot, q2, ["x", str(REQ)])
    assert q2.answers[-1][0] == "닫았어요"


# ── 명령 ────────────────────────────────────────────────────────
@test
async def command_posts_to_room():
    db, svc = await setup()
    await _seed_mixed(db)
    bot = FakeBot()
    msg = FakeMsg(CHAT, fake_user(U, "감자", "gamjayo"), ".배팅내역", message_id=1)
    ctx = commands.CmdCtx(svc=svc, bot=bot, msg=msg, chat_id=CHAT,
                          user=fake_user(U, "감자", "gamjayo"), role=Role.MEMBER, args=[], argstr="")
    await BH.c_bethist(ctx)
    assert msg.replies and "배팅내역" in msg.replies[-1], msg.replies
    assert msg.reply_kws[-1].get("reply_markup") is not None, "버튼 같이 나와야"


@test
async def command_registered_with_aliases():
    for name in ("배팅내역", "베팅내역", "bethistory"):
        assert name in commands._INDEX, name


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_all())
