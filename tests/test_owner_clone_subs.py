"""🏷 본체 오너 메뉴 ↔ 클론봇 방 이용 기간: python tests/test_owner_clone_subs.py

실제 사례 (2026-12): 본체 👑 오너 메뉴에서 뉴월드·띵벳 아지트·김나요 잡담방·BENI 에 30일씩 줬는데 본체 DB 에만 들어가서
클론봇(그 방을 실제로 맡은 봇)은 '기간 끝남'으로 봤다. 반대로 클론봇에서 직접 준 기간은 본체 목록에 안 보였다.
"""
import sqlite3
import tempfile
import time
from pathlib import Path

import harness
from fakes import runner
from harness import CHAT, OWNER, make_world, press

from sodam import clonesubs

test, run_all = runner()
DAY = 86400

CLONE_SCHEMA = """
CREATE TABLE chats (chat_id INTEGER PRIMARY KEY, title TEXT, settings TEXT);
CREATE TABLE subscriptions (chat_id INTEGER PRIMARY KEY, trial_until INTEGER, paid_until INTEGER,
                            added_by INTEGER, updated_at INTEGER NOT NULL);
CREATE TABLE mod_log (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, actor_id INTEGER,
                      target_id INTEGER, action TEXT NOT NULL, detail TEXT, ts INTEGER NOT NULL);
"""


def make_clone(root: Path, slug: str, chat_id: int, paid_until: int | None, env: bool = True) -> Path:
    (root / slug).mkdir(parents=True, exist_ok=True)
    if env:
        (root / f"{slug}.env").write_text("TELEGRAM_BOT_TOKEN=\n")
    dbp = root / slug / "sodam.db"
    cn = sqlite3.connect(dbp)
    cn.executescript(CLONE_SCHEMA)
    cn.execute("INSERT INTO chats(chat_id, title) VALUES(?, ?)", (chat_id, "클론방"))
    if paid_until is not None:
        cn.execute("INSERT INTO subscriptions(chat_id, paid_until, updated_at) VALUES(?,?,?)",
                   (chat_id, paid_until, int(time.time())))
    cn.commit()
    cn.close()
    return dbp


def clone_paid(dbp: Path, chat_id: int) -> int | None:
    cn = sqlite3.connect(dbp)
    try:
        r = cn.execute("SELECT paid_until FROM subscriptions WHERE chat_id=?", (chat_id,)).fetchone()
        return r[0] if r else None
    finally:
        cn.close()


def buttons(kb):
    return [b for row in getattr(kb, "inline_keyboard", ()) for b in row] if kb else []


async def world(root: Path):
    clonesubs.ROOT = root
    clonesubs.clear()
    return await make_world()


def done():
    clonesubs.ROOT = None
    clonesubs.clear()


@test
async def owner_grant_on_clone_room_goes_into_clone_db():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        now = int(time.time())
        clone_before = now + 5 * DAY   # 클론은 5일 남음 (본체 시드는 30일)
        dbp = make_clone(root, "testclonebot", CHAT, clone_before)
        try:
            db, svc, bot = await world(root)
            q = await press(svc, bot, OWNER, f"m:og:{CHAT}:30:0")
            tok = next(b for b in buttons(q.edits[-1][1]) if "30일 부여" in b.text).callback_data
            await press(svc, bot, OWNER, tok)
            got = clone_paid(dbp, CHAT)
            assert got == clone_before + 30 * DAY, (got, clone_before)   # 클론 DB 기준으로 이어 붙음
            assert (await db.get_subscription(CHAT))["paid_until"] == got   # 본체 값도 같게
            cn = sqlite3.connect(dbp)
            log = cn.execute("SELECT action, actor_id, detail FROM mod_log").fetchall()
            cn.close()
            assert log and log[-1][0] == "sub_grant" and log[-1][1] == OWNER and "30일" in log[-1][2]
            assert any(c[0] == "send_message" and "[기간 부여]" in c[2] and "testclonebot" in c[2] for c in bot.calls)
        finally:
            done()


@test
async def clone_granted_period_shows_in_main_owner_menu():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        far = int(time.time()) + 200 * DAY   # 클론봇에서 직접 준 기간 (본체엔 없음)
        make_clone(root, "testclonebot", CHAT, far)
        try:
            db, svc, bot = await world(root)
            q = await press(svc, bot, OWNER, f"m:oc:{CHAT}:0")
            text = q.edits[-1][0]
            assert "testclonebot" in text, text
            assert time.strftime("%Y-%m-%d", time.localtime(far))[:7] in text or "클론봇" in text
            r = await harness_room(svc, CHAT)
            assert r["paid_until"] == far and r["clone"] == "testclonebot"
            q = await press(svc, bot, OWNER, "m:ol:0")
            assert "🏷 @testclonebot" in q.edits[-1][0]
        finally:
            done()


async def harness_room(svc, cid):
    from types import SimpleNamespace
    from sodam.panels import owner
    return await owner.room(SimpleNamespace(svc=svc), cid)


@test
async def deleted_clone_without_env_is_ignored():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        now = int(time.time())
        dbp = make_clone(root, "oldclonebot", CHAT, now + 3 * DAY, env=False)   # 지운 클론의 옛 DB
        try:
            db, svc, bot = await world(root)
            before = (await db.get_subscription(CHAT))["paid_until"]
            q = await press(svc, bot, OWNER, f"m:og:{CHAT}:7:0")
            tok = next(b for b in buttons(q.edits[-1][1]) if "7일 부여" in b.text).callback_data
            await press(svc, bot, OWNER, tok)
            assert clone_paid(dbp, CHAT) == now + 3 * DAY   # 옛 DB 는 안 건드림
            assert (await db.get_subscription(CHAT))["paid_until"] == before + 7 * DAY   # 본체는 예전처럼
        finally:
            done()


@test
async def clone_bot_itself_does_not_look_at_other_clones():
    with tempfile.TemporaryDirectory() as tmp:
        me = Path(tmp) / "clones" / "a"
        make_clone(me / "clones", "otherbot", CHAT, int(time.time()) + DAY)   # 그 폴더 옆에 남의 클론이 있어도

        class Cfg:
            is_clone = True
            db_path = str(me / "sodam.db")
        clonesubs.ROOT = None
        clonesubs.clear()
        try:
            assert await clonesubs.mapping(Cfg()) == {}
            Cfg.is_clone = False   # 같은 자리에서 본체라면 보임 (시험이 빈 폴더만 보는 게 아님을 확인)
            clonesubs.clear()
            assert CHAT in await clonesubs.mapping(Cfg())
        finally:
            done()


if __name__ == "__main__":
    run_all()
