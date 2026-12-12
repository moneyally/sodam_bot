"""🔐 봇 초대 차단 (sodam/invitelock.py). 2026-12-12 오너 — 체험 농사 악용 방지.
python tests/run_all.py test_invitelock"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeBot, FakeJobQueue, fake_user, make_db, make_svc, runner  # noqa: E402

from sodam import handlers, invitelock  # noqa: E402
from sodam.commands import CmdCtx  # noqa: E402
from sodam.panels import invitelock as panel  # noqa: E402
from sodam.permissions import Role  # noqa: E402

test, run_all = runner()
BOSS = fake_user(1, "대표", "boss")        # 오너
ABUSER = fake_user(7647564988, "체험농사", "farmer")
GOOD = fake_user(555, "진짜대표", "real")
CHAT = -1001234567890       # 악용자가 새로 판 방
GOOD_CHAT = -1009999999999  # 멀쩡한 방


async def _env(**kw):
    db = await make_db()
    svc = await make_svc(db, admins={1}, owner_ids={1}, **kw)
    svc.perms.owner_ids = {BOSS.id}   # FakePerms.owners() 는 이 집합을 봄
    invitelock._USERS = invitelock._ROOMS = None   # 캐시 초기화 (테스트 간 오염 방지)
    bot = FakeBot()
    ctx = SimpleNamespace(bot=bot, job_queue=FakeJobQueue(), bot_data={"svc": svc, "chats": set()})
    return db, svc, bot, ctx


def _added(chat_id, adder, title="새 방"):
    def m(status):
        return SimpleNamespace(status=status, is_member=None, user=SimpleNamespace(id=999))
    return SimpleNamespace(my_chat_member=SimpleNamespace(
        chat=SimpleNamespace(id=chat_id, type="supergroup", title=title), from_user=adder,
        old_chat_member=m("left"), new_chat_member=m("member")))


def _cmd(svc, bot, user, args, reply_to=None):
    msg = SimpleNamespace(reply_to_message=reply_to,
                          reply_text=lambda t, **k: _rec(bot, t))
    return CmdCtx(svc=svc, bot=bot, msg=msg, chat_id=user.id, user=user,
                  role=Role.OWNER, args=args, argstr=" ".join(args))


async def _rec(bot, text):
    bot.calls.append(("reply", text))
    return SimpleNamespace(message_id=1)


@test
async def blocked_user_adding_bot_makes_it_leave_no_trial():
    db, svc, bot, ctx = await _env(trial_days=3)
    await invitelock.add(db, "user", ABUSER.id, by=BOSS.id)
    await handlers.on_my_chat_member(_added(CHAT, ABUSER), ctx)
    # 봇이 한 줄 남기고 나감
    assert any(c[0] == "leave_chat" and c[1] == CHAT for c in bot.calls), bot.calls
    assert any(c[0] == "send_message" and c[1] == CHAT and "나갈게요" in c[2] for c in bot.calls)
    # 차단되면 방 등록·체험 전에 빠져나감 (게이트가 ensure_chat 앞)
    assert CHAT not in ctx.bot_data["chats"], "차단되면 방 등록 안 됨"
    # 오너한테 알림
    assert any(c[0] == "send_message" and c[1] == BOSS.id and "봇 초대 차단" in c[2] for c in bot.calls)


@test
async def blocked_room_makes_bot_leave_even_if_adder_clean():
    db, svc, bot, ctx = await _env(trial_days=3)
    await invitelock.add(db, "room", CHAT, by=BOSS.id)   # 방 자체 차단
    await handlers.on_my_chat_member(_added(CHAT, GOOD), ctx)   # 깨끗한 사람이 넣어도
    assert any(c[0] == "leave_chat" and c[1] == CHAT for c in bot.calls), "방 차단이면 나가야"


@test
async def clean_add_starts_trial_normally():
    db, svc, bot, ctx = await _env(trial_days=3)
    await handlers.on_my_chat_member(_added(GOOD_CHAT, GOOD), ctx)
    assert not any(c[0] == "leave_chat" for c in bot.calls), "안 걸리면 안 나감"
    assert GOOD_CHAT in ctx.bot_data["chats"], "정상 입장이면 방 등록됨 (게이트 통과)"
    # [봇 초대] 알림에 원클릭 차단 버튼이 붙음
    rep = [c for c in bot.calls if c[0] == "send_message" and c[1] == BOSS.id and "봇 초대" in c[2]]
    assert rep, "오너에게 초대 보고"
    kb = rep[-1][3].get("reply_markup")
    datas = [b.callback_data for row in kb.inline_keyboard for b in row]
    assert f"iblk:bu:{GOOD.id}" in datas and f"iblk:br:{GOOD_CHAT}" in datas, datas


@test
async def owner_adding_is_never_blocked():
    db, svc, bot, ctx = await _env(trial_days=3)
    await invitelock.add(db, "room", CHAT, by=BOSS.id)   # 방이 차단돼 있어도
    await handlers.on_my_chat_member(_added(CHAT, BOSS), ctx)   # 오너가 넣으면
    assert not any(c[0] == "leave_chat" for c in bot.calls), "오너는 예외"


@test
async def classify_and_as_int_split_user_and_room():
    assert invitelock.as_int("-1001234567890") == -1001234567890
    assert invitelock.as_int("123456789") == 123456789
    assert invitelock.as_int("@abc") is None
    assert invitelock.classify(555) == "user"
    assert invitelock.classify(-1001234567890) == "room"


@test
async def command_block_and_unblock_by_id_and_room():
    db, svc, bot, ctx = await _env()
    await invitelock.c_block(_cmd(svc, bot, BOSS, ["7647564988"]))        # 사람
    await invitelock.c_block(_cmd(svc, bot, BOSS, ["-1001234567890"]))    # 방
    assert await invitelock.gate(db, 7647564988, -1) == "user"
    assert await invitelock.gate(db, -1, -1001234567890) == "room"
    await invitelock.c_unblock(_cmd(svc, bot, BOSS, ["7647564988"]))
    assert await invitelock.gate(db, 7647564988, -1) is None


@test
async def command_block_by_reply():
    db, svc, bot, ctx = await _env()
    reply = SimpleNamespace(from_user=SimpleNamespace(id=ABUSER.id, is_bot=False,
                            first_name="체험농사", last_name=None, username="farmer"))
    await invitelock.c_block(_cmd(svc, bot, BOSS, [], reply_to=reply))
    assert await invitelock.gate(db, ABUSER.id, -1) == "user"


@test
async def member_cannot_use_block_command():
    db, svc, bot, ctx = await _env()
    c = _cmd(svc, bot, GOOD, ["7647564988"])
    c.role = Role.ADMIN   # 관리자여도 오너 아니면 안 됨
    await invitelock.c_block(c)
    assert await invitelock.gate(db, 7647564988, -1) is None, "오너만 차단 가능"


@test
async def list_sends_rich_table_with_nav_and_close():
    db, svc, bot, ctx = await _env()
    for i in range(14):   # 2쪽 나오게 (PAGE_SIZE=10)
        await invitelock.add(db, "user", 1000 + i, by=BOSS.id)
    await invitelock.send_block_table(svc, bot, BOSS.id, 0)
    posts = [c for c in bot.calls if c[0] == "sendRichMessage"]
    assert posts, "네이티브 리치 표로 보냄"
    rm = posts[-1][1]["reply_markup"]
    datas = [b["callback_data"] for row in rm["inline_keyboard"] for b in row]
    assert "iblk:nav:1" in datas and "iblk:close" in datas, datas
    assert "iblk:nav:-1" not in str(datas), "첫 쪽엔 이전 없음"


@test
async def rich_table_falls_back_to_text_when_rejected():
    db, svc, bot, ctx = await _env()
    await invitelock.add(db, "user", 7647564988, by=BOSS.id)
    bot.post_fail = {"sendRichMessage"}   # 표가 거절되면
    await invitelock.send_block_table(svc, bot, BOSS.id, 0)
    assert any(c[0] == "send_message" and "봇 초대 차단 명단" in c[2] for c in bot.calls), "글자 폴백"


@test
async def one_click_block_button_owner_only():
    db, svc, bot, ctx = await _env()
    # 오너가 누르면 차단됨
    q = SimpleNamespace(from_user=SimpleNamespace(id=BOSS.id),
                        message=SimpleNamespace(chat_id=BOSS.id, delete=_noop,
                                                edit_reply_markup=_noop),
                        answer=_answer(bot), edit_message_reply_markup=_noop)
    await panel.on_cb(svc, bot, q, ["bu", str(ABUSER.id)])
    assert await invitelock.gate(db, ABUSER.id, -1) == "user"
    # 오너 아니면 거절
    q2 = SimpleNamespace(from_user=SimpleNamespace(id=GOOD.id),
                         message=SimpleNamespace(chat_id=GOOD.id, delete=_noop),
                         answer=_answer(bot))
    await panel.on_cb(svc, bot, q2, ["br", str(CHAT)])
    assert await invitelock.gate(db, -1, CHAT) is None, "오너 아니면 차단 못 함"


async def _noop(*a, **k):
    return True


def _answer(bot):
    async def ans(text="", **k):
        bot.calls.append(("answer", text))
    return ans


if __name__ == "__main__":
    run_all()
