"""🔴 레디스 교차프로세스 동기화 (redis_sync): python tests/run_all.py redis_sync

같은 DB 를 쓰는 여러 프로세스가 한쪽의 설정·캐시 변경을 30초 TTL 대신 '즉시' 보게 pub/sub 로 전파.
레디스 서버 없이, 버스를 코드로 흉내 내서 검증 (DB 는 진짜 — 두 DB 객체가 같은 파일 공유 = 두 프로세스).
레디스 없으면 전부 no-op(회귀 0)인지도 확인."""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import OPEN_DBS, make_db, runner  # noqa: E402

from sodam import redis_sync  # noqa: E402
from sodam.db import DB  # noqa: E402

test, run_all = runner()
CHAT = -100777


def _reset():
    redis_sync._enabled = False
    redis_sync._handlers = {}
    redis_sync._pub = None
    redis_sync._reader_task = None
    redis_sync._wake = asyncio.Event()
    redis_sync._nonce = "testnonce"


def _route(target: DB, kind, payload):
    """레디스 버스 흉내: 받은 쪽은 재발행 없이 로컬 캐시만 무효화 (실제 on() 핸들러와 같은 동작)."""
    if kind == "settings":
        target.apply_remote_settings(payload)
    elif kind == "uncache":
        target.apply_remote_uncache(payload)


def _wire(a: DB, b: DB):
    a._sync_publish = lambda kind, payload: _route(b, kind, payload)
    b._sync_publish = lambda kind, payload: _route(a, kind, payload)


# ── 1. 핵심: 한 프로세스 설정 변경이 다른 프로세스에 즉시 보임 ──────────────────
@test
async def settings_change_propagates_instantly():
    _reset()
    a = await make_db()
    b = DB(a.path)
    await b.open()
    OPEN_DBS.append(b)
    _wire(a, b)

    # B 가 먼저 읽어 캐시에 담음 (기본값)
    assert (await b.get_settings(CHAT)).get("ai_enabled") is True
    # A 가 바꿈 → 버스로 B 캐시 즉시 무효화
    await a.set_setting(CHAT, "ai_enabled", False)
    # B 는 TTL(30초) 안 기다리고 바로 새 값 — 버스가 캐시를 비웠으니 DB 에서 새로 읽음
    assert (await b.get_settings(CHAT)).get("ai_enabled") is False, "설정 전파 안 됨 (즉시 반영 실패)"


@test
async def without_bus_other_process_stays_stale_within_ttl():
    """버스 없으면(레디스 꺼짐) 상대는 TTL 전까진 옛 값 — 이게 지금 동작, 회귀 0 확인용."""
    _reset()
    a = await make_db()
    b = DB(a.path)
    await b.open()
    OPEN_DBS.append(b)
    # _sync_publish 안 꽂음 (레디스 꺼진 상태)
    assert (await b.get_settings(CHAT)).get("ai_enabled") is True
    await a.set_setting(CHAT, "ai_enabled", False)
    # B 캐시는 그대로 → 여전히 옛 값 (TTL 뒤에야 바뀜). 버스가 이걸 고치는 것.
    assert (await b.get_settings(CHAT)).get("ai_enabled") is True


# ── 2. 캐시 목록(cached/uncache) 전파 ─────────────────────────────────────
@test
async def uncache_propagates():
    _reset()
    a = await make_db()
    b = DB(a.path)
    await b.open()
    OPEN_DBS.append(b)
    _wire(a, b)

    calls = {"n": 0}
    async def load():
        calls["n"] += 1
        return calls["n"]
    key = ("free", CHAT)
    assert await b.cached(key, load) == 1
    assert await b.cached(key, load) == 1          # 캐시 적중 (load 다시 안 부름)
    # A 가 uncache → 버스로 B 캐시도 비움 → B 는 다음에 다시 load
    a.uncache(key)
    assert await b.cached(key, load) == 2, "uncache 전파 안 됨"


# ── 3. 발행 인자가 정확한지 (단위) ─────────────────────────────────────────
@test
async def set_setting_publishes_right_payload():
    _reset()
    db = await make_db()
    got = []
    db._sync_publish = lambda kind, payload: got.append((kind, payload))
    await db.set_setting(CHAT, "ai_enabled", False)
    assert ("settings", CHAT) in got, got


@test
async def uncache_publishes_key_as_list():
    _reset()
    db = await make_db()
    got = []
    db._sync_publish = lambda kind, payload: got.append((kind, payload))
    db.uncache(("banned", CHAT))
    assert ("uncache", ["banned", CHAT]) in got, got


# ── 4. apply_remote_* 는 로컬 캐시만 비우고 재발행 안 함 ─────────────────────
@test
async def apply_remote_settings_clears_only_local():
    _reset()
    db = await make_db()
    published = []
    db._sync_publish = lambda k, p: published.append((k, p))
    await db.get_settings(CHAT)                     # 캐시 채움
    assert CHAT in db._settings_cache
    db.apply_remote_settings(CHAT)
    assert CHAT not in db._settings_cache, "원격 수신이 로컬 캐시를 안 비움"
    assert published == [], "원격 수신이 되받아 발행하면 안 됨 (무한 루프)"


@test
async def apply_remote_uncache_accepts_list_key():
    _reset()
    db = await make_db()
    db._cache[("free", CHAT)] = (time.monotonic(), 99)
    db.apply_remote_uncache(["free", CHAT])        # 레디스는 튜플을 리스트로 줌 → tuple() 복원
    assert ("free", CHAT) not in db._cache


# ── 5. _dispatch: 핸들러 라우팅 + 내가 보낸 메시지(nonce) 무시 ──────────────
@test
async def dispatch_routes_to_handler():
    _reset()
    got = []
    redis_sync.on("settings", lambda p: got.append(p))
    redis_sync._dispatch('{"k":"settings","p":-5,"s":"other"}')
    assert got == [-5]


@test
async def dispatch_skips_own_message():
    _reset()                                        # _nonce = "testnonce"
    got = []
    redis_sync.on("settings", lambda p: got.append(p))
    redis_sync._dispatch('{"k":"settings","p":-5,"s":"testnonce"}')   # 내가 보낸 것
    assert got == [], "자기 메시지를 처리하면 안 됨 (자기 캐시 두 번 비움)"


@test
async def dispatch_survives_garbage():
    _reset()
    redis_sync.on("x", lambda p: 1 / 0)             # 터지는 핸들러
    redis_sync._dispatch(b"not json")               # 깨진 메시지
    redis_sync._dispatch('{"k":"x","p":1,"s":"o"}') # 핸들러 예외도 삼켜야 함
    # 여기까지 예외 없이 오면 통과


# ── 6. 꺼져 있으면 publish 는 no-op ───────────────────────────────────────
@test
async def publish_noop_when_disabled():
    _reset()                                        # _enabled=False, _pub=None
    redis_sync.publish("settings", CHAT)            # 터지지 않고 조용히 통과해야 함


# ── 7. wait_wake: 꺼지면 sleep, 켜지고 신호 오면 즉시 ──────────────────────
@test
async def wait_wake_sleeps_when_disabled():
    _reset()
    t0 = time.monotonic()
    await redis_sync.wait_wake(0.15)
    assert time.monotonic() - t0 >= 0.13, "꺼졌을 땐 timeout 만큼 기다려야 함"


@test
async def wait_wake_returns_fast_on_signal():
    _reset()
    redis_sync._enabled = True
    redis_sync.signal_wake()                        # 일감 생김
    t0 = time.monotonic()
    await redis_sync.wait_wake(5.0)                 # 5초 timeout 이지만 신호 있으니 즉시
    assert time.monotonic() - t0 < 1.0, "신호가 왔는데 안 깨어남"
    redis_sync._enabled = False


@test
async def wait_wake_clears_event_each_time():
    _reset()
    redis_sync._enabled = True
    redis_sync.signal_wake()
    await redis_sync.wait_wake(5.0)                 # 신호 소비
    t0 = time.monotonic()
    await redis_sync.wait_wake(0.15)               # 이번엔 신호 없음 → timeout 까지
    assert time.monotonic() - t0 >= 0.13, "이벤트를 clear 안 하면 다음에도 바로 깨어남(버그)"
    redis_sync._enabled = False


if __name__ == "__main__":
    asyncio.run(run_all())
