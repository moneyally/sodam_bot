"""🪙 채팅 적립 포인트 + 🏪 상점(환전). 2026-11-29 오너·뉴월드(NASA) 요청 — 카리나봇식, 설계 artifact.

채팅 많이 치면 포인트가 자동으로 쌓이고(하루 보상 자정 + 통합 누적), 상점에서 쿠폰·기프티콘·테더·이체로 바꾼다.
게임 포인트(casino)와 **완전 별개 지갑** — 게임으로 딴 건 환전 안 됨. 실제 지급은 방장이 손으로(봇은 집계·알림만, db.atomic 로 이중지급 차단).
값은 전부 방 설정(틀) — 하드코딩 없음, 방마다 다름. 적립은 각 방 따로(지갑도 방별).

UI·명령·버튼·AI 도구는 sodam/panels/reward.py. 집계는 소담 채팅 집계(5자↑·중복제외·조용한시간, stats.min_chars) 그대로 씀.
"""
from __future__ import annotations

import json
import logging
import random
import time

from .db import count_filter, register_schema
from .settings import register_setting
from . import stats, util

log = logging.getLogger(__name__)

# 상점 품목 종류 (라벨만 보기용 — 실제 지급은 방장이 손으로)
KINDS = {"coupon": "🍗 배달쿠폰", "gifticon": "🎁 기프티콘", "usdt": "💵 테더", "transfer": "🏦 이체"}
DEFAULT_TIERS = [[1000, 1000], [500, 500], [0, 100]]   # 하루 채팅 N개↑ → Mp (뉴월드 기본)
MAX_ITEMS = 30          # 방당 상점 품목 수
BIG = 1 << 62

# 적립 지갑(별도) — chat_id 가 PK 일부라 슈퍼그룹 전환·클론 이관 때 composite 로 따라감
register_schema("""
CREATE TABLE IF NOT EXISTS reward_points (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    points  INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
);
""", migrate={"reward_points": "composite"})

register_schema("""
CREATE TABLE IF NOT EXISTS reward_daily (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    ymd     TEXT NOT NULL,
    PRIMARY KEY (chat_id, user_id, ymd)
);
""", migrate={"reward_daily": "composite"})

register_schema("""
CREATE TABLE IF NOT EXISTS reward_cumul (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    total   INTEGER NOT NULL DEFAULT 0,
    awarded INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
);
""", migrate={"reward_cumul": "composite"})

register_schema("""
CREATE TABLE IF NOT EXISTS reward_ledger (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    delta   INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    ref     TEXT NOT NULL DEFAULT '',
    ts      INTEGER NOT NULL
);
""", migrate={"reward_ledger": "plain"})

register_schema("""
CREATE TABLE IF NOT EXISTS reward_items (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    name    TEXT NOT NULL,
    cost    INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    sort    INTEGER NOT NULL DEFAULT 0,
    ts      INTEGER NOT NULL
);
""", migrate={"reward_items": "plain"})

register_schema("""
CREATE TABLE IF NOT EXISTS reward_orders (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id  INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    item_id  INTEGER NOT NULL,
    name     TEXT NOT NULL,
    cost     INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    status   TEXT NOT NULL DEFAULT 'pending',
    req_ts   INTEGER NOT NULL,
    by_id    INTEGER,
    done_ts  INTEGER
);
""", migrate={"reward_orders": "plain"})


# ── 설정 (전부 틀 — 방장이 바꿈) ───────────────────────────
def valid_tiers(v) -> str:
    """하루 보상 구간 입력 → 정규화 JSON. '1000:1000, 500:500, 0:100' 또는 줄바꿈. (채팅수:포인트)."""
    pairs = parse_tiers(v)
    if not pairs:
        raise ValueError("'채팅수:포인트' 로 적어 주세요. 예: 1000:1000, 500:500, 0:100")
    return json.dumps(pairs, ensure_ascii=False)


def parse_tiers(v) -> list[list[int]]:
    """저장값(JSON 문자열)·입력('1000:1000, …')·리스트 → [[채팅수, 포인트], …] 채팅수 내림차순."""
    if isinstance(v, (list, tuple)):
        raw = [list(x) for x in v]
    else:
        s = str(v or "").strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except (ValueError, TypeError):
                raw = []
        else:
            raw = []
            for chunk in s.replace("\n", ",").split(","):
                chunk = chunk.strip()
                if not chunk:
                    continue
                if ":" not in chunk:
                    raise ValueError("'채팅수:포인트' 꼴로 적어 주세요 (예: 1000:1000)")
                a, b = chunk.split(":", 1)
                raw.append([a.strip(), b.strip()])
    out = []
    for item in raw:
        try:
            mn, pts = int(item[0]), int(item[1])
        except (ValueError, TypeError, IndexError):
            raise ValueError("채팅수·포인트는 숫자여야 해요 (예: 1000:1000)")
        if mn < 0 or pts < 0:
            raise ValueError("음수는 안 돼요")
        out.append([mn, pts])
    out.sort(key=lambda t: t[0], reverse=True)   # 채팅 많은 구간 먼저
    return out


register_setting("reward_enabled", False, "🪙 채팅 적립·상점 켜기")
register_setting("reward_daily_tiers", json.dumps(DEFAULT_TIERS, ensure_ascii=False),
                 "하루 채팅 보상 구간 (채팅수:포인트)", validator=valid_tiers)
register_setting("reward_cumul_each", 10000, "통합 채팅 보너스 — 몇 개마다 (0=끔)", range_=(0, 1_000_000))
register_setting("reward_cumul_points", 5000, "통합 채팅 보너스 — 포인트", range_=(0, 10_000_000))
register_setting("reward_week_min", 1000, "상점 이용 — 주간 최소 채팅", range_=(0, 1_000_000))
register_setting("reward_min_cashout", 9000, "최소 환전 포인트", range_=(0, 100_000_000))
# 🎁 실시간 랜덤 포인트 (채팅 치다가 가중치 랜덤으로 뜸, 2026-11-29 뉴월드 쥐 '랜덤으로 50포씩')
register_setting("reward_random_on", False, "🎁 랜덤 채팅 포인트 켜기")
register_setting("reward_random_pct", 2, "랜덤 포인트 — 채팅당 당첨 확률(%)", range_=(0, 100))
register_setting("reward_random_points", 50, "랜덤 포인트 — 당첨 금액", range_=(0, 10_000_000))
register_setting("reward_random_table", json.dumps([[50, 100]], ensure_ascii=False),
                 "랜덤 포인트 금액·가중치 (포인트:가중치, 고급)", validator=lambda v: valid_weights(v))
register_setting("reward_random_gap", 10, "랜덤 포인트 — 한 사람 당첨 간격(분)", range_=(0, 1440))

RANDOM_MIN_LEN = 2   # 랜덤 당첨 대상 최소 글자 (공백 뺀 길이, 방 chat_min_chars 와 함께 더 큰 쪽)


def valid_weights(v) -> str:
    pairs = parse_weights(v)
    if not pairs:
        raise ValueError("'포인트:가중치' 로 적어 주세요. 예: 50:100 또는 50:80, 100:15, 1000:5")
    return json.dumps(pairs, ensure_ascii=False)


def parse_weights(v) -> list[list[int]]:
    """저장값(JSON)·입력('50:100, 100:20')·리스트 → [[포인트, 가중치], …] (순서 유지)."""
    if isinstance(v, (list, tuple)):
        raw = [list(x) for x in v]
    else:
        s = str(v or "").strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except (ValueError, TypeError):
                raw = []
        else:
            raw = []
            for chunk in s.replace("\n", ",").split(","):
                chunk = chunk.strip()
                if not chunk:
                    continue
                if ":" not in chunk:
                    raise ValueError("'포인트:가중치' 꼴로 적어 주세요 (예: 50:100)")
                a, b = chunk.split(":", 1)
                raw.append([a.strip(), b.strip()])
    out = []
    for item in raw:
        try:
            amt, wt = int(item[0]), int(item[1])
        except (ValueError, TypeError, IndexError):
            raise ValueError("포인트·가중치는 숫자여야 해요 (예: 50:100)")
        if amt < 1 or wt < 1:
            raise ValueError("포인트·가중치는 1 이상이어야 해요")
        out.append([amt, wt])
    return out


def pick_weighted(table: list, rng=None) -> int:
    """가중치 랜덤 추첨 — 각 [포인트, 가중치] 에서 가중치 비율로 포인트 하나 고름."""
    rng = rng or random
    amts = [a for a, _ in table]
    wts = [max(1, w) for _, w in table]
    if not amts:
        return 0
    return int(rng.choices(amts, weights=wts, k=1)[0])


def random_amount(s: dict, rng=None) -> int:
    """당첨 금액 — 기본은 버튼 금액(reward_random_points). 가중치 표가 여러 개면(고급) 가중치 랜덤으로 덮음."""
    table = parse_weights(s.get("reward_random_table"))
    if len(table) > 1:
        return pick_weighted(table, rng)
    return int(s.get("reward_random_points") or 0)


async def cfg(db, chat_id: int) -> dict:
    s = await db.get_settings(chat_id)
    return s


def tier_points(tiers_list: list, chats: int) -> int:
    """하루 채팅 수 → 그 구간 보상 포인트 (채팅수 내림차순 목록에서 첫 걸림)."""
    for mn, pts in tiers_list:
        if chats >= mn:
            return int(pts)
    return 0


# ── 지갑 (별도) ───────────────────────────────────────────
async def balance(db, chat_id: int, user_id: int) -> int:
    row = await db._one("SELECT points FROM reward_points WHERE chat_id=? AND user_id=?", (chat_id, user_id))
    return int(row["points"]) if row else 0


async def _credit(db, chat_id: int, user_id: int, delta: int, kind: str, ref="") -> int:
    """포인트 더하기/빼기 + 원장 기록 (한 db.atomic). 돌려주는 건 바뀐 뒤 잔액."""
    now = int(time.time())

    def fn(cn):
        cn.execute("INSERT INTO reward_points(chat_id, user_id, points, updated) VALUES(?,?,?,?) "
                   "ON CONFLICT(chat_id, user_id) DO UPDATE SET points=reward_points.points+excluded.points, "
                   "updated=excluded.updated", (chat_id, user_id, int(delta), now))
        cn.execute("INSERT INTO reward_ledger(chat_id, user_id, delta, kind, ref, ts) VALUES(?,?,?,?,?,?)",
                   (chat_id, user_id, int(delta), kind, str(ref), now))
        row = cn.execute("SELECT points FROM reward_points WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
        return int(row[0]) if row else 0
    return await db.atomic(fn)


# ── 하루 보상(자정) + 통합 누적 ────────────────────────────
async def grant_daily(svc, chat_id: int, ymd: str, since: int, until: int) -> int:
    """어제 채팅친 사람마다: 구간 보상(하루 1번·reward_daily 로 중복 차단) + 통합 누적 보너스. 한 방=한 db.atomic. 지급 인원 수 반환."""
    db = svc.db
    s = await db.get_settings(chat_id)
    tiers_list = parse_tiers(s.get("reward_daily_tiers"))
    rule = await stats.min_chars(db, chat_id)                 # 5자↑·중복제외·조용한시간 (순위와 똑같이)
    rows = await db.top_chatters(chat_id, since, 100000, until, rule)
    each = int(s.get("reward_cumul_each") or 0)
    cpts = int(s.get("reward_cumul_points") or 0)
    now = int(time.time())

    def fn(cn):
        granted = 0
        for r in rows:
            uid, n = int(r["user_id"]), int(r["n"])
            ins = cn.execute("INSERT OR IGNORE INTO reward_daily(chat_id, user_id, ymd) VALUES(?,?,?)", (chat_id, uid, ymd))
            if ins.rowcount != 1:            # 이미 오늘 받음 → 이 사람 통째로 건너뜀 (하루 보상·누적 둘 다 멱등)
                continue
            add = tier_points(tiers_list, n)
            if add > 0:
                cn.execute("INSERT INTO reward_ledger(chat_id, user_id, delta, kind, ref, ts) VALUES(?,?,?,?,?,?)",
                           (chat_id, uid, add, "daily", ymd, now))
            if each > 0 and cpts > 0:
                row = cn.execute("SELECT total, awarded FROM reward_cumul WHERE chat_id=? AND user_id=?", (chat_id, uid)).fetchone()
                total = (int(row[0]) if row else 0) + n
                awarded = int(row[1]) if row else 0
                new_ms = max(0, total // each - awarded)
                cn.execute("INSERT INTO reward_cumul(chat_id, user_id, total, awarded) VALUES(?,?,?,?) "
                           "ON CONFLICT(chat_id, user_id) DO UPDATE SET total=excluded.total, awarded=excluded.awarded",
                           (chat_id, uid, total, awarded + new_ms))
                if new_ms > 0:
                    add += new_ms * cpts
                    cn.execute("INSERT INTO reward_ledger(chat_id, user_id, delta, kind, ref, ts) VALUES(?,?,?,?,?,?)",
                               (chat_id, uid, new_ms * cpts, "cumul", ymd, now))
            if add > 0:
                cn.execute("INSERT INTO reward_points(chat_id, user_id, points, updated) VALUES(?,?,?,?) "
                           "ON CONFLICT(chat_id, user_id) DO UPDATE SET points=reward_points.points+excluded.points, "
                           "updated=excluded.updated", (chat_id, uid, add, now))
                granted += 1
        return granted
    return await db.atomic(fn)


async def enabled_rooms(db) -> list[int]:
    """적립 켠 방 (설정 JSON 에 reward_enabled 있는 방만 — 핫패스 아님, 자정 1번)."""
    out = []
    for r in await db._all("SELECT chat_id, settings FROM chats WHERE settings LIKE ?", ("%reward_enabled%",)):
        try:
            if json.loads(r["settings"]).get("reward_enabled"):
                out.append(int(r["chat_id"]))
        except (ValueError, TypeError):
            pass
    return out


async def weekly_chats(svc, chat_id: int, user_id: int) -> int:
    """이 사람 최근 7일 채팅 수 (상점 주간 게이트 — 순위와 같은 집계 기준)."""
    since = util.day_start(svc.cfg.tz, 6)
    m = await stats.min_chars(svc.db, chat_id)
    row = await svc.db._one("SELECT COUNT(*) n FROM messages WHERE chat_id=? AND user_id=? AND ts>=? AND is_bot=0 "
                            + count_filter("messages", m), (chat_id, user_id, since, *m.args))
    return int(row["n"]) if row else 0


# ── 상점 품목 ─────────────────────────────────────────────
async def items(db, chat_id: int) -> list:
    return await db._all("SELECT * FROM reward_items WHERE chat_id=? ORDER BY sort, cost, id", (chat_id,))


async def get_item(db, chat_id: int, item_id: int):
    return await db._one("SELECT * FROM reward_items WHERE id=? AND chat_id=?", (item_id, chat_id))


async def add_item(db, chat_id: int, name: str, cost: int, kind: str) -> int | None:
    name = (name or "").strip()[:40]
    if not name or cost <= 0 or kind not in KINDS:
        return None
    n = await db._one("SELECT COUNT(*) c FROM reward_items WHERE chat_id=?", (chat_id,))
    if n and int(n["c"]) >= MAX_ITEMS:
        return None

    def fn(cn):
        cur = cn.execute("INSERT INTO reward_items(chat_id, name, cost, kind, sort, ts) VALUES(?,?,?,?,?,?)",
                         (chat_id, name, int(cost), kind, int(cost), int(time.time())))
        return cur.lastrowid
    return await db.atomic(fn)


async def remove_item(db, chat_id: int, item_id: int) -> bool:
    return bool(await db._write("DELETE FROM reward_items WHERE id=? AND chat_id=?", (item_id, chat_id)))


# ── 환전(구매) ────────────────────────────────────────────
async def why_cant_buy(svc, chat_id: int, user_id: int, item, s: dict) -> str | None:
    """상점 구매 막는 이유(있으면 글, 없으면 None): 꺼짐·최소환전·주간게이트·잔액."""
    if not s.get("reward_enabled"):
        return "적립·상점이 꺼져 있어요."
    bal = await balance(svc.db, chat_id, user_id)
    min_cash = int(s.get("reward_min_cashout") or 0)
    if bal < min_cash:
        return f"환전은 <b>{min_cash:,}p</b> 부터 할 수 있어요. (지금 {bal:,}p)"
    wk_min = int(s.get("reward_week_min") or 0)
    if wk_min > 0 and await weekly_chats(svc, chat_id, user_id) < wk_min:
        return f"상점은 이번 주 채팅 <b>{wk_min:,}개</b> 이상부터예요. (채팅 더 하고 와요)"
    if bal < int(item["cost"]):
        return f"포인트가 모자라요 — {esc_name(item['name'])} <b>{int(item['cost']):,}p</b> (지금 {bal:,}p)"
    return None


async def buy(db, chat_id: int, user_id: int, item) -> tuple[bool, int, int]:
    """즉시 차감 + 주문 생성 (한 db.atomic, 잔액 재확인 — 연타·경쟁 차단). (성공?, 주문 id, 남은 잔액)."""
    cost = int(item["cost"])
    now = int(time.time())

    def fn(cn):
        row = cn.execute("SELECT points FROM reward_points WHERE chat_id=? AND user_id=?", (chat_id, user_id)).fetchone()
        bal = int(row[0]) if row else 0
        if bal < cost:
            return (False, 0, bal)
        cn.execute("UPDATE reward_points SET points=points-?, updated=? WHERE chat_id=? AND user_id=?",
                   (cost, now, chat_id, user_id))
        cn.execute("INSERT INTO reward_ledger(chat_id, user_id, delta, kind, ref, ts) VALUES(?,?,?,?,?,?)",
                   (chat_id, user_id, -cost, "buy", str(item["id"]), now))
        cur = cn.execute("INSERT INTO reward_orders(chat_id, user_id, item_id, name, cost, kind, status, req_ts) "
                         "VALUES(?,?,?,?,?,?, 'pending', ?)",
                         (chat_id, user_id, int(item["id"]), str(item["name"]), cost, str(item["kind"]), now))
        return (True, cur.lastrowid, bal - cost)
    return await db.atomic(fn)


async def mark_order(db, chat_id: int, order_id: int, by_id: int, status: str) -> tuple[bool, int | None]:
    """주문 처리 (done=지급완료 / refunded=반려+포인트 환불). pending 일 때 한 번만. (바뀜?, 신청자 id)."""
    now = int(time.time())

    def fn(cn):
        row = cn.execute("SELECT user_id, cost, status FROM reward_orders WHERE id=? AND chat_id=?",
                         (order_id, chat_id)).fetchone()
        if not row or row[2] != "pending":
            return (False, row[0] if row else None)
        uid, cost = int(row[0]), int(row[1])
        cn.execute("UPDATE reward_orders SET status=?, by_id=?, done_ts=? WHERE id=?", (status, by_id, now, order_id))
        if status == "refunded":
            cn.execute("INSERT INTO reward_points(chat_id, user_id, points, updated) VALUES(?,?,?,?) "
                       "ON CONFLICT(chat_id, user_id) DO UPDATE SET points=reward_points.points+excluded.points, "
                       "updated=excluded.updated", (chat_id, uid, cost, now))
            cn.execute("INSERT INTO reward_ledger(chat_id, user_id, delta, kind, ref, ts) VALUES(?,?,?,?,?,?)",
                       (chat_id, uid, cost, "refund", str(order_id), now))
        return (True, uid)
    return await db.atomic(fn)


async def recent_orders(db, chat_id: int, limit: int = 8) -> list:
    return await db._all(
        "SELECT o.*, u.first_name, u.username FROM reward_orders o LEFT JOIN users u ON u.user_id=o.user_id "
        "WHERE o.chat_id=? ORDER BY o.req_ts DESC LIMIT ?", (chat_id, limit))


async def top_points(db, chat_id: int, limit: int = 10) -> list:
    return await db._all(
        "SELECT p.user_id, p.points, u.first_name, u.username FROM reward_points p "
        "LEFT JOIN users u ON u.user_id=p.user_id WHERE p.chat_id=? AND p.points>0 "
        "ORDER BY p.points DESC, p.user_id LIMIT ?", (chat_id, limit))


def esc_name(s) -> str:
    from .util import esc
    return esc(str(s))


async def prune(db, now: int) -> None:
    """오래된 처리 완료 주문 정리 (90일). 지갑·원장은 남김 (돈 기록)."""
    cut = int(now) - 90 * 86400
    await db._write("DELETE FROM reward_orders WHERE status<>'pending' AND done_ts IS NOT NULL AND done_ts<?", (cut,))
