"""본체 👑 오너 메뉴 ↔ 클론봇 방 이용 기간.

클론봇 방의 구독은 그 클론 DB(data/clones/<slug>/sodam.db)에 있고, 클론봇은 그 값만 본다.
예전엔 본체 오너 메뉴에서 기간을 주면 본체 DB 에만 들어가서 클론봇은 그 방을 '기간 끝남'으로 보고 AI 를 막았다
(2026-12 뉴월드·띵벳 아지트·김나요 잡담방·BENI: 본체엔 30일 더 있는데 클론엔 안 들어감 — 오너 '클론봇 결제기간이 안 뜸').

그래서 본체가 방을 볼 때·기간을 줄 때, 그 방이 켜져 있는 클론 DB 에도 있으면 그 클론 DB 를 기준으로 한다.
- 켜져 있는 클론 = data/clones/<slug>.env 가 있는 것 (지운 클론의 옛 DB 는 안 봄)
- 본체 DB 는 SQLite 파일을 따로 열어 한 문장씩 (클론 봇이 같은 파일을 쓰고 있어도 WAL + busy_timeout 으로 안전)
- 클론봇 자신(cfg.is_clone)은 아무것도 안 함 — 제 DB 가 곧 기준
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from pathlib import Path

log = logging.getLogger(__name__)

ROOT: Path | None = None   # 시험용: clones 폴더를 직접 지정
CACHE_SEC = 60
_cache: dict = {"at": 0.0, "root": None, "map": {}}

# db._EXTEND_SQL 과 같은 식 (남은 유료·체험 기간 뒤로 이어서, 한 문장)
_EXTEND = ("INSERT INTO subscriptions(chat_id, paid_until, updated_at) VALUES(?, ?, ?) "
           "ON CONFLICT(chat_id) DO UPDATE SET paid_until = MAX(?, COALESCE(paid_until, 0), "
           "COALESCE(trial_until, 0)) + ?, updated_at = ?")


def _root(cfg) -> Path | None:
    if ROOT is not None:
        return ROOT
    if cfg is None or getattr(cfg, "is_clone", False):
        return None
    path = getattr(cfg, "db_path", "") or ""
    if not path or path == ":memory:":
        return None
    return Path(path).resolve().parent / "clones"


def _connect(path: Path) -> sqlite3.Connection:
    cn = sqlite3.connect(str(path), timeout=30)
    cn.execute("PRAGMA busy_timeout=30000")
    return cn


def _scan(root: Path) -> dict[int, tuple[str, Path]]:
    """방 ID → (클론 slug, 클론 DB 경로). 켜져 있는 클론(.env 있음)만."""
    out: dict[int, tuple[str, Path]] = {}
    if not root.is_dir():
        return out
    for env in sorted(root.glob("*.env")):
        slug = env.stem
        dbp = root / slug / "sodam.db"
        if not dbp.is_file():
            continue
        try:
            cn = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=10)
            try:
                for (cid,) in cn.execute("SELECT chat_id FROM chats WHERE chat_id<0"):
                    out.setdefault(int(cid), (slug, dbp))
            finally:
                cn.close()
        except sqlite3.Error as e:
            log.warning("클론 DB 읽기 실패 %s: %s", slug, e)
    return out


async def mapping(cfg) -> dict[int, tuple[str, Path]]:
    root = _root(cfg)
    if root is None:
        return {}
    now = time.monotonic()
    if _cache["root"] != root or not _cache["at"] or now - _cache["at"] > CACHE_SEC:
        _cache.update(map=await asyncio.to_thread(_scan, root), at=now, root=root)
    return _cache["map"]


def clear() -> None:
    _cache.update(at=0.0, root=None, map={})


async def find(cfg, chat_id: int) -> tuple[str, Path] | None:
    return (await mapping(cfg)).get(int(chat_id))


def _get(path: Path, chat_id: int) -> dict | None:
    cn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    try:
        r = cn.execute("SELECT trial_until, paid_until FROM subscriptions WHERE chat_id=?", (chat_id,)).fetchone()
    finally:
        cn.close()
    return {"trial_until": r[0], "paid_until": r[1]} if r else {"trial_until": None, "paid_until": None}


async def subscription(cfg, chat_id: int) -> dict | None:
    """클론 방이면 {slug, trial_until, paid_until}, 아니면 None."""
    hit = await find(cfg, chat_id)
    if not hit:
        return None
    slug, path = hit
    try:
        sub = await asyncio.to_thread(_get, path, int(chat_id))
    except sqlite3.Error as e:
        log.warning("클론 구독 읽기 실패 %s %s: %s", slug, chat_id, e)
        return None
    return {"slug": slug, **sub}


def _extend(path: Path, chat_id: int, seconds: int, now: int, actor: int | None, detail: str) -> int:
    cn = _connect(path)
    try:
        with cn:
            cn.execute(_EXTEND, (chat_id, now + seconds, now, now, seconds, now))
            cn.execute("INSERT INTO mod_log(chat_id, actor_id, target_id, action, detail, ts) VALUES(?,?,?,?,?,?)",
                       (chat_id, actor, None, "sub_grant", detail, now))
        return int(cn.execute("SELECT paid_until FROM subscriptions WHERE chat_id=?", (chat_id,)).fetchone()[0])
    finally:
        cn.close()


async def extend(cfg, chat_id: int, seconds: int, now: int, actor: int | None, detail: str) -> tuple[str, int] | None:
    """클론 방이면 그 클론 DB 에 기간을 이어 붙이고 (slug, 새 만료) — 아니면 None (본체만 쓰면 됨)."""
    hit = await find(cfg, chat_id)
    if not hit:
        return None
    slug, path = hit
    until = await asyncio.to_thread(_extend, path, int(chat_id), int(seconds), int(now), actor, detail)
    return slug, until
