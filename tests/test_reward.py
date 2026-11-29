"""🪙 채팅 적립 포인트 + 🏪 상점(환전). python tests/run_all.py reward

sodam/reward.py(코어) + sodam/panels/reward.py(상점·환전·지급버튼·명령·자정틱·AI). 2026-11-29 오너·뉴월드.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeBot, add_member, fake_user, make_db, make_svc, runner  # noqa: E402

from sodam import reward, util  # noqa: E402
from sodam.panels import reward as P  # noqa: E402
from sodam.commands import CmdCtx  # noqa: E402
from sodam.permissions import Role  # noqa: E402

test, run_all = runner()
ROOM = -100500
ADMIN = fake_user(1, "방장", "boss")
A = fake_user(10, "에이", "aaa")
B = fake_user(20, "비이", "bbb")
C = fake_user(30, "씨이", "ccc")


async def _setup(**settings):
    db = await make_db()
    svc = await make_svc(db, admins={ADMIN.id})
    bot = FakeBot()
    bot.chat_admins = {ROOM: [ADMIN]}
    await db._write("INSERT INTO chats(chat_id, title, settings) VALUES(?,?,?)", (ROOM, "뉴월드", "{}"))
    for u in (ADMIN, A, B, C):
        await add_member(db, ROOM, u, joined=True)
    for k, v in settings.items():
        await db.set_setting(ROOM, k, v)
    P._pick_at.clear()
    P._last["grant"] = ""
    return db, svc, bot


async def _chats(db, user, n, days_ago=1):
    """어제(기본) 범위에 긴 글 n개 심기 (적립 집계용)."""
    tz = util.ZoneInfo("Asia/Seoul")
    base = util.day_start(tz, days_ago) + 3600
    for i in range(n):
        await db._write("INSERT INTO messages(chat_id, user_id, msg_id, text, ts, is_bot) VALUES(?,?,?,?,?,0)",
                        (ROOM, user.id, 1000 + user.id * 100 + i, f"안녕하세요 글 {user.id}-{i}", base + i, ))


def _q(user, chat=ROOM, mid=5, text_html="🪙 환전 신청"):
    box = SimpleNamespace(answers=[], edits=[])

    async def answer(t=None, show_alert=False):
        box.answers.append(t)

    async def edit_message_text(t, **kw):
        box.edits.append(t)
    return SimpleNamespace(from_user=user, answer=answer, edit_message_text=edit_message_text,
                           message=SimpleNamespace(chat=SimpleNamespace(id=chat), message_id=mid, text_html=text_html)), box


def _cmd(svc, bot, user, text, args, role=Role.MEMBER):
    return CmdCtx(svc=svc, bot=bot, msg=SimpleNamespace(message_id=7, reply_to_message=None,
                  reply_text=_mk_reply(bot, user)), chat_id=ROOM, user=user, role=role, args=args, argstr=" ".join(args))


def _mk_reply(bot, user):
    async def reply_text(text, **kw):
        bot.calls.append(("send_message", ROOM, text, kw))
        return SimpleNamespace(message_id=8)
    return reply_text


# ── 구간 파싱 ─────────────────────────────────────────────
@test
def tiers_parse_sort_and_reward():
    t = reward.parse_tiers("500:500, 0:100, 1000:1000")
    assert t == [[1000, 1000], [500, 500], [0, 100]], t          # 채팅 많은 구간 먼저
    assert reward.tier_points(t, 1500) == 1000
    assert reward.tier_points(t, 700) == 500
    assert reward.tier_points(t, 3) == 100
    assert reward.tier_points(t, 0) == 100
    try:
        reward.valid_tiers("이상한거")
        assert False, "형식 틀리면 거절해야"
    except ValueError:
        pass


# ── 하루 보상 + 통합 누적 (자정) ──────────────────────────
@test
async def daily_grant_tiers_and_cumulative_once():
    db, svc, bot = await _setup(reward_enabled=True,
                                reward_daily_tiers=reward.valid_tiers("3:30, 2:20, 0:5"),
                                reward_cumul_each=3, reward_cumul_points=100)
    await _chats(db, A, 4)   # 4개 → 30p, 누적 4 → 3의 1배수 → +100
    await _chats(db, B, 2)   # 2개 → 20p
    await _chats(db, C, 1)   # 1개 → 5p
    tz = svc.cfg.tz
    since, until = util.day_start(tz, 1), util.day_start(tz, 0)
    n = await reward.grant_daily(svc, ROOM, "2026-11-28", since, until)
    assert n == 3, n
    assert await reward.balance(db, ROOM, A.id) == 130, await reward.balance(db, ROOM, A.id)   # 30 + 누적 100
    assert await reward.balance(db, ROOM, B.id) == 20
    assert await reward.balance(db, ROOM, C.id) == 5
    # 같은 날 다시 돌려도 중복 지급 없음 (reward_daily 멱등)
    await reward.grant_daily(svc, ROOM, "2026-11-28", since, until)
    assert await reward.balance(db, ROOM, A.id) == 130, "두 번 돌려도 안 늘어야"


@test
async def cumulative_crosses_multiple_milestones():
    db, svc, bot = await _setup(reward_enabled=True,
                                reward_daily_tiers=reward.valid_tiers("0:0"),   # 하루 보상 0 → 누적만 검사
                                reward_cumul_each=5, reward_cumul_points=50)
    await _chats(db, A, 12)   # 누적 12 → 5·10 두 배수 → +100
    tz = svc.cfg.tz
    await reward.grant_daily(svc, ROOM, "d1", util.day_start(tz, 1), util.day_start(tz, 0))
    assert await reward.balance(db, ROOM, A.id) == 100, await reward.balance(db, ROOM, A.id)


# ── 상점 구매 게이트 ──────────────────────────────────────
@test
async def why_cant_buy_gates():
    db, svc, bot = await _setup(reward_enabled=True, reward_min_cashout=0, reward_week_min=0)
    iid = await reward.add_item(db, ROOM, "배달쿠폰 1만", 9000, "coupon")
    item = await reward.get_item(db, ROOM, iid)
    s = await db.get_settings(ROOM)
    # 잔액 부족
    assert await reward.why_cant_buy(svc, ROOM, A.id, item, s) is not None
    await reward._credit(db, ROOM, A.id, 9000, "admin")
    s = await db.get_settings(ROOM)
    assert await reward.why_cant_buy(svc, ROOM, A.id, item, s) is None
    # 최소 환전 게이트
    await db.set_setting(ROOM, "reward_min_cashout", 20000)
    s = await db.get_settings(ROOM)
    assert "부터" in (await reward.why_cant_buy(svc, ROOM, A.id, item, s) or "")
    # 주간 채팅 게이트
    await db.set_setting(ROOM, "reward_min_cashout", 0)
    await db.set_setting(ROOM, "reward_week_min", 1000)
    s = await db.get_settings(ROOM)
    assert "이번 주" in (await reward.why_cant_buy(svc, ROOM, A.id, item, s) or "")


@test
async def buy_deducts_once_and_blocks_overdraw():
    db, svc, bot = await _setup(reward_enabled=True)
    iid = await reward.add_item(db, ROOM, "쿠폰", 50, "coupon")
    item = await reward.get_item(db, ROOM, iid)
    await reward._credit(db, ROOM, A.id, 100, "admin")
    ok, oid, left = await reward.buy(db, ROOM, A.id, item)
    assert ok and left == 50 and oid
    ok2, _, _ = await reward.buy(db, ROOM, A.id, item)
    assert ok2 and await reward.balance(db, ROOM, A.id) == 0
    ok3, _, _ = await reward.buy(db, ROOM, A.id, item)
    assert not ok3, "잔액 0이면 구매 실패"


# ── 상점 버튼 흐름 (신청 → 방장 지급/반려) ────────────────
@test
async def shop_button_flow_notifies_admin_and_pays_once():
    db, svc, bot = await _setup(reward_enabled=True, reward_week_min=0, reward_min_cashout=0)
    iid = await reward.add_item(db, ROOM, "배달쿠폰 1만", 9000, "coupon")
    await reward._credit(db, ROOM, A.id, 9000, "admin")
    # 품목 탭 → 본인용 확인 카드
    q, box = _q(A)
    await P.on_button(svc, bot, q, ["pick", str(iid)])
    card = [c for c in bot.named("send_message") if c[1] == ROOM][-1]
    assert "신청" in card[2]
    data = card[3]["reply_markup"].inline_keyboard[0][0].callback_data
    assert data == f"rw:buy:{iid}:{A.id}"
    # 남이 신청 못 함
    q, box = _q(B)
    await P.on_button(svc, bot, q, ["buy", str(iid), str(A.id)])
    assert "본인만" in (box.answers[0] or "")
    # 본인 신청 → 차감 + 방장 1:1 알림
    q, box = _q(A)
    await P.on_button(svc, bot, q, ["buy", str(iid), str(A.id)])
    assert await reward.balance(db, ROOM, A.id) == 0
    dm = [c for c in bot.named("send_message") if c[1] == ADMIN.id]
    assert dm, "방장 1:1 알림"
    pay = dm[-1][3]["reply_markup"].inline_keyboard[0][0].callback_data
    assert pay.endswith(":done")
    parts = pay.split(":")[1:]
    # 멤버가 지급 버튼 누르면 거절
    q, box = _q(A, chat=A.id)
    await P.on_paid(svc, bot, q, parts)
    assert "관리자만" in (box.answers[0] or "")
    # 방장이 지급완료 → 한 번만
    q, box = _q(ADMIN, chat=ADMIN.id)
    await P.on_paid(svc, bot, q, parts)
    assert "지급 완료" in (box.answers[0] or "")
    q, box = _q(ADMIN, chat=ADMIN.id)
    await P.on_paid(svc, bot, q, parts)
    assert "이미" in (box.answers[0] or ""), "두 번 지급 안 됨"
    assert await reward.balance(db, ROOM, A.id) == 0, "지급완료는 환불 아님"


@test
async def refund_restores_points():
    db, svc, bot = await _setup(reward_enabled=True)
    iid = await reward.add_item(db, ROOM, "쿠폰", 5000, "coupon")
    item = await reward.get_item(db, ROOM, iid)
    await reward._credit(db, ROOM, A.id, 5000, "admin")
    ok, oid, _ = await reward.buy(db, ROOM, A.id, item)
    assert ok and await reward.balance(db, ROOM, A.id) == 0
    q, box = _q(ADMIN, chat=ADMIN.id)
    await P.on_paid(svc, bot, q, [str(ROOM), str(oid), "refund"])
    assert "환불" in (box.answers[0] or "")
    assert await reward.balance(db, ROOM, A.id) == 5000, "반려 = 포인트 환불"


# ── 관리자 수동 지급/차감 명령 ────────────────────────────
@test
async def admin_give_and_take_commands():
    db, svc, bot = await _setup(reward_enabled=True)
    ctx = _cmd(svc, bot, ADMIN, ".적립지급 10 5000", ["10", "5000"], role=Role.ADMIN)
    await P.c_give(ctx)
    assert await reward.balance(db, ROOM, A.id) == 5000
    ctx = _cmd(svc, bot, ADMIN, ".적립차감 10 2000", ["10", "2000"], role=Role.ADMIN)
    await P.c_take(ctx)
    assert await reward.balance(db, ROOM, A.id) == 3000


# ── 🎁 실시간 랜덤 포인트 ──────────────────────────────────
def _rmsg(user, text, mid=9):
    return SimpleNamespace(chat_id=ROOM, from_user=user, text=text, caption=None, message_id=mid)


@test
def weights_parse_and_pick():
    import random as _r
    t = reward.parse_weights("50:80, 100:15, 1000:5")
    assert t == [[50, 80], [100, 15], [1000, 5]]
    _r.seed(3)
    import collections
    c = collections.Counter(reward.pick_weighted(t, _r) for _ in range(6000))
    assert c[50] > c[100] > c[1000] and c[1000] > 0, c      # 가중치 비율대로
    assert reward.pick_weighted([[50, 100]]) == 50          # 한 개면 그것만
    try:
        reward.valid_weights("공짜")
        assert False
    except ValueError:
        pass


@test
async def random_drop_awards_and_respects_cooldown():
    db, svc, bot = await _setup(reward_enabled=True, reward_random_on=True,
                                reward_random_pct=100, reward_random_gap=10,
                                reward_random_table=reward.valid_weights("50:100"))
    P._random_at.clear(); P._random_say.clear()
    await P._on_message(svc, bot, _rmsg(A, "안녕하세요 반가워요"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 50, await reward.balance(db, ROOM, A.id)
    assert any("랜덤 포인트" in c[2] for c in bot.named("send_message")), "방에 당첨 안내"
    # 같은 사람 쿨다운 안 → 또 쳐도 안 들어감 (farming 차단)
    await P._on_message(svc, bot, _rmsg(A, "또 칠게요 하나둘"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 50, "쿨다운 중엔 추가 적립 없음"


@test
async def random_points_preset_amount_and_weighted_override():
    # 금액은 버튼 프리셋(reward_random_points) — 50/100/150/200
    db, svc, bot = await _setup(reward_enabled=True, reward_random_on=True, reward_random_pct=100,
                                reward_random_gap=0, reward_random_points=200)
    P._random_at.clear(); P._random_say.clear()
    await P._on_message(svc, bot, _rmsg(A, "금액 프리셋 테스트"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 200, await reward.balance(db, ROOM, A.id)
    # 금액 하나(표 1개)면 버튼 금액 그대로
    assert reward.random_amount({"reward_random_points": 200, "reward_random_table": "50:100"}) == 200
    # 여러 금액 가중치(고급)면 그게 덮음 (표 값 중에서 뽑음, 버튼 금액 무시)
    import random as _r
    _r.seed(5)
    amt = reward.random_amount({"reward_random_points": 200, "reward_random_table": "50:50, 500:50"}, _r)
    assert amt in (50, 500) and amt != 200, amt


@test
async def random_drop_probability_gate():
    import random as _r
    db, svc, bot = await _setup(reward_enabled=True, reward_random_on=True, reward_random_pct=1,
                                reward_random_gap=0, reward_random_table=reward.valid_weights("50:100"))
    P._random_at.clear(); P._random_say.clear()
    _r.seed(0)                                   # random.random() 첫 값 ≈ 0.844 → 84% >= 1% → 안 당첨
    await P._on_message(svc, bot, _rmsg(A, "확률 테스트 메시지"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 0, "확률 밖이면 안 들어감"


@test
async def random_drop_skips_short_commands_bots_and_off():
    db, svc, bot = await _setup(reward_enabled=True, reward_random_on=True,
                                reward_random_pct=100, reward_random_gap=0,
                                reward_random_table=reward.valid_weights("50:100"))
    P._random_at.clear(); P._random_say.clear()
    await P._on_message(svc, bot, _rmsg(A, "ㅇ"), Role.MEMBER)            # 너무 짧음
    await P._on_message(svc, bot, _rmsg(B, ".적립"), Role.MEMBER)          # 명령
    await P._on_message(svc, bot, _rmsg(C, "!바카라 1000"), Role.MEMBER)   # ! 게임
    bot_user = fake_user(900, "봇", "x", is_bot=True)
    await P._on_message(svc, bot, _rmsg(bot_user, "나는 봇이다 길게"), Role.MEMBER)
    for u in (A, B, C, bot_user):
        assert await reward.balance(db, ROOM, u.id) == 0, u.id
    # 확률 0 → 아무도 안 됨
    await db.set_setting(ROOM, "reward_random_pct", 0)
    await P._on_message(svc, bot, _rmsg(A, "긴 메시지 하나 더"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 0
    # 기능 꺼짐 → 안 됨
    await db.set_setting(ROOM, "reward_random_pct", 100)
    await db.set_setting(ROOM, "reward_random_on", False)
    await P._on_message(svc, bot, _rmsg(A, "긴 메시지 또 하나"), Role.MEMBER)
    assert await reward.balance(db, ROOM, A.id) == 0


if __name__ == "__main__":
    run_all()
