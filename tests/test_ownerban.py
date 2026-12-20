"""⛔ 오너 밴 (sodam/ownerban.py · moderation._owner_lock_gate · handlers.on_chat_member). python tests/run_all.py ownerban

뮤테이션: ban_everywhere 가 방을 하나만 돌면 bans_in_every_room FAIL / on_status_change 다시 밴 빼면 admin_unban_* FAIL /
관문(_owner_lock_gate ownerban) 빼면 admin_cannot_unban_* FAIL / 입장 훅 빼면 join_* FAIL / 해제가 명단 안 빼면 off_* FAIL.
"""
from types import SimpleNamespace

from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner

import sodam.__main__  # noqa: F401
from sodam import commands, handlers, hooks, ownerban
from sodam.commands import CmdCtx
from sodam.moderation import OwnerLocked
from sodam.permissions import Role

test, run_all = runner()

ROOMS = (-1001000000001, -1001000000002, -1001000000003)
OWNER, ADMIN, BAD = 900, 901, 905
ownerban.GAP = 0


async def setup():
    db = await make_db()
    svc = await make_svc(db, admins={ADMIN})
    svc.perms.owner_ids = {OWNER}
    for i, cid in enumerate(ROOMS):
        await db.ensure_chat(cid, f"방{i}")
    await db.upsert_user(fake_user(BAD, "나쁜사람"))
    return db, svc, FakeBot()


async def run_cmd(svc, bot, text, chat=OWNER, actor=OWNER, role=Role.OWNER):
    user = fake_user(actor, "오너")
    parsed = commands.parse(text, bot.username)
    msg = FakeMsg(chat, user, text)
    await commands.dispatch(CmdCtx(svc, bot, msg, chat, user, role, parsed[1], parsed[2]), parsed[0])
    return msg


def bans(bot):
    return [c[1] for c in bot.calls if c[0] == "ban" and c[2] == BAD]


async def settle():
    import asyncio
    from sodam import persist
    while persist._BG:
        await asyncio.gather(*list(persist._BG))


def ctx_of(svc, bot):
    return SimpleNamespace(bot=bot, bot_data={"svc": svc, "joins": {}, "cas_seen": set(), "tasks": set(), "chats": set()})


async def status_change(svc, bot, chat, old, new, by):
    user = fake_user(BAD, "나쁜사람")
    m = lambda st: SimpleNamespace(status=st, user=user, can_send_messages=True,  # noqa: E731
                                   is_member=st in ("member", "restricted", "administrator", "creator"))
    upd = SimpleNamespace(chat_member=SimpleNamespace(chat=SimpleNamespace(id=chat, type="supergroup", title="방"),
                                                      old_chat_member=m(old), new_chat_member=m(new),
                                                      from_user=fake_user(by, "누군가")))
    await handlers.on_chat_member(upd, ctx_of(svc, bot))


@test
async def bans_in_every_room_and_logs_one_line_each():
    db, svc, bot = await setup()
    await run_cmd(svc, bot, f".오너밴 {BAD} 사기")
    await settle()
    assert await ownerban.is_banned(db, BAD)
    assert sorted(bans(bot)) == sorted(ROOMS), bans(bot)
    assert any(c[0] == "send_message" and c[1] == OWNER and "끝: 3개 방 밴" in c[2] for c in bot.calls), "결과 요약은 오너 1:1 로"
    for cid in ROOMS:
        rows = await db._all("SELECT action, detail FROM mod_log WHERE chat_id=? AND target_id=?", (cid, BAD))
        assert [r["action"] for r in rows] == ["ban"] and rows[0]["detail"] == "오너 밴 (사기)", rows
    assert not [c for c in bot.calls if c[0] == "send_message" and c[1] in ROOMS], "방에는 아무 글도 안 띄움"


@test
async def admin_unban_in_app_is_rebanned_and_owner_told():
    db, svc, bot = await setup()
    await ownerban.add(db, BAD, "사기", OWNER)
    await status_change(svc, bot, ROOMS[1], "kicked", "left", ADMIN)
    assert bans(bot) == [ROOMS[1]], bot.calls
    await status_change(svc, bot, ROOMS[1], "kicked", "left", ADMIN)   # 같은 풀림 두 번 와도 20초 안엔 한 번
    assert bans(bot) == [ROOMS[1]]


@test
async def join_is_banned_by_hook_and_member_status_too():
    db, svc, bot = await setup()
    await ownerban.add(db, BAD, "", OWNER)
    assert await hooks.member_joined(svc, bot, ROOMS[2], fake_user(BAD, "나쁜사람")) is True
    assert bans(bot) == [ROOMS[2]]
    db2, svc2, bot2 = await setup()
    await ownerban.add(db2, BAD, "", OWNER)
    await status_change(svc2, bot2, ROOMS[0], "left", "member", BAD)
    assert bans(bot2) == [ROOMS[0]]


@test
async def leaving_or_owner_unban_in_app_does_not_reban():
    db, svc, bot = await setup()
    await ownerban.add(db, BAD, "", OWNER)
    await status_change(svc, bot, ROOMS[0], "member", "left", BAD)      # 스스로 나감
    await status_change(svc, bot, ROOMS[0], "kicked", "left", OWNER)    # 오너가 직접 앱에서 풂
    assert bans(bot) == []


@test
async def admin_cannot_unban_through_sodam_owner_can():
    db, svc, bot = await setup()
    await ownerban.add(db, BAD, "", OWNER)
    try:
        await svc.mod.unban(bot, ROOMS[0], BAD, ADMIN)
        raise AssertionError("관리자가 풀면 안 됨")
    except OwnerLocked:
        pass
    await svc.mod.unban(bot, ROOMS[0], BAD, OWNER)


@test
async def off_removes_from_list_and_unbans_everywhere():
    db, svc, bot = await setup()
    await ownerban.add(db, BAD, "", OWNER)
    await run_cmd(svc, bot, f".오너밴해제 {BAD}")
    await settle()
    assert not await ownerban.is_banned(db, BAD)
    assert sorted(c[1] for c in bot.calls if c[0] == "unban" and c[2] == BAD) == sorted(ROOMS)
    await status_change(svc, bot, ROOMS[0], "left", "member", BAD)
    assert bans(bot) == [], "해제 뒤엔 다시 들어와도 밴 안 함"


@test
async def member_cannot_use_and_owners_cannot_be_targeted():
    db, svc, bot = await setup()
    await run_cmd(svc, bot, f".오너밴 {BAD}", actor=ADMIN, role=Role.ADMIN)
    assert not await ownerban.is_banned(db, BAD)
    await db.upsert_user(fake_user(OWNER, "오너"))
    await run_cmd(svc, bot, f".오너밴 {OWNER}")
    assert not await ownerban.is_banned(db, OWNER)


@test
async def group_command_is_deleted_and_answer_goes_to_owner_dm():
    db, svc, bot = await setup()
    msg = await run_cmd(svc, bot, f".오너밴목록", chat=ROOMS[0])
    assert msg.replies == [], "그룹방에 답 안 남김"
    assert getattr(msg, "deleted", True)


# ── 오너 버튼 화면 ─────────────────────────────────────────
@test
async def owner_button_adds_and_removes():
    from harness import press
    db, svc, bot = await setup()
    q = await press(svc, bot, OWNER, "m:obn")
    assert q.edits and "오너 밴" in q.edits[0][0], (q.answers, q.edits)
    await press(svc, bot, OWNER, "m:obna")
    from sodam import menu
    ok = await menu.handle_input(svc, bot, FakeMsg(OWNER, fake_user(OWNER, "오너"), f"{BAD} 사기꾼"))
    assert ok
    await settle()
    assert await ownerban.is_banned(db, BAD) and sorted(bans(bot)) == sorted(ROOMS)
    await press(svc, bot, OWNER, f"m:obnx:{BAD}")
    await settle()
    assert not await ownerban.is_banned(db, BAD)


@test
async def non_owner_cannot_open_or_add():
    from harness import press
    db, svc, bot = await setup()
    await press(svc, bot, ADMIN, "m:obna")
    from sodam import menu
    await menu.handle_input(svc, bot, FakeMsg(ADMIN, fake_user(ADMIN, "관리자"), f"{BAD}"))
    await press(svc, bot, ADMIN, f"m:obnx:{BAD}")
    assert not await ownerban.is_banned(db, BAD) and bans(bot) == []


# ── 클론봇: 본체 명단 따라가기 ─────────────────────────────
@test
async def clone_follows_main_list():
    import sqlite3, tempfile
    from pathlib import Path
    root = Path(tempfile.mkdtemp())
    main = root / "sodam.db"
    con = sqlite3.connect(main)
    con.execute("CREATE TABLE owner_bans (user_id INTEGER PRIMARY KEY, reason TEXT, by_id INTEGER, ts INTEGER)")
    con.execute("INSERT INTO owner_bans VALUES (?, '사기', ?, 0)", (BAD, OWNER))
    con.commit()
    (root / "clones" / "c1").mkdir(parents=True)
    db, svc, bot = await setup()
    db.path = str(root / "clones" / "c1" / "sodam.db")
    ownerban._MAIN_AT = 0
    assert await ownerban.is_banned(db, BAD), "클론은 본체 명단도 봄"
    try:
        await svc.mod.unban(bot, ROOMS[0], BAD, ADMIN)
        raise AssertionError("클론 관리자도 못 풂")
    except OwnerLocked:
        pass
    await ownerban.tick(svc, bot)
    assert sorted(bans(bot)) == sorted(ROOMS), "클론 방 전부 밴"
    await ownerban.tick(svc, bot)
    assert len(bans(bot)) == len(ROOMS), "한 번만"
    con.execute("DELETE FROM owner_bans"); con.commit(); con.close()
    ownerban._MAIN_AT = 0
    await ownerban.tick(svc, bot)
    assert sorted(c[1] for c in bot.calls if c[0] == "unban" and c[2] == BAD) == sorted(ROOMS), "본체에서 빼면 클론도 풂"
    ownerban._MAIN, ownerban._MAIN_AT = {}, 0


@test
async def main_bot_tick_does_nothing():
    db, svc, bot = await setup()
    await ownerban.tick(svc, bot)
    assert bans(bot) == []


if __name__ == "__main__":
    run_all()
