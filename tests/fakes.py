"""테스트용 가짜 텔레그램 객체와 공용 도우미. 네트워크를 쓰지 않는다."""
import asyncio
import atexit
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from telegram import ChatPermissions  # noqa: E402

from sodam.config import Config  # noqa: E402
from sodam.db import DB  # noqa: E402
from sodam.moderation import Moderator  # noqa: E402
from sodam.services import Services  # noqa: E402

TZ = ZoneInfo("Asia/Seoul")


def cfg(db_path=":memory:", **kw) -> Config:
    base = dict(telegram_token="t", openai_api_key="k", owner_ids=frozenset({1}), bot_name="소담",
                call_names=("소담아", "소담이", "소담"), model="gpt-5.4", guard_model="gpt-5.4-mini",
                reasoning_effort="", daily_token_budget=1_000_000, db_path=db_path, tz=TZ,
                log_chat_id=None, sportsdb_key="123",
                agent_think="off",   # 생각하는 에이전트(기본 auto)는 test_agent_think·test_agent_codex 에서 켜고 봄
                light_model="",      # 🧭 하이브리드 라우팅은 test_route 에서 켜고 봄
                dm_ai_owner_only=False)   # 1:1 AI 차단(실제 기본 켬)은 test_billing 에서 켜고 검사 — 나머지 DM 테스트는 예전대로 AI 응답
    base.update(kw)
    return Config(**base)


def fake_user(uid, first="홍길동", username=None, is_bot=False):
    return SimpleNamespace(id=uid, first_name=first, last_name=None, username=username, is_bot=is_bot)


class FakeBot:
    """호출을 전부 calls 에 기록한다."""
    id = 999
    username = "sodambot"

    def __init__(self, admins=(), chat_permissions=None):
        self.calls: list[tuple] = []
        self._next_id = 1000
        self.admins = list(admins)
        self.chat_permissions = chat_permissions or ChatPermissions(can_send_messages=True, can_send_photos=True)

    def _msg(self, chat_id, **kw):
        self._next_id += 1
        return SimpleNamespace(message_id=self._next_id, chat_id=chat_id, **kw)

    def named(self, name):
        return [c for c in self.calls if c[0] == name]

    async def send_message(self, chat_id, text, **kw):
        if chat_id in getattr(self, "dm_blocked", ()):
            from telegram.error import Forbidden
            raise Forbidden("Forbidden: bot was blocked by the user")
        self.calls.append(("send_message", chat_id, text, kw))
        return self._msg(chat_id, text=text)

    async def leave_chat(self, chat_id):
        self.calls.append(("leave_chat", chat_id))
        return True

    async def _post(self, endpoint, data=None, **kw):
        # PTB 22.8 이 모르는 엔드포인트(sendRichMessage 등)는 raw _post 로 — 실봇은 결과 dict 를 돌려준다.
        # named(endpoint) 로 찾을 수 있게 엔드포인트를 c[0] 로 기록.
        if endpoint in getattr(self, "post_fail", ()):
            from telegram.error import BadRequest
            raise BadRequest(f"Bad Request: {endpoint}")
        self.calls.append((endpoint, data))
        self._next_id += 1
        return {"message_id": self._next_id}

    async def _send_media(self, kind, chat_id, media, caption=None, **kw):
        self.calls.append((kind, chat_id, media, caption, kw))
        return self._msg(chat_id)

    async def forward_message(self, chat_id, from_chat_id, message_id, **kw):
        if message_id in getattr(self, "forward_fail", ()):
            from telegram.error import BadRequest
            raise BadRequest("Message to forward not found")
        self.calls.append(("forward_message", chat_id, from_chat_id, message_id, kw))
        return self._msg(chat_id)

    files: dict = {}   # file_id → bytes (get_file 로 내려받는 사진)

    async def get_file(self, file_id):
        data = self.files[file_id]
        self.calls.append(("get_file", file_id))

        async def download_as_bytearray():
            return bytearray(data)
        return SimpleNamespace(file_id=file_id, download_as_bytearray=download_as_bytearray)

    async def get_user_profile_photos(self, user_id, limit=1, **kw):
        self.calls.append(("get_user_profile_photos", user_id, limit))
        return SimpleNamespace(total_count=getattr(self, "profile_photos", {}).get(user_id, 0))

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        return await self._send_media("send_photo", chat_id, photo, caption, **kw)

    async def send_sticker(self, chat_id, sticker, **kw):
        return await self._send_media("send_sticker", chat_id, sticker, None, **kw)

    async def send_video(self, chat_id, video, caption=None, **kw):
        return await self._send_media("send_video", chat_id, video, caption, **kw)

    async def send_media_group(self, chat_id, media, **kw):
        # 앨범(여러 장): media = InputMediaPhoto/Video 목록. 보낸 글마다 다른 message_id 를 돌려줌.
        if getattr(self, "album_bad", False):   # 테스트: file_id 가 이 봇에서 안 먹는 상황 (보관 원본으로 다시 올림 경로)
            from telegram.error import BadRequest
            self.album_bad = False               # 두 번째(원본 재업로드) 호출은 통과
            raise BadRequest("wrong file identifier")
        self.calls.append(("send_media_group", chat_id, list(media), kw))
        out = []
        for m in media:   # 보낸 글마다 새 file_id (봇 바뀌어 다시 올린 뒤 media_alias 기록 경로 확인용)
            msg = self._msg(chat_id)
            if getattr(m, "type", "") == "video":
                msg.video = SimpleNamespace(file_id=f"NEW_V{msg.message_id}")
            else:
                msg.photo = (SimpleNamespace(file_id=f"NEW_P{msg.message_id}"),)
            out.append(msg)
        return out

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kw):
        self.calls.append(("edit_text", chat_id, text, kw))

    async def set_message_reaction(self, chat_id, message_id, reaction=None, **kw):
        self.calls.append(("reaction", chat_id, message_id, reaction))

    async def edit_message_caption(self, chat_id=None, message_id=None, caption=None, **kw):
        self.calls.append(("edit_caption", chat_id, message_id, caption, kw))

    async def edit_message_media(self, chat_id=None, message_id=None, media=None, **kw):
        self.calls.append(("edit_media", chat_id, message_id, media, kw))
        return True

    async def send_animation(self, chat_id, animation, caption=None, **kw):
        return await self._send_media("send_animation", chat_id, animation, caption, **kw)

    async def send_document(self, chat_id, document, caption=None, **kw):
        return await self._send_media("send_document", chat_id, document, caption, **kw)

    def _set_status(self, chat_id, user_id, status):
        # 제재가 실제로 걸린 걸 반영 (자기점검 get_chat_member 가 확인). drop_sanction=True 면 '텔레그램이 씹음' 흉내 → 상태 안 바뀜
        if getattr(self, "drop_sanction", False):
            return
        if not hasattr(self, "member_status"):
            self.member_status = {}
        self.member_status[(chat_id, user_id)] = status

    async def restrict_chat_member(self, chat_id, user_id, permissions, until_date=None, **kw):
        self.calls.append(("restrict", chat_id, user_id, permissions, until_date))
        self._set_status(chat_id, user_id, "restricted" if getattr(permissions, "can_send_messages", False) is not True else "member")

    async def ban_chat_member(self, chat_id, user_id, **kw):
        self.calls.append(("ban", chat_id, user_id))
        self._set_status(chat_id, user_id, "kicked")

    async def unban_chat_member(self, chat_id, user_id, only_if_banned=False, **kw):
        self.calls.append(("unban", chat_id, user_id))
        self._set_status(chat_id, user_id, "left")

    async def approve_chat_join_request(self, chat_id, user_id):
        self.calls.append(("approve", chat_id, user_id))

    async def decline_chat_join_request(self, chat_id, user_id):
        self.calls.append(("decline", chat_id, user_id))

    async def create_chat_invite_link(self, chat_id, **kw):
        self.calls.append(("invite_link", chat_id, kw))
        return SimpleNamespace(invite_link="https://t.me/+fakeJoinRequest")

    async def edit_message_reply_markup(self, chat_id=None, message_id=None, reply_markup=None, **kw):
        self.calls.append(("edit_markup", chat_id, message_id, reply_markup))

    async def delete_message(self, chat_id, message_id):
        self.calls.append(("delete", chat_id, message_id))

    async def copy_message(self, chat_id, from_chat_id, message_id, **kw):
        self.calls.append(("copy", chat_id, from_chat_id, message_id, kw))
        return SimpleNamespace(message_id=message_id + 100000)

    async def delete_messages(self, chat_id, message_ids):
        self.calls.append(("delete_many", chat_id, list(message_ids)))

    async def set_chat_menu_button(self, chat_id=None, menu_button=None, **kw):
        self.calls.append(("menu_button", chat_id, menu_button))
        return True

    async def pin_chat_message(self, chat_id, message_id, **kw):
        self.calls.append(("pin", chat_id, message_id))

    public_chats: dict = {}   # '@아이디' 조회: 아이디 → 'channel'/'supergroup' (실제 텔레그램처럼 사람 계정은 못 찾음)

    async def get_chat(self, chat_id):
        if isinstance(chat_id, str) and chat_id.startswith("@"):
            kind = self.public_chats.get(chat_id[1:].lower())
            if not kind:
                from telegram.error import BadRequest
                raise BadRequest("Chat not found")
            return SimpleNamespace(id=-1009 - len(chat_id), type=kind, username=chat_id[1:])
        return SimpleNamespace(id=chat_id, permissions=self.chat_permissions,
                               linked_chat_id=getattr(self, "linked", {}).get(chat_id))   # 채널 토론 그룹 (테스트가 bot.linked 지정)

    async def set_chat_permissions(self, chat_id, permissions, **kw):
        self.calls.append(("set_perms", chat_id, permissions))
        self.chat_permissions = permissions

    async def get_chat_administrators(self, chat_id):   # 방·채널마다 다르게: bot.chat_admins = {방: [사람]}
        return [SimpleNamespace(user=u, status="administrator") for u in getattr(self, "chat_admins", {}).get(chat_id, self.admins)]

    # 태그 알림용. 테스트가 bot.member_status = {(방, 사람): "left"} (없으면 "member"), bot.dm_blocked = {사람} 로 지정
    async def get_chat_member_count(self, chat_id):
        self.calls.append(("get_chat_member_count", chat_id))
        return getattr(self, "member_count", 100)

    async def get_chat_member(self, chat_id, user_id):
        self.calls.append(("get_chat_member", chat_id, user_id))
        if user_id == self.id:  # 봇 자신: 기본은 관리 권한 있는 관리자 (can_moderate=False 면 일반 멤버)
            ok = getattr(self, "can_moderate", True)
            return SimpleNamespace(status="administrator" if ok else "member", user=SimpleNamespace(id=user_id),
                                   can_delete_messages=ok, can_restrict_members=ok, is_member=True,
                                   can_post_messages=ok, can_edit_messages=ok, can_invite_users=ok)   # 채널 권한
        status = getattr(self, "member_status", {}).get((chat_id, user_id), "member")
        editable = (chat_id, user_id) in getattr(self, "editable_admins", set())   # 봇이 임명한 관리자 (can_be_edited)
        return SimpleNamespace(status=status, user=SimpleNamespace(id=user_id), is_member=status != "left",
                               can_be_edited=editable)

    async def promote_chat_member(self, chat_id, user_id, **rights):
        self.calls.append(("promote", chat_id, user_id, rights))


class FakeMsg:
    def __init__(self, chat_id, user, text="", *, caption=None, photo=None, video=None, animation=None,
                 document=None, sticker=None, audio=None, voice=None, message_id=1, reply_to=None, entities=None,
                 api_kwargs=None):
        self.chat_id, self.from_user, self.text, self.caption = chat_id, user, text, caption
        self.photo = photo or ()
        self.video, self.animation, self.document = video, animation, document
        self.sticker, self.audio, self.voice = sticker, audio, voice   # 실제 Message 엔 늘 있는 필드 (repost._has_media 등이 읽음)
        self.message_id = message_id
        self.reply_to_message = reply_to
        self.entities, self.caption_entities = tuple(entities or ()), ()  # PTB 는 튜플
        # PTB 가 모르는 필드(rich_message 등)는 여기에 — ⚠️ PTB 는 dict 가 아니라 MappingProxyType(읽기전용)으로 줌.
        # 가짜도 똑같이 MappingProxyType 로 싸야 'isinstance(dict)' 같은 실수를 테스트가 잡는다 (2026-11-21 실측 함정).
        self.api_kwargs = MappingProxyType(dict(api_kwargs or {}))
        self.deleted = False
        self.replies: list[str] = []
        self.reply_kws: list[dict] = []

    async def delete(self):
        self.deleted = True

    async def reply_text(self, text, **kw):
        self.replies.append(text)
        self.reply_kws.append(kw)
        return SimpleNamespace(message_id=self.message_id + 10_000)


class FakeQuery:
    def __init__(self, chat_id, user, data=""):
        self.message = SimpleNamespace(chat_id=chat_id)
        self.from_user = user
        self.data = data
        self.answers: list[tuple] = []
        self.edits: list[str] = []
        self.kb = None  # 마지막으로 그린 버튼

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, **kw):
        self.edits.append(text)
        self.kb = kw.get("reply_markup")

    async def edit_message_reply_markup(self, markup=None):
        self.edits.append("<markup removed>")


class FakePerms:
    def __init__(self, admins=(), db=None):
        self.admins = set(admins)
        self.db = db
        self.owner_ids: set[int] = set()   # 테스트가 오너를 지정 (오너 = 모든 방 관리자 권한)

    async def candidate_chats(self, user_id):
        return await self.db.all_chat_ids() if self.db else []

    async def protected(self, bot, chat_id, uid):
        return uid in self.admins or uid == bot.id

    async def telegram_admins(self, bot, chat_id):
        return set(self.admins)

    from sodam.permissions import Permissions as _P
    shield = _P.shield          # 오너 우선권 판단은 진짜 코드 그대로 (protected·owners·settings 는 위 가짜 값)
    is_creator = _P.is_creator  # 소유자(creator) 판단도 진짜 코드 — FakeBot.get_chat_member status 로 (bot.member_status 지정)
    del _P

    async def is_admin(self, bot, chat_id, uid):
        return uid in self.admins or uid in self.owner_ids

    async def is_tg_admin(self, bot, chat_id, uid):
        return uid in self.admins

    async def can(self, bot, chat_id, uid, right="restrict"):
        return uid in self.admins or uid in self.owner_ids   # 가짜 권한: 관리자면 모든 세부 권한 (세분화는 test_fedban_perms 가 실제 Permissions 로)

    async def owners(self):
        return set(self.owner_ids)

    async def role(self, bot, chat_id, uid):
        from sodam.permissions import Role
        if uid in self.owner_ids:
            return Role.OWNER
        return Role.ADMIN if uid in self.admins and chat_id < 0 else Role.MEMBER

    def forget(self, chat_id):
        pass

    def forget_bot(self, chat_id):
        pass

    async def bot_can_moderate(self, bot, chat_id):
        return getattr(bot, "can_moderate", True)

    async def admin_users(self, bot, chat_id):
        return [a.user for a in await bot.get_chat_administrators(chat_id)]


class FakeGreeter:
    def __init__(self):
        self.queued: list[tuple] = []

    def queue(self, bot, chat_id, user_id, name):
        self.queued.append((chat_id, user_id, name))

    def auto_greeted(self, chat_id, user_id, within=600):
        return any(c == chat_id and u == user_id for c, u, _ in self.queued)


class FakeCas:
    def __init__(self, banned=()):
        self.banned = set(banned)

    async def is_banned(self, uid):
        return uid in self.banned


class FakeJobQueue:
    def __init__(self):
        self.once: list[tuple] = []

    def run_once(self, cb, when, data=None, name=None):
        self.once.append((cb, when, data))


# 테스트 임시 DB·파일은 한 폴더에 모아 끝나면 지운다 (안 지우면 돌릴 때마다 쌓여 서버 디스크가 참 — 실제로 30GB 쌓여 봇 쓰기 실패).
# ① 시작 때 1시간 넘은 옛 sodam-test-* 를 쓸어냄 (죽은 run·강제종료로 atexit 가 안 돈 잔여 회수 — 2026-11-04 세션 중 25GB 누적으로 ENOSPC).
import glob as _glob  # noqa: E402
import time as _time  # noqa: E402
_BASE_TMP = tempfile.gettempdir()
for _old in _glob.glob(os.path.join(_BASE_TMP, "sodam-test-*")):
    try:
        if _time.time() - os.path.getmtime(_old) > 3600:
            shutil.rmtree(_old, ignore_errors=True)
    except OSError:
        pass
tempfile.tempdir = tempfile.mkdtemp(prefix="sodam-test-")
atexit.register(shutil.rmtree, tempfile.tempdir, True)

OPEN_DBS: list[DB] = []
_VISION_ORIG: dict = {}   # vision 모듈 전역의 원본 (테스트가 가짜로 바꿔 놓은 걸 테스트마다 되돌림)

# ── 🐘 PG 하네스 (DB_BACKEND=pg 로 전체 시험 돌릴 때) — 테스트마다 고유 스키마로 격리 ──
_PG_HARNESS = (os.getenv("DB_BACKEND", "").strip().lower() == "pg")
_PG_READY = False


def _pg_base_dsn() -> str:
    return os.getenv("PG_TEST_DSN") or os.getenv("PG_DSN") or "dbname=sodam_harness"


def _pg_setup_once() -> None:
    """하네스 DB + 확장을 한 번만 준비 (psycopg 동기 — 테스트는 순차라 OK)."""
    global _PG_READY
    if _PG_READY:
        return
    import re
    import psycopg
    base = _pg_base_dsn()
    def _prep(c):
        c.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        c.execute("CREATE EXTENSION IF NOT EXISTS vector")
        # public 에 쌓인 과거 실행 잔존 테이블 청소: 테스트는 경로별 스키마(_pg_make)로 격리되는데,
        # search_path 가 '<스키마>,public' 이라 public 에 남은 테이블이 폴백으로 잡혀 실패주입 무력화·교차오염을 일으킴(확장은 테이블 아니라 안 건드림).
        for (t,) in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall():
            c.execute(f'DROP TABLE IF EXISTS public."{t}" CASCADE')
    try:
        with psycopg.connect(base, autocommit=True) as c:
            _prep(c)
    except psycopg.OperationalError:   # DB 자체가 없으면 만든다
        name = (re.search(r"dbname=(\S+)", base) or [None, "sodam_harness"])[1]
        with psycopg.connect("dbname=postgres", autocommit=True) as c:
            c.execute(f'CREATE DATABASE "{name}"')
        with psycopg.connect(base, autocommit=True) as c:
            _prep(c)
    _PG_READY = True


def _pg_make(path: str) -> DB:
    """PG 백엔드 테스트 DB — **경로에서 스키마 유도**(db._open_pg 와 같은 해시) → 같은 path 재오픈=같은 데이터(재시작 시뮬)."""
    import hashlib
    import psycopg
    _pg_setup_once()
    base = _pg_base_dsn()
    os.environ["PG_HARNESS_BASE"] = base   # db._open_pg 가 이걸 보고 path→schema 유도 (production 은 안 씀)
    schema = "t" + hashlib.sha1(path.encode()).hexdigest()[:16]
    with psycopg.connect(base, autocommit=True) as c:
        c.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    db = DB(path)   # pg_dsn 안 넘김 → _open_pg 가 PG_HARNESS_BASE + path 로 유도 (재시작 때 DB(path) 도 같은 스키마)
    db._pg_schema, db._pg_base = schema, base   # close 때 DROP
    return db


def _reset_global_caches() -> None:
    """테스트마다 '새 세상' — production 은 DB 하나라 괜찮지만 테스트는 DB 를 새로 만드는데,
    카지노 난이도(질 확률)는 모듈 전역 캐시(_lose, monotonic 30초)·(_room_pct, 방별)라 앞 테스트
    (test_casino_tilt 가 80%로 올림)가 새 DB 인 다음 테스트로 새어들어 게임이 '지게' 조작됨
    → fix_games_audit 가 느려지고 틀림 (2026-11-04 추적: tilt→fix_games_audit 멈춤·KeyError).

    vision._media_of/_fetch 도 같은 문제 — test_nsfwguard 의 patch_scores 가 모듈 전역을 가짜로
    바꿔 놓고 안 되돌려서, 뒤에 도는 test_vision 이 duration 없는 가짜 Media 를 받아 AttributeError
    (단독으로 돌리면 통과, 전체 테스트에서만 FAIL → 서버 자동 배포가 막힘. 2026-11-13 추적)."""
    try:
        from sodam.casino import core as _c
        _c._lose.update(pct=0, at=-1e9)
        for _d in (_c._room_pct, _c._overload_note, _c._last_bet, _c._STAKED, _c._room_noticed):
            _d.clear()
    except Exception:
        pass
    try:
        from sodam import vision as _v
        if not _VISION_ORIG:          # 첫 테스트 = 아직 아무도 안 건드린 원본
            _VISION_ORIG.update(media_of=_v._media_of, fetch=_v._fetch)
        else:
            _v._media_of, _v._fetch = _VISION_ORIG["media_of"], _VISION_ORIG["fetch"]
    except Exception:
        pass


async def make_db() -> DB:
    _reset_global_caches()
    path = os.path.join(tempfile.mkdtemp(), "t.db")
    db = _pg_make(path) if _PG_HARNESS else DB(path)
    await db.open()
    OPEN_DBS.append(db)  # 테스트가 중간에 실패해도 runner 가 닫는다 (안 닫으면 프로세스가 안 끝남)
    return db


async def cancel_leftover_bg() -> None:
    """테스트 하나가 끝나면 그 테스트가 persist.spawn 으로 남긴 뒷작업을 끊는다.
    run_all 은 여러 모듈을 한 프로세스에서 돌려서, 앞 테스트의 긴 대기 작업(1시간 sleep 등)이 남으면 뒤 테스트의
    persist.drain() 이 그걸 기다리며 멈춤 (2026-11-18 서버 시험: test_mediastore 가 46분 남은 남의 작업을 기다림)."""
    from sodam import persist
    left = [t for t in persist._BG if not t.done()]
    for t in left:
        t.cancel()
    if left:
        await asyncio.gather(*left, return_exceptions=True)
    persist._BG.clear()


async def close_open_dbs() -> None:
    # ② 테스트 하나가 끝날 때마다 그 임시폴더(DB·WAL·미디어·emoji_lab 등)를 바로 지운다 —
    # 끝까지 안 지우면 한 번 돌 때 수백 개 DB(2GB+)가 동시에 쌓여 디스크 꽉 차면 중간 테스트가 ENOSPC 로 '무작위' 실패.
    dirs = set()
    while OPEN_DBS:
        db = OPEN_DBS.pop()
        dirs.add(os.path.dirname(db.path))
        await db.close()
        sch = getattr(db, "_pg_schema", None)   # PG 하네스: 그 테스트 스키마 통째로 지움
        if sch:
            try:
                import psycopg
                with psycopg.connect(db._pg_base, autocommit=True) as c:
                    c.execute(f'DROP SCHEMA IF EXISTS "{sch}" CASCADE')   # 재시작 테스트는 같은 스키마 공유 → IF EXISTS
            except Exception:
                pass
    for d in dirs:
        if d and d != tempfile.tempdir:
            shutil.rmtree(d, ignore_errors=True)


async def make_svc(db: DB, *, admins=(), cas_banned=(), **cfg_kw) -> Services:
    from sodam.announce import Announcer
    from sodam.captcha import Captcha
    from sodam.games import GameManager
    c = cfg(db.path, **cfg_kw)
    perms = FakePerms(admins, db)
    svc = Services(cfg=c, db=db, perms=perms, mod=Moderator(c, db, perms), llm=None, sports=None,
                   cas=FakeCas(cas_banned), backup=None)
    svc.games = GameManager(svc)
    svc.greeter = FakeGreeter()
    svc.captcha = Captcha(svc)
    svc.announcer = Announcer(svc)
    return svc


async def add_member(db: DB, chat_id: int, user, joined=False):
    await db.upsert_user(user)
    await db.touch_member(chat_id, user.id, joined=joined)


def runner():
    tests = []

    def test(fn):
        tests.append(fn)
        return fn

    async def run_all():
        failed = 0
        for fn in tests:
            try:
                r = fn()
                if asyncio.iscoroutine(r):
                    await r
                print(f"PASS {fn.__name__}")
            except Exception:
                failed += 1
                print(f"FAIL {fn.__name__}")
                traceback.print_exc()
            finally:
                await cancel_leftover_bg()
                await close_open_dbs()
        print(f"\n{len(tests) - failed}/{len(tests)} passed")
        return failed

    return test, run_all


from sodam import games as _games, handlers as _handlers  # noqa: E402

_games.GAP_SECONDS = 0        # 게임 글 간격도 기다리지 않음
_handlers.BURST_SECONDS = 0   # 테스트는 연달아 말해도 기다리지 않음 (연속 전송 합치기는 test_burst 가 따로 켬)
from sodam.panels import botlink as _blpanel  # noqa: E402

_blpanel.HELP_WAIT = 0.2
from sodam.panels import sticker as _stkpanel  # noqa: E402

_stkpanel.COPY_CHECK = False  # 원본 글자 읽기(AI 호출)는 대본을 쓰므로 기본 끔 — tests/test_stickerpack.py 가 켜서 검사      # 모르는 봇 /help 답 기다리기 (답하는 가짜 봇은 바로 답함)
from sodam.panels import stickercopy as _stkcopy  # noqa: E402

_stkcopy.SWAP_FIRST = False  # 글자 바꿔 그리기(그림 AI) 먼저 — tests/test_stickercopy.py 가 켜서 검사
from sodam import news as _news  # noqa: E402


async def _news_offline(url, headers):   # 세계 뉴스 피드: 테스트는 네트워크 없이 (tests/test_news.py 가 샘플로 바꿔 끼움)
    raise OSError("offline test")

_news.http_get = _news_offline
