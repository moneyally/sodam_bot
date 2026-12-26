"""🧹 그룹 메시지 청소 (sodam/roomclean.py · panels/roomclean.py): 가짜 방(글 번호 → 글)에서 진짜로 무엇이 남는지 본다."""
import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from fakes import FakeBot, fake_user, make_db, make_svc, runner
from telegram.error import BadRequest
from telethon.errors import MessageDeleteForbiddenError
from telethon.tl import types as T

from sodam import cards, handlers, menu, mtproto, roomclean, tools  # noqa: F401  (handlers: 명령 등록)
from sodam.menu import PanelCtx
from sodam.panels import roomclean as P
from sodam.permissions import Role

test, run_all = runner()
CHAT = -1001234567890
BOSS, MEMBER, MOD = 1, 50, 60
DAY = 86400


async def _nosleep(_s):
    pass
roomclean._sleep = _nosleep


class Room:
    """텔레그램 방: 번호 → {ts, by, pinned, service}. 직접 연결·Bot API 둘 다 이걸 지운다."""
    def __init__(self, old_ok=True):
        self.posts, self.old_ok, self.locked = {}, old_ok, set()

    def add(self, mid, age=60, by=MEMBER, pinned=False, action=None):
        self.posts[mid] = SimpleNamespace(ts=int(time.time()) - age, by=by, pinned=pinned, action=action)
        return self


class Client:
    """Telethon 흉내: channels.getMessages / deleteMessages."""
    def __init__(self, room):
        self.room, self.dels, self.boom = room, [], None

    def is_connected(self):
        return True

    async def get_input_entity(self, peer):
        assert isinstance(peer, T.PeerChannel) and peer.channel_id == 1234567890
        return peer

    async def __call__(self, req):
        name = type(req).__name__
        if self.boom:
            e, self.boom = self.boom, None
            raise e
        if name == "GetMessagesRequest":
            out = []
            for i in req.id:
                p = self.room.posts.get(i.id)
                if p is None:
                    out.append(T.MessageEmpty(id=i.id, peer_id=None))
                    continue
                who = T.PeerUser(p.by) if p.by and p.by > 0 else (T.PeerChannel(-p.by) if p.by else None)
                out.append(SimpleNamespace(id=i.id, date=datetime.fromtimestamp(p.ts, timezone.utc), pinned=p.pinned,
                                           from_id=who, action=p.action))
            return SimpleNamespace(messages=out)
        assert name == "DeleteMessagesRequest", name
        self.dels.append(list(req.id))
        if set(req.id) & self.room.locked:
            raise MessageDeleteForbiddenError(req)
        n = 0
        for i in req.id:
            p = self.room.posts.get(i)
            if p and (self.room.old_ok or time.time() - p.ts < 2 * DAY):
                del self.room.posts[i]
                n += 1
        return SimpleNamespace(pts_count=n)


class Bot(FakeBot):
    def __init__(self, room, **kw):
        super().__init__(**kw)
        self.room, self._next_id = room, max(room.posts, default=0)

    async def send_message(self, chat_id, text, **kw):
        m = await super().send_message(chat_id, text, **kw)
        if chat_id == CHAT:
            self.room.add(m.message_id, 0, by=self.id)
        return m

    async def delete_messages(self, chat_id, ids):
        await super().delete_messages(chat_id, ids)
        for i in ids:                                  # Bot API: 이틀 지난 글이 하나라도 있으면 통째로 거절
            p = self.room.posts.get(i)
            if p and time.time() - p.ts >= 2 * DAY:
                raise BadRequest("Message can't be deleted")
        for i in ids:
            self.room.posts.pop(i, None)


async def world(room, direct=True, floor=0, admins=(BOSS,), **cfg):
    roomclean.RUNNING.clear()
    roomclean._LENT.clear()
    db = await make_db()
    svc = await make_svc(db, admins=set(admins))
    await db.ensure_chat(CHAT, "방")
    client = Client(room)
    if direct:
        mt = mtproto.MTProto(svc.cfg, db)
        mt.bot.configured, mt.bot.client = True, client
        svc.mtproto = mt
    if floor or cfg:
        await roomclean.save(db, CHAT, **({"floor": floor} if floor else {}), **cfg)
    return svc, Bot(room), client


mtproto.MIN_GAP = 0


async def wait(cid=CHAT):
    for _ in range(400):
        t = roomclean.RUNNING.get(cid)
        if t is None and cid not in roomclean.RUNNING:
            return
        await asyncio.sleep(0.005)
    raise AssertionError("청소가 안 끝남")


async def clean(svc, bot, **kw):
    why = await roomclean.start(svc, bot, CHAT, BOSS, **kw)
    assert why is None, why
    await wait()
    return await roomclean.get(svc.db, CHAT)


def left(room, bot):
    """소담의 끝난 글을 뺀 나머지."""
    return sorted(i for i, p in room.posts.items() if p.by != bot.id)


# ── 무엇을 지우나 ─────────────────────────────────────────
@test
async def empties_room_but_keeps_pinned():
    room = Room()
    for i in range(1, 251):
        room.add(i, pinned=i in (30, 200))
    svc, bot, _ = await world(room)
    cfg = await clean(svc, bot)
    assert left(room, bot) == [30, 200], left(room, bot)[:9]
    assert cfg["result"]["deleted"] == 248 and cfg["result"]["exact"] and cfg["floor"] == 250
    assert "248개" in bot.named("edit_text")[-1][2]


@test
async def can_delete_pinned_too_when_told():
    room = Room().add(1, pinned=True).add(2)
    svc, bot, _ = await world(room, keep_pin=0)
    await clean(svc, bot)
    assert left(room, bot) == []


@test
async def keeps_admin_and_channel_posts_when_told():
    room = Room().add(1, by=BOSS).add(2, by=MEMBER).add(3, by=None).add(4, by=-777).add(5, by=999)   # 999 = 소담
    svc, bot, _ = await world(room, admins=(BOSS, 999), keep_admin=1)
    await clean(svc, bot)
    assert left(room, bot) == [1, 3, 4] and 5 not in room.posts, room.posts.keys()


@test
async def keeps_recent_and_picks_them_up_next_time():
    room = Room().add(1, 7200).add(2, 3600).add(3, 60).add(4, 30)
    svc, bot, _ = await world(room, keep_min=10)
    cfg = await clean(svc, bot)
    assert left(room, bot) == [3, 4] and cfg["floor"] == 2, cfg["floor"]
    room.posts[3].ts -= 3600
    room.posts[4].ts -= 3600
    await clean(svc, bot)
    assert left(room, bot) == []


@test
async def never_deletes_live_captcha_and_subscribe_cards():
    room = Room()
    for i in range(1, 6):
        room.add(i)
    svc, bot, _ = await world(room)
    await svc.db.add_captcha(CHAT, 70, 2, 1, int(time.time()) + 300)
    await svc.db._write("INSERT INTO subgate_blocked(chat_id, user_id, ts) VALUES(?,?,?)", (CHAT, 71, 1))
    await svc.db.set_state(CHAT, "subgate_msg:71", 4)
    await clean(svc, bot)
    assert left(room, bot) == [2, 4]


@test
async def first_time_stops_at_two_days_unless_everything():
    room = Room()
    for i in range(1, 301):
        room.add(i, age=(310 - i) * 3600 + 1800)       # 1시간에 한 글, 48시간 안 = 263~300
    svc, bot, client = await world(room)
    await clean(svc, bot)
    keep = left(room, bot)
    assert keep and keep[-1] == 262 and keep[0] == 1, (keep[0], keep[-1])
    await clean(svc, bot, everything=True)
    assert left(room, bot) == [], ("옛날 글까지", left(room, bot)[:3], left(room, bot)[-3:], (await roomclean.get(svc.db, CHAT))["result"])


@test
async def next_time_only_looks_above_last_cleaning():
    room = Room()
    for i in range(1, 1001):
        room.add(i, age=10 * DAY)
    for i in range(1001, 1011):
        room.add(i)
    svc, bot, client = await world(room, floor=1000)
    await clean(svc, bot)
    assert left(room, bot) == list(range(1, 1001)) and len(client.dels) == 1


@test
async def undeletable_post_does_not_block_its_neighbours():
    room = Room()
    for i in range(1, 101):
        room.add(i)
    room.locked = {37}
    svc, bot, _ = await world(room)
    cfg = await clean(svc, bot)
    assert left(room, bot) == [37] and cfg["result"]["left"] == 1


@test
async def topic_creation_is_left_alone():
    room = Room().add(1, action=T.MessageActionTopicCreate(title="t", icon_color=0)).add(2)
    svc, bot, client = await world(room)
    await clean(svc, bot)
    assert left(room, bot) == [1] and client.dels == [[2]]


@test
async def says_so_when_telegram_refuses_old_posts():
    room = Room(old_ok=False)
    for i in range(1, 501):
        room.add(i, age=60 if i > 450 else 5 * DAY)
    svc, bot, client = await world(room)
    cfg = await clean(svc, bot, everything=True)
    assert len(left(room, bot)) == 450 and cfg["result"]["old"], cfg["result"]
    assert "이틀 지난 글" in roomclean.result_line(cfg["result"])
    assert len(client.dels) <= 3, "안 지워지는 옛날 글을 끝까지 두드리지 않는다"


# ── 직접 연결이 없을 때 (Bot API) ─────────────────────────
@test
async def falls_back_to_bot_api():
    room = Room()
    for i in range(1, 251):
        room.add(i, age=60 if i > 120 else 5 * DAY)
    svc, bot, _ = await world(room, direct=False)
    bot.get_chat = lambda cid: _pin(200)
    cfg = await clean(svc, bot, everything=True)
    rest = left(room, bot)
    assert 200 in rest and not [i for i in rest if i > 120 and i != 200], rest[-5:]
    assert not cfg["result"]["exact"] and cfg["result"]["old"]
    assert "개" not in bot.named("edit_text")[-1][2].split("\n")[0], "모르는 개수를 지어내지 않는다"


async def _pin(mid):
    return SimpleNamespace(pinned_message=SimpleNamespace(message_id=mid))


@test
async def direct_failure_falls_back_too():
    room = Room().add(1).add(2)
    svc, bot, client = await world(room)

    async def broken(req):
        raise RuntimeError("CHAT_ADMIN_REQUIRED")
    client.__class__ = type("Broken", (Client,), {"__call__": lambda self, req: broken(req)})
    await clean(svc, bot)
    assert left(room, bot) == [] and bot.named("delete_many")


@test
async def clone_borrows_main_connection_and_gives_it_back():
    import tempfile
    from pathlib import Path
    root = Path(tempfile.mkdtemp())
    (root / "data/clones/abc").mkdir(parents=True)
    (root / "data/sodam.db").write_bytes(b"")
    (root / ".env").write_text("MTPROTO_API_ID=77\nMTPROTO_API_HASH=hh\nTELEGRAM_BOT_TOKEN=main:tok\n")
    room = Room().add(1).add(2)
    svc, bot, client = await world(room, direct=False)
    svc.cfg = __import__("dataclasses").replace(svc.cfg, db_path=str(root / "data/clones/abc/sodam.db"),
                                                 telegram_token="999:clone")
    seen = {}

    async def start_bot(self):
        seen["id"], seen["token"] = self.cfg.mtproto_api_id, self.cfg.telegram_token
        self.bot.client = client

    async def stop(self):
        seen["stopped"] = True
    old = mtproto.MTProto._start_bot, mtproto.MTProto.stop
    mtproto.MTProto._start_bot, mtproto.MTProto.stop = start_bot, stop
    try:
        cfg = await clean(svc, bot)
    finally:
        mtproto.MTProto._start_bot, mtproto.MTProto.stop = old
    assert cfg["result"]["exact"] and left(room, bot) == []
    assert seen == {"id": 77, "token": "999:clone", "stopped": True}, seen


# ── 시각 · 재시작 · 권한 ───────────────────────────────────
def at(svc, hh, mm=0):
    return int(datetime.now(svc.cfg.tz).replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp())


class Clock:
    """roomclean 이 보는 지금."""
    def __init__(self, ts):
        self.ts = ts

    def __enter__(self):
        self.old = roomclean.time
        roomclean.time = SimpleNamespace(time=lambda: self.ts)
        return self

    def __exit__(self, *a):
        roomclean.time = self.old


@test
async def runs_at_the_set_time_once_with_warning():
    room = Room().add(1).add(2)
    svc, bot, _ = await world(room)
    six = at(svc, 6)
    await roomclean.save(svc.db, CHAT, enabled=1, created_by=BOSS, whens=[["daily", "06:00", None, six - DAY]])
    with Clock(six - 200) as c:
        await roomclean.tick(svc, bot)
        await roomclean.tick(svc, bot)
        assert len(bot.named("send_message")) == 1 and "5분 뒤" in bot.named("send_message")[0][2], "예고는 한 번"
        assert left(room, bot) == [1, 2]
        c.ts = six + 10
        await roomclean.tick(svc, bot)
        await wait()
        assert left(room, bot) == []
        bot._next_id += 1
        new = bot._next_id
        room.add(new)
        c.ts = six + 40
        await roomclean.tick(svc, bot)
        await wait()
        assert left(room, bot) == [new], "같은 시각에 두 번 비우지 않는다"


@test
async def turning_on_just_after_the_time_does_not_wipe():
    room = Room().add(1)
    svc, bot, _ = await world(room)
    six = at(svc, 6)
    with Clock(six + 60):
        await roomclean.add_when(svc.db, CHAT, ["daily", "06:00", None])
        await roomclean.turn_on(svc.db, CHAT, BOSS)
        await roomclean.tick(svc, bot)
        await wait()
    assert left(room, bot) == [1]


@test
async def turns_itself_off_when_the_admin_lost_the_right():
    room = Room().add(1)
    svc, bot, _ = await world(room, admins=())
    six = at(svc, 6)
    await roomclean.save(svc.db, CHAT, enabled=1, created_by=BOSS, whens=[["daily", "06:00", None, 0]])
    with Clock(six + 10):
        await roomclean.tick(svc, bot)
        await wait()
    cfg = await roomclean.get(svc.db, CHAT)
    assert not cfg["enabled"] and left(room, bot) == [1]
    assert [c for c in bot.named("send_message") if c[1] == BOSS]


@test
async def tells_admin_when_bot_has_no_right_and_never_touches_basic_groups():
    room = Room().add(1)
    svc, bot, _ = await world(room)
    bot.can_moderate = False
    assert await roomclean.start(svc, bot, CHAT, BOSS) == roomclean.NO_RIGHT
    bot.can_moderate = True
    assert await roomclean.start(svc, bot, -4567, BOSS) == roomclean.NOT_SUPER
    assert left(room, bot) == [1] and not bot.named("send_message")


@test
async def restart_continues_where_it_was():
    room = Room()
    for i in range(1, 251):
        room.add(i)
    svc, bot, client = await world(room)
    n = 0
    real = roomclean._sweep_direct

    async def dies(*a):
        nonlocal n
        n += 1
        if n == 2:
            raise asyncio.CancelledError                    # 재시작으로 끊김
        return await real(*a)
    roomclean._sweep_direct = dies
    try:
        assert await roomclean.start(svc, bot, CHAT, BOSS) is None
        await wait()
    finally:
        roomclean._sweep_direct = real
    j = await roomclean.job(svc.db, CHAT)
    assert j and j["cur"] == 150 and j["deleted"] == 100
    await roomclean.tick(svc, bot)
    await wait()
    cfg = await roomclean.get(svc.db, CHAT)
    assert left(room, bot) == [] and cfg["result"]["deleted"] == 250 and not await roomclean.job(svc.db, CHAT)


@test
async def flood_pause_keeps_the_job_for_later():
    room = Room()
    for i in range(1, 151):
        room.add(i)
    svc, bot, client = await world(room)
    from telethon.errors import FloodWaitError
    client.boom = FloodWaitError(None, capture=600)
    await roomclean.start(svc, bot, CHAT, BOSS)
    await wait()
    assert await roomclean.job(svc.db, CHAT) and not bot.named("delete_many"), "쉬라는데 다른 길로 두드리지 않는다"
    await roomclean.tick(svc, bot)
    assert CHAT not in roomclean.RUNNING
    svc.mtproto.bot.flood_until = 0
    await roomclean.tick(svc, bot)
    await wait()
    assert left(room, bot) == []


@test
async def stop_button_stops():
    room = Room()
    for i in range(1, 501):
        room.add(i)
    svc, bot, _ = await world(room)
    real = roomclean._sweep_direct

    async def then_stop(*a):
        ok = await real(*a)
        await roomclean.stop(svc.db, CHAT)
        return ok
    roomclean._sweep_direct = then_stop
    try:
        cfg = await clean(svc, bot)
    finally:
        roomclean._sweep_direct = real
    assert len(left(room, bot)) == 400 and cfg["floor"] == 0 and "멈춤" in cfg["result"]["why"]


# ── 시간 글자 ─────────────────────────────────────────────
@test
def reads_korean_times():
    say = lambda t: [roomclean.label(w) for w in roomclean.parse_times(t)]   # noqa: E731
    for text, want in (("매일 06:00", ["매일 06:00"]), ("6시", ["매일 06:00"]), ("새벽 6시 반에", ["매일 06:30"]),
                       ("자정", ["매일 00:00"]), ("밤 11시", ["매일 23:00"]), ("밤 12시", ["매일 00:00"]),
                       ("아침 6시, 저녁 6시", ["매일 06:00", "매일 18:00"]), ("매주 월요일 새벽 5시", ["매주 월 05:00"]),
                       ("12시간마다", ["12시간마다"]), ("새벽 6시부터 12시간마다", ["매일 06:00부터 12시간마다"])):
        assert say(text) == want, (text, say(text))
    for bad in ("30분마다", "아무거나", ""):
        try:
            roomclean.parse_times(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


# ── 화면 · 명령 · 말로 ─────────────────────────────────────
def pc(svc, bot, *args, uid=BOSS):
    return PanelCtx(svc, bot, uid, CHAT, [str(a) for a in args])


def buttons(screen):
    return {b.text: b.callback_data for row in screen.kb.inline_keyboard for b in row}


@test
async def panel_picks_times_and_asks_before_turning_on():
    room = Room().add(1)
    svc, bot, _ = await world(room)
    s = await P.s_ask_on(pc(svc, bot))
    assert "시간" in (s.toast or ""), "시간 없이 못 켠다"
    await P.s_times(pc(svc, bot, 0))
    s = await P.s_times(pc(svc, bot, 5))
    assert "매일 06:00" in s.text and "12시간마다" in s.text and "✅ 이대로 켜기" in buttons(s)
    s = await P.s_times(pc(svc, bot, 0))
    assert "매일 06:00" not in s.text, "다시 누르면 빠진다"
    s = await P.s_ask_on(pc(svc, bot))
    assert "되돌릴 수 없어요" in s.text and not (await roomclean.get(svc.db, CHAT))["enabled"]
    await P.t_on(pc(svc, bot), 1)
    assert (await roomclean.get(svc.db, CHAT))["enabled"]
    for i in (0, 1, 2):
        await P.s_times(pc(svc, bot, i))
    s = await P.s_times(pc(svc, bot, 3))
    assert s.alert and len((await roomclean.get(svc.db, CHAT))["whens"]) == roomclean.MAX_WHENS


@test
async def without_delete_right_nothing_changes():
    room = Room().add(1)
    svc, bot, _ = await world(room, admins=(BOSS,), whens=[["daily", "06:00", None, 0]])
    for fn, arg in ((P.t_on, 1), (P.t_now, "all")):
        s = await fn(pc(svc, bot, uid=MOD), arg)
        assert s.alert and s.toast == P.NEED_RIGHT
    for fn, args in ((P.s_ask_on, ()), (P.s_ask_now, ()), (P.s_off, ()), (P.s_keep, ("keep_pin", 0)), (P.s_times, (0,))):
        s = await fn(pc(svc, bot, *args, uid=MOD))
        assert s.alert, fn.__name__
    cfg = await roomclean.get(svc.db, CHAT)
    assert not cfg["enabled"] and cfg["keep_pin"] and left(room, bot) == [1]


@test
async def expired_room_cannot_turn_on_auto():
    svc, bot, _ = await world(Room().add(1), whens=[["daily", "06:00", None, 0]])

    async def unpaid(_cid):
        return False
    svc.paid_features = unpaid
    s = await P.s_ask_on(pc(svc, bot))
    assert s.alert and "이용 기간" in s.toast


def tool_ctx(svc, bot, uid=BOSS):
    return SimpleNamespace(svc=svc, bot=bot, chat_id=CHAT, caller=fake_user(uid, "방장"))


@test
async def by_words_shows_a_card_first():
    room = Room().add(1).add(2)
    svc, bot, _ = await world(room)
    out = await P.t_room_clean(tool_ctx(svc, bot), {"action": "set", "when": "매일 새벽 6시"})
    cfg = await roomclean.get(svc.db, CHAT)
    assert "확인 버튼" in out and not cfg["enabled"] and not cfg["whens"]
    card = [c for c in bot.named("send_message") if c[3].get("reply_markup")][-1]
    assert "되돌릴 수 없어요" in card[2] and "매일 06:00" in card[2]
    tok = card[3]["reply_markup"].inline_keyboard[0][0].callback_data.split(":")[2]
    spec = (await menu._stored_token(svc, tok)).arg
    s = await P.t_card_ok(pc(svc, bot), spec)
    cfg = await roomclean.get(svc.db, CHAT)
    assert cfg["enabled"] and roomclean.labels(cfg) == "매일 06:00" and "켰어요" in s.text
    s = await P.t_card_ok(pc(svc, bot), spec)
    assert s.toast == cards.ALREADY
    assert "권한" in await P.t_room_clean(tool_ctx(svc, bot, MOD), {"action": "all"})
    assert left(room, bot) == [1, 2], "말만으로는 안 지운다"


@test
def tool_and_command_are_registered():
    from sodam import commands
    t = tools.TOOLS["room_clean"] if isinstance(tools.TOOLS, dict) else next(x for x in tools.TOOLS if x.name == "room_clean")
    assert t.min_role == Role.ADMIN and t.where == "room" and "room_clean" not in tools.READ_ONLY
    assert "room_clean" in cards.NEVER
    assert commands._INDEX["방비우기"].right == "delete"
