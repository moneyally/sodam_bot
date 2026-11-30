"""🔴 레디스 교차프로세스 동기화 (선택 기능 — REDIS_URL 있을 때만).

같은 DB 를 쓰는 여러 프로세스(본체·딜러·음성 담당·화이트라벨 클론)는 각자 메모리 캐시를 들고 돌아서,
한쪽이 바꾼 설정·캐시를 상대가 30초(db.SETTINGS_TTL) 뒤에야 봤다. 레디스 pub/sub 로 그 변경을 **즉시** 전파한다.
음성·노래 일감도 1초 폴링(voice/store.add_job) 대신 **즉시** 깨운다.

철학(소담 '재시작 안전'과 같음): **DB 가 진실, 레디스는 그저 빠른 신호.**
레디스가 없거나 죽으면 전부 no-op → 예전처럼 30초 TTL·1초 폴링으로 그대로 동작한다(회귀 0).
pub/sub 는 at-most-once(놓칠 수 있음)라 TTL 을 안전망으로 남겨 둔다.

켜기: 서버 .env 에 `REDIS_URL=redis://127.0.0.1:6379/0` + `apt install redis-server`(127.0.0.1 바인딩). 끄기: REDIS_URL 지우면 됨.
채널은 **DB 경로별로 갈라** 클론끼리 안 섞인다(각자 다른 DB). 내가 보낸 메시지는 _nonce 로 걸러 자기 캐시를 두 번 안 비운다.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import secrets
from pathlib import Path

log = logging.getLogger(__name__)

CHANNEL_PREFIX = "sodam:sync:"

_enabled = False
_nonce = secrets.token_hex(4)          # 이 프로세스 표식 (내가 보낸 메시지는 무시)
_handlers: dict[str, list] = {}
_pub = None                            # redis client (publish 전용)
_reader_task: asyncio.Task | None = None
_tasks: set[asyncio.Task] = set()      # fire-and-forget publish 참조 유지 (GC 방지)
_channel = CHANNEL_PREFIX + "default"
_wake = asyncio.Event()                # 음성 일감 '즉시 깨움' (레디스 꺼져 있으면 안 씀)


def on(kind: str, fn) -> None:
    """kind 메시지를 받으면 fn(payload) 를 (로컬에서만) 실행하도록 등록. 핸들러는 재발행하지 않는다."""
    _handlers.setdefault(kind, []).append(fn)


def is_enabled() -> bool:
    return _enabled


def _channel_for(db_path: str) -> str:
    p = str(Path(db_path).resolve())
    return CHANNEL_PREFIX + hashlib.sha1(p.encode()).hexdigest()[:12]


def publish(kind: str, payload) -> None:
    """변경을 다른 프로세스에 알림 (fire-and-forget, 핫패스 안 막음). 꺼져 있으면 아무것도 안 함."""
    if not _enabled or _pub is None:
        return
    try:
        msg = json.dumps({"k": kind, "p": payload, "s": _nonce}, ensure_ascii=False)
    except (TypeError, ValueError):
        return                              # JSON 불가 payload 는 그냥 스킵 (TTL 안전망이 받음)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return                              # 실행 중 루프 없음 (드묾) → 스킵
    t = loop.create_task(_send(msg))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def _send(msg: str) -> None:
    try:
        await _pub.publish(_channel, msg)
    except Exception as e:                   # 네트워크 끊김 등 — 조용히 (TTL 안전망)
        log.debug("redis publish 실패(무시): %s", e)


def _dispatch(data) -> None:
    """받은 raw 메시지를 로컬 핸들러로 돌린다 (테스트도 이걸 직접 부름)."""
    try:
        if isinstance(data, (bytes, bytearray)):
            data = data.decode()
        o = json.loads(data)
    except Exception:
        return
    if not isinstance(o, dict) or o.get("s") == _nonce:   # 내가 보낸 건 무시 (자기 캐시 두 번 안 비움)
        return
    for fn in _handlers.get(o.get("k"), ()):
        try:
            fn(o.get("p"))
        except Exception as e:
            log.debug("redis 핸들러 오류(무시): %s", e)


def signal_wake() -> None:
    """음성 일감이 생겼다고 이 프로세스의 폴링을 바로 깨움 (같은 프로세스 안에서도 유효)."""
    with contextlib.suppress(RuntimeError):
        _wake.set()


async def wait_wake(timeout: float) -> None:
    """음성 담당 폴링용: 일감 신호가 오면 바로, 아니면 timeout 까지 기다림.
    레디스 꺼져 있으면 그냥 sleep(timeout) → 예전과 동일(1초 폴링)."""
    if not _enabled:
        await asyncio.sleep(timeout)
        return
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(_wake.wait(), timeout)
    _wake.clear()


async def start(svc) -> None:
    """프로세스 시작 때 한 번. 레디스 연결 + 구독 reader + db 캐시 전파 배선. 실패하면 조용히 꺼짐(회귀 0)."""
    global _enabled, _pub, _reader_task, _channel
    if _enabled or _reader_task is not None:
        return                                  # 이미 켜짐 (멱등)
    url = (os.getenv("REDIS_URL") or "").strip()
    if not url:
        return                                  # 선택 기능 — URL 없으면 안 켬 (컨테이너·로컬 기본)
    try:
        import redis.asyncio as aioredis
    except Exception as e:
        log.info("redis 모듈 없음 → 교차프로세스 동기화 끔, 예전처럼 TTL/폴링 (%s)", e)
        return
    db = svc.db
    _channel = _channel_for(db.path)
    try:
        _pub = aioredis.from_url(url)
        await _pub.ping()
    except Exception as e:
        log.info("redis 연결 실패 → 동기화 끔, 예전처럼 TTL/폴링 (%s)", e)
        _pub = None
        return
    # db 는 redis 를 몰라도 됨 — 콜백만 꽂는다 (set_setting·uncache 가 이걸 부름)
    db._sync_publish = publish
    on("settings", db.apply_remote_settings)    # 다른 프로세스가 설정 바꿈 → 내 설정 캐시만 비움
    on("uncache", db.apply_remote_uncache)      # 다른 프로세스가 uncache → 내 cached() 값만 비움
    on("voicejob", lambda _p: signal_wake())    # 음성·노래 일감 생김 → 폴링 즉시 깨움
    _enabled = True
    _reader_task = asyncio.create_task(_reader(aioredis, url))
    log.info("🔴 레디스 교차프로세스 동기화 켜짐 (채널 %s)", _channel)


async def _reader(aioredis, url: str) -> None:
    """구독 reader. 연결이 끊기면 재연결·재구독 (pub/sub 은 스스로 복구 안 함)."""
    while _enabled:
        sub = None
        try:
            sub = aioredis.from_url(url)
            ps = sub.pubsub(ignore_subscribe_messages=True)
            await ps.subscribe(_channel)
            while _enabled:
                m = await ps.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if m and m.get("type") == "message":
                    _dispatch(m.get("data"))
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.info("redis 구독 끊김 → 2초 뒤 재연결 (%s)", e)
            await asyncio.sleep(2)
        finally:
            if sub is not None:
                with contextlib.suppress(Exception):
                    await sub.aclose()


async def stop() -> None:
    """프로세스 종료 때 (best-effort)."""
    global _enabled, _reader_task
    _enabled = False
    if _reader_task is not None:
        _reader_task.cancel()
        with contextlib.suppress(Exception):
            await _reader_task
        _reader_task = None
    if _pub is not None:
        with contextlib.suppress(Exception):
            await _pub.aclose()
