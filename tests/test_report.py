"""🚨 신고 접수센터 (sodam/report.py · panels/report.py · commands .신고/.신고목록).
접수번호 → 검토 → 조치(뮤트/밴/수배) → 종료, 답글·@아이디·고유번호(ID) 신고, 수배(fedban) 짝.
python tests/run_all.py report"""
from types import SimpleNamespace

from fakes import FakeBot, FakeMsg, FakeQuery, add_member, fake_user, make_db, make_svc, runner

import sodam.__main__  # noqa: F401  (실제 시작 순서로 설정·패널·스키마·훅 등록)
from sodam import commands, fedban, report
from sodam.commands import CmdCtx
from sodam.panels import report as P
from sodam.permissions import Role

test, run_all = runner()

CHAT = -1001000000777
OWNER, ADMIN, REP, REP2, BAD = 900, 901, 902, 903, 904


async def setup():
    db = await make_db()
    svc = await make_svc(db, admins={ADMIN})
    svc.perms.owner_ids = {OWNER}
    bot = FakeBot(admins=[fake_user(ADMIN, "문주")])
    for uid, name in ((OWNER, "오너"), (ADMIN, "문주"), (REP, "신고자"), (REP2, "신고자2"), (BAD, "나쁜놈")):
        await db.upsert_user(fake_user(uid, name))
        await add_member(db, CHAT, fake_user(uid, name))
    await db.set_setting(CHAT, "report_enabled", True)   # 기본 꺼짐 → 테스트에선 켬 (끈 경우는 따로 검사)
    report.REPORTER_GAP = 0   # 대부분 테스트는 연속 신고 쿨다운 끔 (쿨다운은 따로 검사)
    return db, svc, bot


def query(uid, data=""):
    q = FakeQuery(CHAT, fake_user(uid, "누구"), data)
    return q


# ── 접수 ──────────────────────────────────────────────────
@test
async def create_assigns_number_and_notifies_admin():
    db, svc, bot = await setup()
    no, msg = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "코인 사기 DM")
    assert no > 0 and f"#{no}" in msg, (no, msg)
    case = await report.get_case(db, no)
    assert case["status"] == "open" and case["target_id"] == BAD and case["reason"] == "코인 사기 DM"
    assert await report._reporter_count(db, no) == 1
    # 관리자(문주)에게 1:1 알림이 감 (방엔 비공개)
    dm = [c for c in bot.calls if c[0] == "send_message" and c[1] == ADMIN and f"신고 #{no}" in c[2]]
    assert dm, bot.calls


@test
async def duplicate_same_target_bumps_not_new_number():
    db, svc, bot = await setup()
    no1, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기")
    no2, msg = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP2, "신고자2", "또 사기")
    assert no1 == no2, (no1, no2)                       # 같은 사람 = 같은 접수번호
    assert await report._reporter_count(db, no1) == 2   # 신고자만 늘어남
    assert await report.open_count(db, CHAT) == 1       # 미처리 1건
    assert "함께 접수" in msg, msg


@test
async def self_and_bot_report_rejected():
    db, svc, bot = await setup()
    no, msg = await report.create(svc, bot, CHAT, REP, "신고자", REP, "신고자", "나 신고")
    assert no == 0 and "자기 자신" in msg, msg
    no, msg = await report.create(svc, bot, CHAT, bot.id, "봇", REP, "신고자", "봇 신고")
    assert no == 0 and "봇" in msg, msg


@test
async def daily_limit_caps_reporter():
    db, svc, bot = await setup()
    for i in range(report.REPORTER_DAILY):   # 서로 다른 대상 (중복 접수로 안 묶이게)
        no, _ = await report.create(svc, bot, CHAT, 5000 + i, f"대상{i}", REP, "신고자", "사유")
        assert no > 0, i
    no, msg = await report.create(svc, bot, CHAT, 5999, "대상x", REP, "신고자", "사유")
    assert no == 0 and "하루" in msg, msg


@test
async def cooldown_blocks_rapid_same_reporter():
    db, svc, bot = await setup()
    report.REPORTER_GAP = 20
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사유")
    assert no > 0
    no2, msg = await report.create(svc, bot, CHAT, 8888, "다른놈", REP, "신고자", "또")
    assert no2 == 0 and "조금 뒤" in msg, msg


# ── 조치 (관리자 버튼) ─────────────────────────────────────
@test
async def admin_mute_button_mutes_and_resolves():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "도배")
    q = query(ADMIN, f"rpc:mute:{no}")
    await report.on_case(svc, bot, q, ["mute", str(no)])
    assert bot.member_status.get((CHAT, BAD)) == "restricted", bot.member_status
    case = await report.get_case(db, no)
    assert case["status"] == "acted" and "뮤트" in (case["action"] or ""), case
    mlog = await db._one("SELECT detail FROM mod_log WHERE action='mute' AND target_id=?", (BAD,))
    assert mlog and "1일" in mlog["detail"], mlog   # 1일(1440분) 뮤트인지 (무기한 아님)
    # 신고자에게 결과 1:1
    assert any(c[0] == "send_message" and c[1] == REP and "처리됐어요" in c[2] for c in bot.calls), bot.calls


@test
async def admin_ban_button_bans():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:ban:{no}"), ["ban", str(no)])
    assert bot.member_status.get((CHAT, BAD)) in ("kicked", "left"), bot.member_status
    assert (await report.get_case(db, no))["status"] == "acted"


@test
async def dismiss_closes_without_sanction():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "오해")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:dismiss:{no}"), ["dismiss", str(no)])
    case = await report.get_case(db, no)
    assert case["status"] == "closed" and case["action"] == "반려", case
    assert getattr(bot, "member_status", {}).get((CHAT, BAD)) is None   # 제재 안 함


@test
async def non_admin_cannot_act():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사유")
    q = query(REP, f"rpc:ban:{no}")   # 일반 멤버가 조치 시도
    await report.on_case(svc, bot, q, ["ban", str(no)])
    assert any("권한" in (a[0] or "") for a in q.answers), q.answers
    assert (await report.get_case(db, no))["status"] == "open"   # 안 바뀜


@test
async def already_handled_is_idempotent():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사유")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:ban:{no}"), ["ban", str(no)])
    q2 = query(ADMIN, f"rpc:mute:{no}")
    await report.on_case(svc, bot, q2, ["mute", str(no)])   # 이미 처리됨
    assert any("이미 처리" in (a[0] or "") for a in q2.answers), q2.answers


@test
async def review_marks_reviewing():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사유")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:rev:{no}"), ["rev", str(no)])
    assert (await report.get_case(db, no))["status"] == "reviewing"


# ── 수배(fedban) 짝 ───────────────────────────────────────
@test
async def fed_escalation_adds_to_wanted_list():
    db, svc, bot = await setup()   # billing None → paid_features True
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "코인 사기")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:fed:{no}"), ["fed", str(no)])
    assert await fedban.lookup(db, BAD), "수배 명단에 안 올라감"
    assert "수배" in ((await report.get_case(db, no))["action"] or "")


@test
async def fed_needs_paid_room():
    db, svc, bot = await setup()

    async def _false(_):
        return False
    svc.paid_features = _false
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기")
    q = query(ADMIN, f"rpc:fed:{no}")
    await report.on_case(svc, bot, q, ["fed", str(no)])
    assert not await fedban.lookup(db, BAD)
    assert any("이용 기간" in (a[0] or "") for a in q.answers), q.answers


# ── 명령 (.신고) 대상 찾기: 답글·@아이디·고유번호(ID) ──────
async def do_cmd(svc, bot, actor, role, text, reply_target=None):
    user = fake_user(actor, "신고자")
    reply = FakeMsg(CHAT, fake_user(reply_target, "나쁜놈"), "나쁜 글") if reply_target else None
    parsed = commands.parse(text, bot.username)
    msg = FakeMsg(CHAT, user, text, reply_to=reply)
    await commands.dispatch(CmdCtx(svc, bot, msg, CHAT, user, role, parsed[1], parsed[2]), parsed[0])
    return msg


@test
async def command_report_by_reply():
    db, svc, bot = await setup()
    msg = await do_cmd(svc, bot, REP, Role.MEMBER, ".신고 코인 사기", reply_target=BAD)
    assert msg.deleted, "신고 명령은 비공개로 지워져야 함"
    case = await db._one("SELECT * FROM report_cases WHERE target_id=?", (BAD,))
    assert case and case["reason"] == "코인 사기", case
    assert any(c[0] == "send_message" and "접수" in c[2] for c in bot.calls), bot.calls   # 잠깐 안내


@test
async def command_report_by_id_and_username():
    db, svc, bot = await setup()
    await db.upsert_user(fake_user(7777, "외부인", username="scammer7"))
    # 고유번호(ID) — 방 멤버 아님
    await do_cmd(svc, bot, REP, Role.MEMBER, ".신고 7777 사기")
    assert await db._one("SELECT 1 FROM report_cases WHERE target_id=7777")
    # @아이디
    report.REPORTER_GAP = 0
    await do_cmd(svc, bot, REP2, Role.MEMBER, ".신고 @scammer7 또 사기")
    rows = await db._all("SELECT no FROM report_cases WHERE target_id=7777")
    assert len(rows) == 1, "같은 대상 = 같은 접수번호로 묶여야"   # dedup


@test
async def command_report_needs_reason():
    db, svc, bot = await setup()
    msg = await do_cmd(svc, bot, REP, Role.MEMBER, ".신고", reply_target=BAD)
    assert any("사유" in r for r in msg.replies), msg.replies
    assert not await db._one("SELECT 1 FROM report_cases WHERE target_id=?", (BAD,))


@test
async def report_disabled_blocks():
    db, svc, bot = await setup()
    await db.set_setting(CHAT, "report_enabled", False)
    msg = await do_cmd(svc, bot, REP, Role.MEMBER, ".신고 사기", reply_target=BAD)
    assert any("꺼져" in r for r in msg.replies), msg.replies
    assert not await db._one("SELECT 1 FROM report_cases WHERE target_id=?", (BAD,))


# ── 목록 · AI 도구 ────────────────────────────────────────
@test
async def list_card_shows_open_cases():
    db, svc, bot = await setup()
    no, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기 신고 내용")
    text, kb = await report.list_card(svc, CHAT, 0, ADMIN, all_=False)
    assert text and f"#{no}" in text and "나쁜놈" in text, text
    # 처리하면 미처리 목록에서 빠짐
    await report.on_case(svc, bot, query(ADMIN, f"rpc:ban:{no}"), ["ban", str(no)])
    text2, _ = await report.list_card(svc, CHAT, 0, ADMIN, all_=False)
    assert text2 is None, "처리된 건은 미처리 목록에서 빠져야"
    text3, _ = await report.list_card(svc, CHAT, 0, ADMIN, all_=True)
    assert text3 and f"#{no}" in text3, "전체 목록엔 남아야"


@test
async def ai_tool_report_member_creates():
    db, svc, bot = await setup()
    ctx = SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(REP, "신고자"),
                          name_notes=[], request_msg=None)
    out = await P.t_report_member(ctx, {"name": "나쁜놈", "reason": "코인 사기"})
    assert "접수" in out, out
    assert await db._one("SELECT 1 FROM report_cases WHERE target_id=?", (BAD,))


# ── @관리자 그룹 훅 (나쁜 글에 답장 + @관리자) ──────────────
@test
def trigger_matches_at_admin_only():
    for t in ("@관리자", "@admin", "이 사람 @관리자 신고해요", "@ADMIN 봐주세요"):
        assert report.TRIGGER.search(t), t
    for t in ("관리자님 고마워요", "그냥 잡담", ".신고", "신고요", "이거 신고"):   # 바레 신고는 이제 .신고 명령 몫
        assert not report.TRIGGER.search(t), t


def hook_msg(reporter=REP, bad=BAD, text="@관리자 이 사람 신고", bad_text="사기 치지마"):
    target = FakeMsg(CHAT, fake_user(bad, "나쁜놈"), bad_text, message_id=50)
    return FakeMsg(CHAT, fake_user(reporter, "신고자"), text, message_id=90, reply_to=target)


@test
async def hook_at_admin_creates_case_and_reacts():
    db, svc, bot = await setup()
    await report.handle(svc, bot, hook_msg(), 0)
    case = await db._one("SELECT * FROM report_cases WHERE target_id=?", (BAD,))
    assert case and case["status"] == "open", case
    assert any(c[0] == "send_message" and c[1] == ADMIN and "신고" in c[2] for c in bot.calls), bot.calls
    assert any(c[0] == "reaction" for c in bot.calls), "신고자 글에 👀 반응"


@test
async def hook_off_room_does_nothing():
    db, svc, bot = await setup()
    await db.set_setting(CHAT, "report_enabled", False)
    await report.handle(svc, bot, hook_msg(), 0)
    assert not await db._one("SELECT 1 FROM report_cases")


@test
async def hook_ignores_non_reply_self_bot_and_casual():
    db, svc, bot = await setup()
    await report.handle(svc, bot, FakeMsg(CHAT, fake_user(REP, "신고자"), "@관리자", message_id=91), 0)  # 답장 아님
    await report.handle(svc, bot, hook_msg(text="ㅋㅋ 관리자님 안녕"), 0)                                 # @관리자 아님
    await report.handle(svc, bot, hook_msg(reporter=BAD, bad=BAD), 0)                                   # 본인 글 신고
    assert not await db._one("SELECT 1 FROM report_cases")


@test
async def ai_tool_report_cases_needs_admin():
    db, svc, bot = await setup()
    await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기")
    ctx_m = SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(REP, "신고자"), name_notes=[])
    assert "권한" in await P.t_report_cases(ctx_m, {})
    ctx_a = SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(ADMIN, "문주"), name_notes=[])
    out = await P.t_report_cases(ctx_a, {})
    assert "나쁜놈" in out or str(BAD) in out, out


@test
async def list_show_all_includes_handled_cases():
    # 📚 전체 보기 콜백(rpl:p:방:0:요청자:1)이 처리된(조치/반려) 신고도 보여줘야 함.
    # off-by-one(parts[5]/len>=6)이면 all_ 이 영영 False → 전체보기가 미처리만 또 그려 먹통.
    db, svc, bot = await setup()
    BAD2 = 7001
    await db.upsert_user(fake_user(BAD2, "둘째나쁜놈"))
    await add_member(db, CHAT, fake_user(BAD2, "둘째나쁜놈"))
    no1, _ = await report.create(svc, bot, CHAT, BAD, "나쁜놈", REP, "신고자", "사기하나")
    await report.on_case(svc, bot, query(ADMIN, f"rpc:ban:{no1}"), ["ban", str(no1)])          # → acted
    no2, _ = await report.create(svc, bot, CHAT, BAD2, "둘째나쁜놈", REP2, "신고자2", "사기둘")   # open
    q = query(ADMIN)
    await report.on_list(svc, bot, q, ["p", str(CHAT), "0", str(ADMIN), "1"])   # 전체(all=1)
    shown = " ".join(q.edits)
    assert f"#{no1}" in shown and f"#{no2}" in shown and "전체" in shown, ("전체보기가 처리된 신고도 보여야", shown)
    q2 = query(ADMIN)
    await report.on_list(svc, bot, q2, ["p", str(CHAT), "0", str(ADMIN), "0"])  # 미처리만(all=0)
    shown2 = " ".join(q2.edits)
    assert f"#{no1}" not in shown2 and f"#{no2}" in shown2, ("미처리만은 처리된 건 숨김", shown2)


if __name__ == "__main__":
    run_all()
