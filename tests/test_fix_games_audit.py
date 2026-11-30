"""게임 심층 감사(2026-09-27) 수정 재발 방지: python tests/run_all.py fix_games_audit
카드(블랙잭·하이로우) · 멀티(그래프·경마) · 돈(열린 베팅·파산 구제) · 끝말잇기 · 방별 전송 제한."""
import asyncio
import sqlite3
import time

from telegram.error import BadRequest, RetryAfter

import test_casino_cards as K
import test_casino_core as CC
import test_casino_multi as TM
import test_wordchain2 as W
from fakes import FakeQuery, add_member, fake_user, runner

from sodam import casino, games, wordbot
from sodam.casino import cards as C
from sodam.casino import core, multi
from sodam.ratelimit import ChatRateLimiter

test, run_all = runner()
TM_WINDOW = multi.CRASH_WINDOW


async def cb(svc, bot, q):
    await casino.on_callback(svc, bot, q, q.data.split(":")[1:])
    return q


class FailEditQ(FakeQuery):
    async def edit_message_text(self, text, **kw):
        raise RetryAfter(30)


# ── 카드 ──────────────────────────────────────────────────
@test
async def bj_hit_screen_fails_new_message_has_working_buttons():
    """히트 뒤 화면 수정이 429 → 새 메시지로 지금 카드+버튼 (예전: 화면은 옛 카드, 버튼은 옛 토큰이라 전부 '지난 버튼')."""
    svc, bot, (u,) = await K.setup()
    K.fix("♠5", "♠9", "♠6", "♠7", "♠2", "♠10")          # 나 5·6 → 히트 2 = 13 · 딜러 9·7 → 10 받고 버스트
    msg = await K.cmd(svc, bot, u, "!블랙잭 1000")
    await cb(svc, bot, FailEditQ(K.CHAT, u, K.btn(msg.kbs[-1], "히트")))
    sent = [c for c in bot.named("send_message") if c[3].get("reply_markup")]
    assert sent and "<b>13</b>" in sent[-1][2], sent
    await K.press(svc, bot, u, K.btn(sent[-1][3]["reply_markup"], "스탠드"))
    assert not C.HANDS and await core.balance(svc.db, K.CHAT, u.id) == 11_000
    await K.ledger_ok(svc, [u])
    K.unfix()


@test
async def bj_hit_screen_and_send_fail_old_buttons_still_work():
    svc, bot, (u,) = await K.setup()
    K.fix("♠5", "♠9", "♠6", "♠7", "♠2", "♠10")
    msg = await K.cmd(svc, bot, u, "!블랙잭 1000")
    kb = msg.kbs[-1]

    async def no_send(*a, **k):
        raise RetryAfter(30)
    bot.send_message = no_send
    q = await cb(svc, bot, FailEditQ(K.CHAT, u, K.btn(kb, "히트")))
    assert "합계 13" in q.answers[0][0], q.answers
    del bot.send_message
    await K.press(svc, bot, u, K.btn(kb, "스탠드"))            # 화면에 보이는 (옛) 버튼이 그대로 먹힘
    assert not C.HANDS and await core.balance(svc.db, K.CHAT, u.id) == 11_000
    K.unfix()


class DeadAnswerQ(FakeQuery):
    async def answer(self, *a, **k):
        raise BadRequest("Query is too old and response timeout expired")


@test
async def bj_result_shown_even_if_answer_fails():
    svc, bot, (u,) = await K.setup()
    K.fix("♠10", "♠9", "♠7", "♠7", "♠K")                   # 나 17 · 딜러 16 → K 버스트
    msg = await K.cmd(svc, bot, u, "!블랙잭 1000")
    q = await cb(svc, bot, DeadAnswerQ(K.CHAT, u, K.btn(msg.kbs[-1], "스탠드")))
    assert q.edits and "딜러 버스트" in q.edits[-1], q.edits
    assert await core.balance(svc.db, K.CHAT, u.id) == 11_000
    K.unfix()


@test
async def sweep_does_not_wait_for_slow_screen():
    """만료 정리는 돈만 바로, 화면 수정은 뒤에서 (한 방의 429 대기가 다른 방 카드 명령·버튼을 30초 막던 것)."""
    svc, bot, (u,) = await K.setup()
    K.fix("♠10", "♠9", "♠8", "♠7")                         # 나 18 · 딜러 16 → 스탠드하면 딜러 한 장 더
    K.fix("♠10", "♠9", "♠8", "♠7", "♠A")                   # 딜러 17 → 나 18 승
    await K.cmd(svc, bot, u, "!블랙잭 1000")

    async def slow(*a, **k):
        await asyncio.sleep(5)
    bot.edit_message_text = slow
    C.HANDS[("bj", K.CHAT, u.id)].expires = 0
    t = time.monotonic()
    assert await C.sweep() == 1
    assert time.monotonic() - t < 1.0
    assert await core.balance(svc.db, K.CHAT, u.id) == 11_000 and not C.HANDS
    for task in list(C._BG):
        task.cancel()
    K.unfix()


@test
async def bj_settle_failure_keeps_hand_and_retry_pays():
    """정산 저장 실패(디스크 가득 등) → 판을 다시 열어 둠 → 같은 버튼 다시 누르면 지급 (예전: 판만 닫히고 이긴 돈 사라짐)."""
    svc, bot, (u,) = await K.setup()
    K.fix("♠10", "♠9", "♠7", "♠7", "♠K")
    msg = await K.cmd(svc, bot, u, "!블랙잭 1000")
    stand = K.btn(msg.kbs[-1], "스탠드")
    real, fails = core.credit, [1]

    async def flaky(*a, **k):
        if k.get("close") and fails:
            fails.pop()
            raise sqlite3.OperationalError("database or disk is full")
        return await real(*a, **k)
    core.credit = flaky
    try:
        q = await K.press(svc, bot, u, stand)
    finally:
        core.credit = real
    assert "다시 눌러" in q.answers[0][0] and ("bj", K.CHAT, u.id) in C.HANDS
    await K.press(svc, bot, u, stand)
    assert not C.HANDS and await core.balance(svc.db, K.CHAT, u.id) == 11_000
    await K.ledger_ok(svc, [u])
    K.unfix()


@test
async def bailout_settles_expired_hand_first():
    """올인 블랙잭을 두고 자리 비움 → 만료된 판이 !파산 을 영영 막던 것. 이제 먼저 정산하고 판단."""
    svc, bot, (u,) = await K.setup()
    K.fix("♠10", "♥10", "♠8", "♠9")                        # 나 18 · 딜러 19 → 짐
    await K.cmd(svc, bot, u, "!블랙잭 올인")
    C.HANDS[("bj", K.CHAT, u.id)].expires = 0
    msg = await K.cmd(svc, bot, u, "!파산")
    assert "리필" in msg.replies[-1], msg.replies
    assert await core.balance(svc.db, K.CHAT, u.id) == core.BAILOUT_POINTS
    for task in list(C._BG):
        task.cancel()
    K.unfix()


async def _zero(svc, u):
    await svc.db._write("UPDATE members SET points=0 WHERE chat_id=? AND user_id=?", (K.CHAT, u.id))


@test
async def refill_amount_and_daily_limit_are_room_settings():
    """2026-10-15 벳띵 '0포인트 되면 !리필 로 500만': 금액·하루 횟수는 방 설정, 0 = 제한 없음."""
    svc, bot, (u,) = await K.setup()
    await svc.db.set_setting(K.CHAT, "casino_refill_points", 5_000_000)
    await svc.db.set_setting(K.CHAT, "casino_refill_per_day", 0)
    for _ in range(3):                                         # 제한 없음 → 바닥날 때마다
        await _zero(svc, u)
        msg = await K.cmd(svc, bot, u, "!리필")
        assert "리필" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 5_000_000, msg.replies
    msg = await K.cmd(svc, bot, u, "!리필")                     # 잔액 있으면 안 됨
    assert "미만일 때만" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 5_000_000
    await svc.db.set_setting(K.CHAT, "casino_refill_per_day", 2)
    await _zero(svc, u)
    msg = await K.cmd(svc, bot, u, "!리필")                     # 오늘 이미 3번 → 2번 한도 넘음
    assert "하루 2번" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 0, msg.replies


@test
async def refill_always_lets_player_with_balance_topup():
    """casino_refill_always 켜면 잔액이 남아도 리필 (하루 횟수는 유지) — 난이도 높아 포인트 못 쌓는 방, 2026-11-21 수리남 목사 봇."""
    svc, bot, (u,) = await K.setup()
    await svc.db.set_setting(K.CHAT, "casino_refill_points", 50_000)
    await svc.db.set_setting(K.CHAT, "casino_refill_per_day", 3)
    await core.credit(svc.db, K.CHAT, u.id, 1_000_000, "test")      # 보유금 넉넉 (바닥 아님)
    base = await core.balance(svc.db, K.CHAT, u.id)
    msg = await K.cmd(svc, bot, u, "!리필")                          # 꺼져 있으면(기본) 잔액 있어 거절
    assert "미만일 때만" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == base, msg.replies
    await svc.db.set_setting(K.CHAT, "casino_refill_always", True)   # 켜면 잔액 있어도 리필 (뮤테이션: always 분기 지우면 거절 → FAIL)
    msg = await K.cmd(svc, bot, u, "!리필")
    assert "리필" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == base + 50_000, msg.replies
    for _ in range(2):                                              # 하루 횟수(3)는 그대로
        await K.cmd(svc, bot, u, "!리필")
    assert await core.balance(svc.db, K.CHAT, u.id) == base + 150_000
    msg = await K.cmd(svc, bot, u, "!리필")                          # 4번째는 막힘
    assert "하루 3번" in msg.replies[-1], msg.replies


@test
async def refill_old_day_value_counts_as_one():
    """예전 기록 last_bailout='날짜' 는 오늘 1번 받은 것으로 (하루 1번 방은 그대로 막힘)."""
    svc, bot, (u,) = await K.setup()
    await svc.db._write("UPDATE casino_accounts SET last_bailout=? WHERE chat_id=? AND user_id=?",
                        (core.today(svc), K.CHAT, u.id))
    await _zero(svc, u)
    msg = await K.cmd(svc, bot, u, "!파산")
    assert "하루 한 번" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 0, msg.replies


@test
async def refill_period_monthly():
    """2026-11-30 띵벳 아지트방 '파산 50만, 한 달에 1번': casino_refill_period=month → 그 달 1번만, 달 바뀌면 자동 초기화."""
    svc, bot, (u,) = await K.setup()
    await svc.db.set_setting(K.CHAT, "casino_refill_points", 500_000)
    await svc.db.set_setting(K.CHAT, "casino_refill_per_day", 1)
    await svc.db.set_setting(K.CHAT, "casino_refill_period", "month")
    await _zero(svc, u)
    msg = await K.cmd(svc, bot, u, "!리필")                                # 이번 달 첫 리필 OK
    assert "리필 지원금" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 500_000, msg.replies
    acc = await svc.db._one("SELECT last_bailout FROM casino_accounts WHERE chat_id=? AND user_id=?", (K.CHAT, u.id))
    assert acc["last_bailout"].startswith(core.today(svc)[:7] + "#"), acc["last_bailout"]   # '연-월#1' 로 저장
    await _zero(svc, u)
    msg = await K.cmd(svc, bot, u, "!리필")                                # 같은 달 두 번째 → 막힘 (메시지도 '한 달에')
    assert "한 달에 한 번" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 0, msg.replies
    await svc.db._write("UPDATE casino_accounts SET last_bailout='2000-01#9' WHERE chat_id=? AND user_id=?",
                        (K.CHAT, u.id))                                     # 지난 달 기록 → 키 안 맞아 자동 초기화
    await _zero(svc, u)
    msg = await K.cmd(svc, bot, u, "!리필")
    assert "리필 지원금" in msg.replies[-1] and await core.balance(svc.db, K.CHAT, u.id) == 500_000, msg.replies


@test
async def hilo_prize_exact_cents():
    svc, bot, (u,) = await K.setup()
    K.fix("♠2", "♠9")
    real = C._hl_mults
    C._hl_mults = lambda h: (1.15, 0.0)                    # 100 × 1.15 = 114.999… 이 114 로 깎이던 것
    try:
        msg = await K.cmd(svc, bot, u, "!하이로우 100")
        await K.press(svc, bot, u, K.btn(msg.kbs[-1], "하이"))
        assert C.HANDS[("hl", K.CHAT, u.id)].prize == 115
    finally:
        C._hl_mults = real
        K.unfix()


# ── 돈: 열린 베팅 · 파산 구제 · 차감 실패 ────────────────────
@test
async def failed_debit_is_not_refunded():
    db, svc, bot, ctx = await CC.setup()
    await CC.say(ctx, CC.A, "!가입")
    real = core.debit

    async def boom(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    core.debit = boom
    try:
        await CC.say(ctx, CC.A, "!홀짝 5000 홀")
    except sqlite3.OperationalError:
        pass
    finally:
        core.debit = real
    assert await core.balance(db, CC.CHAT, CC.A.id) == core.START_POINTS, "안 뺀 돈을 환불해서 포인트가 생김"
    assert await CC.ledger_ok(db, CC.A.id) and not core._STAKED


@test
async def bailout_refused_when_bet_open_even_if_precheck_misses():
    """!파산 확인과 지급 사이에 당첨·열린 베팅이 바뀌어도 지급 문장이 다시 확인 (DB 한 문장)."""
    db, svc, bot, ctx = await CC.setup()
    await CC.say(ctx, CC.A, "!가입")
    assert await core.debit(db, CC.CHAT, CC.A.id, core.START_POINTS, "bet:dice")   # 올인 베팅이 열려 있음
    real = core.has_open_bet

    async def missed(*a):
        return False                                       # 앞 확인이 (경쟁으로) 못 봤다고 치고
    core.has_open_bet = missed
    try:
        r = await CC.say(ctx, CC.A, "!파산")
    finally:
        core.has_open_bet = real
    assert "진행 중인 판" in r and await core.balance(db, CC.CHAT, CC.A.id) == 0, r
    await core.credit(db, CC.CHAT, CC.A.id, 500, "win:dice", close=core.START_POINTS)   # 당첨이 먼저 들어옴
    real_bal = core.balance

    async def stale(db_, cid, uid):
        return 0                                           # 앞 확인은 옛 잔액(0)을 읽음
    core.balance = stale
    core.has_open_bet = missed
    try:
        await CC.say(ctx, CC.A, "!파산")
    finally:
        core.balance, core.has_open_bet = real_bal, real
    assert await core.balance(db, CC.CHAT, CC.A.id) == 500, "당첨금과 파산 구제를 둘 다 받음"


@test
async def open_bets_closed_by_every_game_path():
    """홀짝·룰렛·바카라·블랙잭·하이로우 뒤 casino_open 이 비어 있음 (남으면 재시작 때 환불 = 포인트 생김)."""
    svc, bot, (u,) = await K.setup()
    K.fix("♠10", "♥10", "♠8", "♠9")
    await K.cmd(svc, bot, u, "!바카라 1000 플")
    K.fix("♠10", "♥10", "♠8", "♠9")
    msg = await K.cmd(svc, bot, u, "!블랙잭 1000")
    await K.press(svc, bot, u, K.btn(msg.kbs[-1], "스탠드"))
    K.fix("♠7", "♠9")
    msg = await K.cmd(svc, bot, u, "!하이로우 1000")
    q = await K.press(svc, bot, u, K.btn(msg.kbs[-1], "하이"))
    await K.press(svc, bot, u, K.btn(q.kb, "그만"))
    K.unfix()
    assert not await svc.db._all("SELECT * FROM casino_open")
    await K.ledger_ok(svc, [u])


# ── 멀티 ──────────────────────────────────────────────────
@test
async def horse_paid_before_animation_so_shutdown_keeps_result():
    """경주 GIF(결과가 보임) 도중 봇 종료 → 예전엔 전원 환불(진 사람도). 이제 정산 먼저라 결과대로."""
    env = await TM.setup()
    multi._rand = lambda n: 0                              # 1번 우승
    a, b = env.users[:2]
    await TM.say(env, a, "!경마 1000 1")
    await TM.say(env, b, "!경마 1000 2")
    showing, hang = asyncio.Event(), asyncio.Event()

    async def gif(*a_, **k):
        showing.set()
        await hang.wait()
    env.bot.send_animation = gif
    env.clock.go.set()
    await asyncio.wait_for(showing.wait(), 60)            # 서버 배포 테스트(1코어·병렬)에선 5초를 넘긴 적 있음 (2026-10-05)
    await multi.abandon_all()                              # 봇 종료
    assert await TM.bal(env, a) == core.START_POINTS - 1000 + 4700
    assert await TM.bal(env, b) == core.START_POINTS - 1000
    await TM.ledger_consistent(env)
    TM.restore()


@test
async def crash_starts_when_chart_is_shown():
    """차트 보내기가 늦어도(10초) 배수는 차트가 뜬 뒤부터 오름. 뜨기 전 !스톱 은 '곧 출발'."""
    env = await TM.setup(crash=300)
    a = env.users[0]
    await TM.say(env, a, "!그래프 1000")
    r = multi.current(TM.CHAT, "crash")
    seen = []
    real = env.bot.send_message

    async def slow_send(chat_id, text, **kw):
        if "상승 중" in text:
            seen.append((await r.try_stop(a.id))[0])
            env.clock.t += 10
        return await real(chat_id, text, **kw)
    env.bot.send_message = slow_send

    async def stop():
        await r.try_stop(a.id)
    env.clock.at(TM_WINDOW + 10.0, stop)                   # 베팅 15초 + 보내기 10초 = 차트가 뜬 순간
    await TM.finish(env, "crash")
    assert seen and "곧 출발" in seen[0], seen
    assert r.players[a.id].cash_at == 100, r.players[a.id].cash_at
    await TM.ledger_consistent(env)
    TM.restore()


@test
async def stop_popup_shows_plain_name():
    env = await TM.setup(crash=300)
    u = fake_user(999, "A&B <3")
    await add_member(env.db, TM.CHAT, u)
    await TM.say(env, u, "!가입")
    env.users.append(u)
    await TM.say(env, u, "!그래프 1000")
    r = multi.current(TM.CHAT, "crash")
    q = FakeQuery(TM.CHAT, u, f"cs:cr:{r.rid}")

    async def press():
        await multi.cb_crash(env.svc, env.bot, q, [r.rid])
    env.clock.at(TM_WINDOW + 1.0, press)
    await TM.finish(env, "crash")
    assert "A&B <3" in q.answers[0][0] and "&amp;" not in q.answers[0][0], q.answers
    TM.restore()


# ── 끝말잇기 ──────────────────────────────────────────────
@test
async def wordchain_error_mid_move_ends_game_not_stuck():
    db, svc, bot, g = await W.setup()
    g.cancel_timer()
    g.last, g.used = "기차", {"기차"}

    async def broken(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    g.award = broken
    ok, _ = await W.text(svc, W.A, "차표")
    assert ok and g.finished and not svc.games.is_active(W.CHAT)
    assert any("문제가 생겨서" in t for t in W.said(bot))
    assert "시작" in await svc.games.start(bot, W.CHAT, W.A.id, "끝말잇기")   # 방이 풀림


@test
async def late_answer_during_bot_message_gets_reaction_not_spoiler():
    """A 가 먼저 이은 뒤 B 가 같은 문제로 답 → 🙈 (예전: '지금은 표창→창' 힌트로 봇 다음 말이 미리 보임)."""
    db, svc, bot, g = await W.setup()
    g.cancel_timer()
    g.last, g.used = "기차", {"기차"}
    real_say = g.say
    posting = asyncio.Event()

    async def slow_say(text, **kw):
        posting.set()
        await asyncio.sleep(0.05)
        return await real_say(text, **kw)
    g.say = slow_say
    orig, wordbot.move = wordbot.move, W.plays("표창")
    try:
        first = asyncio.create_task(W.text(svc, W.A, "차표"))
        await posting.wait()
        ok, mb = await W.text(svc, W.B, "차고")
        await first
    finally:
        wordbot.move = orig
    assert ok and (mb.message_id, "🙈") in W.reactions(bot) and not mb.replies, (W.reactions(bot), mb.replies)


@test
async def turn_timeout_and_answer_together_send_one_correct_notice():
    """탈락 안내가 간격을 기다리는 사이 다음 사람이 답함 → 두 안내가 옛 차례로 나가던 것. 이제 한 번에 맞게."""
    db, svc, bot, g = await W.setup("끝말잇기 차례")
    for u in (W.A, W.B, W.C):
        await W.press(svc, u, "wc:j")
    await W.press(svc, W.A, "wc:go")
    await asyncio.sleep(0)
    g.cancel_timer()
    g.last, g.used = "기차", {"기차"}
    users = {u.id: u for u in (W.A, W.B, W.C)}
    gap = games.GAP_SECONDS
    games.GAP_SECONDS = 0.1
    try:
        n = len(W.said(bot))
        g._said = time.monotonic()                          # 방금 글을 올림 → 다음 안내는 0.1초 기다림
        out = g.players[0][0]
        g.set_timer(0, g._turn_timeout)
        await asyncio.sleep(0.02)                           # 탈락 안내가 기다리는 중
        nxt = users[g.players[0][0]]
        await W.text(svc, nxt, "차표")
        await asyncio.sleep(0.3)
    finally:
        games.GAP_SECONDS = gap
    new = W.said(bot)[n:]
    assert len(new) == 1, new
    assert "탈락" in new[0] and "✅ 차표" in new[0] and "<b>차표</b>" in new[0], new
    assert str(g.players[0][0]) in new[0] and out not in [p for p, _ in g.players]
    g.cancel_timer()


@test
async def old_join_buttons_do_not_drive_new_game():
    db, svc, bot, g1 = await W.setup("끝말잇기 차례")
    old = g1.gid
    await svc.games.stop(W.CHAT)
    assert "시작" in await svc.games.start(bot, W.CHAT, W.A.id, "끝말잇기 차례")
    g2 = svc.games.active[W.CHAT]
    q = await W.press(svc, W.B, f"wc:j:{old}")
    assert "지난 게임" in q.answers[-1][0] and not g2.players
    q = await W.press(svc, W.B, f"wc:j:{g2.gid}")
    assert g2.players and g2.players[0][0] == W.B.id
    g2.cancel_timer()


# ── 방별 전송 제한 ────────────────────────────────────────
@test
async def rate_limit_pause_only_that_room():
    """한 방이 429 를 받아도 다른 방 요청은 안 멈춤 (PTB 기본은 봇 전체를 멈춰 '한쪽 할 때 다른 쪽이 안 됨')."""
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=0, max_retries=1)
    hit = [1]

    async def room_a():
        if hit:
            hit.pop()
            raise RetryAfter(1)
        return "a"

    async def room_b():
        return "b"
    ta = asyncio.create_task(lim.process_request(room_a, (), {}, "sendMessage", {"chat_id": -1001}, None))
    await asyncio.sleep(0.05)                                # A 가 1초 쉬는 중
    t = time.monotonic()
    assert await lim.process_request(room_b, (), {}, "sendMessage", {"chat_id": -1002}, None) == "b"
    assert time.monotonic() - t < 0.3, "다른 방까지 멈춤"
    assert await ta == "a"


@test
async def rate_limit_room_does_not_burst():
    """분당 18 이라도 한꺼번에 18개를 몰아 보내면 텔레그램이 그 방을 2~3분 막음 (2026-10-15 벳띵) →
    한 번에 GROUP_BURST 개까지만, 나머지는 고르게."""
    from sodam.ratelimit import GROUP_BURST
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=18, group_time_period=60, max_retries=0)
    g = lim._get_group_limiter(-1001)
    assert g.max_rate == GROUP_BURST <= 3, g.max_rate
    assert abs(g.time_period - 60 * GROUP_BURST / 18) < 1e-6
    sent = []

    async def send():
        sent.append(time.monotonic())
        return True
    t = time.monotonic()
    for _ in range(GROUP_BURST + 1):
        await lim.process_request(send, (), {}, "sendMessage", {"chat_id": -1001}, None)
    assert sent[GROUP_BURST - 1] - t < 0.3, "처음 몇 개는 바로"
    assert sent[GROUP_BURST] - t > 1.5, "그다음은 기다려야 함 (몰아 보내기 X)"


@test
async def rate_limit_only_counts_posts():
    """'입력 중'·지우기·멤버 확인은 방 글 한도에 안 셈 → 여럿이 부른 방(뉴월드 2026-10-16)에서 답이 1~2분 밀리던 것."""
    from sodam.ratelimit import GROUP_BURST, posts
    assert posts("sendMessage") and posts("editMessageMedia") and posts("copyMessage") and posts("sendPhoto")
    assert not posts("sendChatAction") and not posts("deleteMessage") and not posts("getChatMember")
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=12, group_time_period=60, max_retries=0)
    sent = []

    async def send():
        sent.append(time.monotonic())
        return True
    t = time.monotonic()
    for ep in ["sendChatAction"] * 6 + ["deleteMessage"] * 4 + ["getChatMember"] * 4:
        await lim.process_request(send, (), {}, ep, {"chat_id": -1001}, None)
    for _ in range(GROUP_BURST):
        await lim.process_request(send, (), {}, "sendMessage", {"chat_id": -1001}, None)
    assert sent[-1] - t < 0.3, "글 아닌 요청이 답 자리를 먹으면 안 됨"
    assert lim.backlog(-1001) == 0


@test
async def rate_limit_media_budget_per_room():
    """1분에 그림·움짤 MEDIA_PER_MIN 개 넘게 올린 방은 media_ok False (게임은 글자 결과) — 다른 방·글은 그대로 (2026-10-16 벳띵)."""
    from types import SimpleNamespace
    from sodam import ratelimit as RL
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=600, group_time_period=60, max_retries=0)
    bot = SimpleNamespace(rate_limiter=lim)

    async def send():
        return True
    for _ in range(RL.MEDIA_PER_MIN - 1):
        await lim.process_request(send, (), {}, "sendAnimation", {"chat_id": -1001}, None)
    for _ in range(5):
        await lim.process_request(send, (), {}, "sendMessage", {"chat_id": -1001}, None)
    assert RL.media_ok(bot, -1001)
    await lim.process_request(send, (), {}, "editMessageMedia", {"chat_id": -1001}, None)
    assert RL.media_ok(bot, -1001), "결과 사진 바꾸기는 움짤 수에 안 셈"
    await lim.process_request(send, (), {}, "sendAnimation", {"chat_id": -1001}, None)
    assert not RL.media_ok(bot, -1001) and RL.media_ok(bot, -1002)
    assert RL.photo_ok(bot, -1001), "움짤이 막혀도 결과 카드 사진은 됨"
    for _ in range(RL.PHOTO_PER_MIN):
        await lim.process_request(send, (), {}, "sendPhoto", {"chat_id": -1001}, None)
    assert not RL.photo_ok(bot, -1001)


@test
async def rate_limit_room_slows_after_429():
    """429 를 받은 방은 한동안 절반 속도·한 번에 1개 → 거듭 걸려 몇 분씩 막히는 것 방지. 다른 방은 그대로."""
    from sodam import ratelimit as RL
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=12, group_time_period=60, max_retries=1)
    slow_rate = 12 * RL.SLOW_FACTOR
    hit = [1]

    async def send():
        if hit:
            hit.pop()
            raise RetryAfter(0.05)
        return True
    assert await lim.process_request(send, (), {}, "sendMessage", {"chat_id": -1001}, None)
    g = lim._get_group_limiter(-1001)
    assert lim.slow(-1001) and g.max_rate == 1 and abs(g.time_period - 60 / slow_rate) < 1e-6, (g.max_rate, g.time_period)
    other = lim._get_group_limiter(-1002)
    assert other.max_rate == RL.GROUP_BURST and not lim.slow(-1002)
    lim._slow_until[-1001] = 0                                  # 시간이 지나면 원래 속도로
    g = lim._get_group_limiter(-1001)
    assert g.max_rate == RL.GROUP_BURST and abs(g.time_period - 60 * RL.GROUP_BURST / 12) < 1e-6



@test
async def busy_room_game_sends_result_once():
    """방에 보낼 글이 밀렸거나 막혔던 방이면 바카라는 움짤+수정(2번) 대신 결과 그림 한 장(1번)."""
    from sodam import ratelimit as RL
    svc, bot, (u,) = await K.setup()
    lim = ChatRateLimiter(overall_max_rate=0, group_max_rate=12, max_retries=0)
    bot.rate_limiter = lim
    lim._slow_until[K.CHAT] = time.monotonic() + 60
    assert RL.busy(bot, K.CHAT)
    n = len(bot.calls)
    msg = await K.cmd(svc, bot, u, "!바카라 1000 플")
    new = [c[0] for c in bot.calls[n:]]
    sends = sum(c.startswith("send_") for c in new) + len(msg.replies)   # 그림(bot)이든 글자 답(msg)이든
    assert sends == 1, (new, msg.replies)
    assert not [c for c in new if c.startswith("edit")], new
    lim._slow_until[K.CHAT] = 0                                  # 안 바쁘면 원래대로 연출(고치기)
    core._last_bet.clear()                                       # 연속 베팅 간격(2초) 건너뜀
    n = len(bot.calls)
    await K.cmd(svc, bot, u, "!바카라 1000 플")
    assert [c for c in bot.calls[n:] if c[0].startswith("edit")], bot.calls[n:]
    await K.ledger_ok(svc, [u])


if __name__ == "__main__":
    run_all()
