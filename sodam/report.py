"""🚨 신고 접수센터 — 멤버가 다른 멤버를 신고하면 접수번호를 매기고, 관리자가 검토→조치→종료한다.
(2026-11-19 '멤버 신고(@관리자)' 가벼운 버전을 2026-11-30 오너 요청으로 접수번호·검토·조치·종료 흐름으로 업그레이드.)

- 신고: 누구나 `.신고 @아이디|ID|답장 사유`(명령) · 나쁜 글에 답장하며 `@관리자`·`@admin`(그룹 훅) · AI 도구 report_member.
  → 접수번호 부여, '사용자 차단' 권한 관리자에게 1:1 알림(방엔 비공개). 자동 제재 없음.
- 검토·조치: 관리자가 알림 카드에서 [👀 검토][🔇 뮤트][🚫 밴][🚨 수배][✖ 반려]. 조치/반려하면 신고한 사람에게 1:1 '처리됐어요'.
- 수배(fedban)와 짝: [🚨 수배] 는 fedban.add 로 공동 차단 명단에 올리고 방에 수배 카드.
- 같은 사람에 대한 열린 신고가 이미 있으면 새 번호 대신 그 건에 신고자만 더함(도배 방지).
- 개인정보: 관리자 카드엔 신고자 이름을 안 보이고 '신고자 N명'만 (신고자 보호). 신고자 명단은 DB·mod_log 에만.

접수(open) → 검토(reviewing) → 조치(acted) / 반려(closed). 설정 report_enabled(기본 꺼짐 — 멤버가 올리는 거라 방 관리자가 켤 때만).
콜백: rpc(건별 조치 버튼, case.chat_id 로 동작) · rpl(목록 페이징·건 열기, 방ID 를 콜백에 실음).
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, TelegramError

from . import fedban, hooks, incidents, mediastore, persist
from .db import register_schema
from .permissions import may
from .security import strip_unsafe
from .settings import register_setting
from .util import esc, html_plain, user_name

log = logging.getLogger(__name__)

REPORTER_DAILY = 5      # 한 사람 하루 신고 수
REPORTER_GAP = 20       # 같은 사람 연속 신고 간격(초)
LIST_PER_PAGE = 6
OPEN_STATES = ("open", "reviewing")
STATUS = {"open": "🆕 접수", "reviewing": "👀 검토중", "acted": "✅ 조치완료", "closed": "🔒 종료"}
# 나쁜 글에 답장하며 이 말이면 신고 (그룹 훅). '.신고'·'report' 는 commands.c_report_file 가 맡으니 여기선 @관리자 류만 (이중 발화 방지).
TRIGGER = re.compile(r"@관리자|@admin\b", re.I)

# 자동 핑이라 방 관리자가 켤 때만 (2026-11-19 오너 결정, 업그레이드돼도 유지).
register_setting("report_enabled", False, "🚨 신고 접수")

# report_cases.no = 접수번호(자동 증가). clone/슈퍼그룹 이관은 안 함(운영 중 임시 데이터 — 번호 충돌·고아 방지).
register_schema("""
CREATE TABLE IF NOT EXISTS report_cases (
    no          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    target_id   INTEGER NOT NULL,
    target_name TEXT,
    reason      TEXT,
    evidence    TEXT,
    media_kind  TEXT,
    media_id    TEXT,
    status      TEXT NOT NULL DEFAULT 'open',
    action      TEXT,
    handler_id  INTEGER,
    handler_name TEXT,
    ts          INTEGER NOT NULL,
    updated_ts  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS report_cases_chat ON report_cases(chat_id, status, updated_ts);
CREATE INDEX IF NOT EXISTS report_cases_target ON report_cases(chat_id, target_id, status);
CREATE TABLE IF NOT EXISTS report_reporters (
    no            INTEGER NOT NULL,
    reporter_id   INTEGER NOT NULL,
    reporter_name TEXT,
    reason        TEXT,
    ts            INTEGER NOT NULL,
    PRIMARY KEY (no, reporter_id)
);
""")


def _day(svc) -> str:
    return datetime.now(svc.cfg.tz).strftime("%Y-%m-%d")


async def enabled(db, chat_id: int) -> bool:
    s = await db.get_settings(chat_id)
    return bool(s.get("report_enabled", False))


# ── 신고 접수 ─────────────────────────────────────────────
async def create(svc, bot, chat_id: int, target_id: int, target_name: str, reporter_id: int,
                 reporter_name: str, reason: str, *, evidence=None, media_kind=None, media_id=None) -> tuple[int, str]:
    """신고를 접수한다. (접수번호, 신고한 사람에게 보여줄 안내문). 번호 0 = 못 받음(한도·쿨다운 등, 안내문에 이유)."""
    db = svc.db
    if target_id == reporter_id:
        return 0, "자기 자신은 신고할 수 없어요."
    if target_id == bot.id:
        return 0, "봇은 신고할 수 없어요."
    if not await persist.claim(db, f"report_file:{chat_id}:{reporter_id}", REPORTER_GAP):
        return 0, "조금 뒤에 다시 신고해 주세요."
    day = _day(svc)
    if await db.counter(day, chat_id, f"rep_by:{reporter_id}") >= REPORTER_DAILY:
        return 0, f"하루 {REPORTER_DAILY}번까지 신고할 수 있어요. 내일 다시 해주세요."
    reason = (reason or "").strip()[:300]
    now = int(time.time())
    # 같은 사람에 대한 '열린(미처리)' 건이 이미 있으면 그 건에 신고자만 더한다 (도배·중복 접수 방지)
    existing = await db._one(
        "SELECT no FROM report_cases WHERE chat_id=? AND target_id=? AND status IN ('open','reviewing') "
        "ORDER BY no DESC LIMIT 1", (chat_id, target_id))
    await db.bump(day, chat_id, f"rep_by:{reporter_id}")
    if existing:
        no = existing["no"]
        await db._write("INSERT INTO report_reporters(no, reporter_id, reporter_name, reason, ts) "
                        "VALUES(?,?,?,?,?) ON CONFLICT(no, reporter_id) DO UPDATE SET reason=excluded.reason, ts=excluded.ts",
                        (no, reporter_id, reporter_name[:64], reason, now))
        upd = ["updated_ts=?"]
        args: list = [now]
        if reason:          # 최신 사유로 갱신 (원글이 없던 건이면 이번 원글도)
            upd.append("reason=?"); args.append(reason)
        if evidence or media_id:
            upd += ["evidence=COALESCE(evidence, ?)", "media_kind=COALESCE(media_kind, ?)", "media_id=COALESCE(media_id, ?)"]
            args += [(evidence or None), media_kind, media_id]
        args.append(no)
        await db._write(f"UPDATE report_cases SET {', '.join(upd)} WHERE no=?", tuple(args))
        if media_id and media_kind:
            mediastore.remember_soon(bot, db, media_kind, media_id)
        await db.log_mod(chat_id, reporter_id, target_id, "report", f"#{no} 추가 접수: {reason}")
        await notify_admins(svc, bot, no)
        return no, f"🚨 이미 접수된 신고(#{no})에 함께 접수했어요. 관리자가 검토할게요."
    no = await db._write(
        "INSERT INTO report_cases(chat_id, target_id, target_name, reason, evidence, media_kind, media_id, "
        "status, ts, updated_ts) VALUES(?,?,?,?,?,?,?, 'open', ?, ?)",
        (chat_id, target_id, target_name[:64], reason, (evidence or None), media_kind, media_id, now, now))
    await db._write("INSERT INTO report_reporters(no, reporter_id, reporter_name, reason, ts) VALUES(?,?,?,?,?)",
                    (no, reporter_id, reporter_name[:64], reason, now))
    if media_id and media_kind:
        mediastore.remember_soon(bot, db, media_kind, media_id)
    await db.log_mod(chat_id, reporter_id, target_id, "report", f"#{no} 접수: {reason}")
    await notify_admins(svc, bot, no)
    return no, f"🚨 신고가 접수됐어요 (#{no}). 관리자가 검토할게요."


async def get_case(db, no: int) -> dict | None:
    row = await db._one("SELECT * FROM report_cases WHERE no=?", (no,))
    return dict(row) if row else None


async def _reporter_count(db, no: int) -> int:
    row = await db._one("SELECT COUNT(*) AS n FROM report_reporters WHERE no=?", (no,))
    return row["n"] if row else 0


# ── 관리자 알림 (1:1, 비공개) ──────────────────────────────
def case_text(case: dict, reporters: int, *, expanded: bool, tz=None) -> str:
    st = STATUS.get(case["status"], case["status"])
    lines = [f"🚨 <b>신고 #{case['no']}</b> · {st}",
             f"대상: {esc(case.get('target_name') or '')} (ID <code>{case['target_id']}</code>)",
             f"🏷 사유: {esc((case.get('reason') or '').strip()[:200]) or '(없음)'}",
             f"🙋 신고 {reporters}명" + (f" · 📅 {_date(case['ts'], tz)}" if tz else "")]
    if case.get("handler_id"):
        act = esc(case.get("action") or "")
        who = esc(case.get("handler_name") or str(case["handler_id"]))
        lines.append(f"✅ 처리: {who}" + (f" — {act}" if act else ""))
    if expanded:
        lines.append("─────────────")
        ev = case.get("evidence")
        if ev:
            lines.append("📄 <b>신고된 원글</b>:\n" + ev)   # 원글은 이미 HTML(rich_html) 또는 평문
        if case.get("media_id"):
            lines.append("🖼 원본은 아래 [🖼 원본 보기] 로.")
        if not ev and not case.get("media_id"):
            lines.append("(저장된 원글이 없어요)")
    return "\n".join(lines)


def _date(ts, tz) -> str:
    try:
        return datetime.fromtimestamp(ts, tz).strftime("%m/%d %H:%M")
    except Exception:
        return ""


def case_kb(case: dict) -> InlineKeyboardMarkup | None:
    no = case["no"]
    has_ev = bool(case.get("evidence") or case.get("media_id"))
    rows: list[list[InlineKeyboardButton]] = []
    top = []
    if has_ev:
        top.append(InlineKeyboardButton("📄 상세 보기", callback_data=f"rpc:show:{no}"))
    if case.get("media_id"):
        top.append(InlineKeyboardButton("🖼 원본 보기", callback_data=f"rpc:media:{no}"))
    if top:
        rows.append(top)
    if case["status"] in OPEN_STATES:   # 미처리일 때만 조치 버튼
        rows.append([InlineKeyboardButton("🔇 뮤트", callback_data=f"rpc:mute:{no}"),
                     InlineKeyboardButton("🚫 밴", callback_data=f"rpc:ban:{no}"),
                     InlineKeyboardButton("🚨 수배", callback_data=f"rpc:fed:{no}")])
        rows.append([InlineKeyboardButton("👀 검토중", callback_data=f"rpc:rev:{no}"),
                     InlineKeyboardButton("✖ 반려", callback_data=f"rpc:dismiss:{no}")])
    return InlineKeyboardMarkup(rows) if rows else None


async def notify_admins(svc, bot, no: int) -> None:
    case = await get_case(svc.db, no)
    if not case:
        return
    reporters = await _reporter_count(svc.db, no)
    from .anomaly import recipients as _recipients   # 늦게 import (순환 방지) — '사용자 차단' 권한 관리자만
    admins = await _recipients(svc, bot, case["chat_id"])
    if not admins:
        return
    text = case_text(case, reporters, expanded=False, tz=svc.cfg.tz)
    # 방마다 신고 건별로 1:1 알림 하나 (같은 건은 고쳐 갱신, sodam/incidents.py)
    await incidents.open_or_bump(svc, bot, case["chat_id"], "report", no, text, case_kb(case), admins,
                                 sub=case["target_id"], label=case.get("target_name") or "")


async def _notify_reporters(svc, bot, case: dict, outcome: str) -> None:
    """신고한 사람들에게 1:1 로 처리 결과 (막혀 있으면 조용히 건너뜀)."""
    rows = await svc.db._all("SELECT DISTINCT reporter_id FROM report_reporters WHERE no=?", (case["no"],))
    msg = (f"🚨 신고하신 건 (#{case['no']}) 이 처리됐어요: <b>{esc(outcome)}</b>\n"
           f"대상: {esc(case.get('target_name') or '')}")
    for r in rows:
        try:
            await bot.send_message(r["reporter_id"], msg, parse_mode="HTML")
        except (Forbidden, TelegramError):
            pass


# ── 조치 (관리자 버튼, prefix rpc) ────────────────────────
async def _set_status(db, no: int, status: str, *, action: str | None = None,
                      handler_id: int | None = None, handler_name: str | None = None) -> None:
    sets = ["status=?", "updated_ts=?"]
    args: list = [status, int(time.time())]
    if action is not None:
        sets.append("action=?"); args.append(action[:120])
    if handler_id is not None:
        sets += ["handler_id=?", "handler_name=?"]; args += [handler_id, (handler_name or str(handler_id))[:64]]
    args.append(no)
    await db._write(f"UPDATE report_cases SET {', '.join(sets)} WHERE no=?", tuple(args))


async def _rerender(svc, q, no: int) -> None:
    case = await get_case(svc.db, no)
    if not case:
        return
    reporters = await _reporter_count(svc.db, no)
    cur = (getattr(q.message, "text_html", None) or getattr(q.message, "caption_html", None) or "") if q.message else ""
    expanded = "신고된 원글" in cur
    text = case_text(case, reporters, expanded=expanded, tz=svc.cfg.tz)
    try:
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=case_kb(case))
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            try:
                await q.edit_message_text(html_plain(text), reply_markup=case_kb(case))
            except BadRequest:
                pass


async def on_case(svc, bot, q, parts: list) -> None:
    """건별 조치 버튼 (prefix rpc). show/media 는 누구나, 나머지는 '사용자 차단' 권한 관리자만. case.chat_id 로 동작."""
    act = parts[0] if parts else ""
    try:
        no = int(parts[1])
    except (IndexError, ValueError):
        await q.answer("만료된 카드예요.")
        return
    case = await get_case(svc.db, no)
    if not case:
        await q.answer("없어진 신고예요.")
        return
    chat_id, target_id = case["chat_id"], case["target_id"]
    name = case.get("target_name") or f"ID {target_id}"
    reason = (case.get("reason") or "").strip()[:100] or "신고"

    if act in ("show", "hide"):
        reporters = await _reporter_count(svc.db, no)
        text = case_text(case, reporters, expanded=(act == "show"), tz=svc.cfg.tz)
        try:
            await q.edit_message_text(text, parse_mode="HTML", reply_markup=case_kb(case))
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                try:
                    await q.edit_message_text(html_plain(text), reply_markup=case_kb(case))
                except BadRequest:
                    pass
        await q.answer()
        return
    if act == "media":
        if not case.get("media_id"):
            await q.answer("저장된 원본이 없어요.")
            return
        mid = getattr(q.message, "message_id", None)
        try:
            from telegram import ReplyParameters
            await mediastore.send(bot, svc.db, case["media_kind"], q.message.chat_id, case["media_id"],
                                  reply_parameters=ReplyParameters(mid, allow_sending_without_reply=True) if mid else None)
        except mediastore.MediaLost:
            await q.answer("원본이 사라졌어요 (글만 남아 있어요).", show_alert=True)
            return
        except TelegramError:
            await q.answer("원본을 못 불러왔어요.")
            return
        await q.answer()
        return

    # 여기부터는 권한 필요
    if not await may(svc.perms, bot, chat_id, q.from_user.id):
        await q.answer("'사용자 차단' 권한이 있는 관리자만 할 수 있어요.", show_alert=True)
        return
    hname = " ".join(x for x in (getattr(q.from_user, "first_name", ""), getattr(q.from_user, "last_name", "")) if x) \
        or (f"@{q.from_user.username}" if getattr(q.from_user, "username", None) else str(q.from_user.id))

    if act == "rev":
        await _set_status(svc.db, no, "reviewing", handler_id=q.from_user.id, handler_name=hname)
        await _rerender(svc, q, no)
        await q.answer("검토 중으로 표시했어요.")
        return

    if case["status"] not in OPEN_STATES:   # 이미 처리된 건 (다른 관리자가 먼저)
        await q.answer(f"이미 처리된 신고예요 (#{no}).", show_alert=True)
        await _rerender(svc, q, no)
        return

    if act == "dismiss":
        await _set_status(svc.db, no, "closed", action="반려", handler_id=q.from_user.id, handler_name=hname)
        await svc.db.log_mod(chat_id, q.from_user.id, target_id, "report_close", f"#{no} 반려")
        await _rerender(svc, q, no)
        await _notify_reporters(svc, bot, case, "반려(처리 안 함)")
        await q.answer("반려했어요.")
        return

    if act == "mute":
        try:
            await svc.mod.mute(bot, chat_id, target_id, 1440, q.from_user.id, f"신고 #{no}: {reason}")
        except TelegramError as e:
            await q.answer(f"실패: {getattr(e, 'message', str(e))[:80]}", show_alert=True)
            return
        await _set_status(svc.db, no, "acted", action="1일 뮤트", handler_id=q.from_user.id, handler_name=hname)
        await _rerender(svc, q, no)
        await _notify_reporters(svc, bot, case, "1일 채팅 금지(뮤트)")
        await q.answer("🔇 1일 뮤트했어요.")
        return

    if act == "ban":
        try:
            await svc.mod.ban(bot, chat_id, target_id, q.from_user.id, f"신고 #{no}: {reason}")
        except TelegramError as e:
            await q.answer(f"실패: {getattr(e, 'message', str(e))[:80]}", show_alert=True)
            return
        await _set_status(svc.db, no, "acted", action="밴(추방)", handler_id=q.from_user.id, handler_name=hname)
        await _rerender(svc, q, no)
        await _notify_reporters(svc, bot, case, "밴(추방)")
        await q.answer("🚫 밴했어요.")
        return

    if act == "fed":
        if not await svc.paid_features(chat_id):
            await q.answer("수배(공동 차단)는 이용 기간(구독·체험) 중인 방에서만 돼요. 밴은 돼요.", show_alert=True)
            return
        await fedban.add(svc, bot, chat_id, target_id, name, f"신고 #{no}: {reason}", q.from_user.id,
                         evidence=case.get("evidence"), media_kind=case.get("media_kind"),
                         media_id=case.get("media_id"), by_name=name, auto_ban=False)
        await _set_status(svc.db, no, "acted", action="수배 등재", handler_id=q.from_user.id, handler_name=hname)
        await _rerender(svc, q, no)
        await _notify_reporters(svc, bot, case, "수배(공동 차단) 명단 등재")
        await q.answer("🚨 수배 명단에 올렸어요. 밴은 방의 수배 카드에서 정해주세요.")
        return
    await q.answer()


# ── 목록 (관리자, 1:1·허브, prefix rpl) ────────────────────
async def open_count(db, chat_id: int) -> int:
    row = await db._one("SELECT COUNT(*) AS n FROM report_cases WHERE chat_id=? AND status IN ('open','reviewing')",
                        (chat_id,))
    return row["n"] if row else 0


async def _cases_page(db, chat_id: int, offset: int, limit: int, *, all_: bool) -> list:
    where = "chat_id=?" if all_ else "chat_id=? AND status IN ('open','reviewing')"
    return await db._all(f"SELECT * FROM report_cases WHERE {where} ORDER BY updated_ts DESC LIMIT ? OFFSET ?",
                         (chat_id, limit, offset))


async def _total(db, chat_id: int, *, all_: bool) -> int:
    where = "chat_id=?" if all_ else "chat_id=? AND status IN ('open','reviewing')"
    row = await db._one(f"SELECT COUNT(*) AS n FROM report_cases WHERE {where}", (chat_id,))
    return row["n"] if row else 0


async def list_card(svc, chat_id: int, page: int, requester, *, all_: bool = False) -> tuple[str | None, object | None]:
    """신고 목록 카드 (글, 버튼). 비었으면 (None, None). 미처리(기본) 또는 전체. 방ID 를 콜백에 실음(1:1·허브 공용)."""
    db = svc.db
    tot = await _total(db, chat_id, all_=all_)
    kind = "전체" if all_ else "미처리"
    if tot <= 0:
        return None, None
    pages = (tot + LIST_PER_PAGE - 1) // LIST_PER_PAGE
    page = max(0, min(int(page), pages - 1))
    rows = await _cases_page(db, chat_id, page * LIST_PER_PAGE, LIST_PER_PAGE, all_=all_)
    lines = [f"🚨 <b>신고 목록 ({kind})</b> — {tot}건  ({page + 1}/{pages})", ""]
    kb_rows: list[list[InlineKeyboardButton]] = []
    for r in rows:
        reason = esc(html_plain(r["reason"] or ""))[:40]
        st = STATUS.get(r["status"], r["status"])
        lines.append(f"<b>#{r['no']}</b> {st} · {esc(r['target_name'] or '')} <code>{r['target_id']}</code>\n"
                     f"   {reason or '(사유 없음)'}")
        kb_rows.append([InlineKeyboardButton(f"#{r['no']} {esc((r['target_name'] or '')[:10])} 열기",
                                             callback_data=f"rpl:v:{chat_id}:{r['no']}:{requester}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ 이전", callback_data=f"rpl:p:{chat_id}:{page - 1}:{requester}:{int(all_)}"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data=f"rpl:p:{chat_id}:{page}:{requester}:{int(all_)}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("다음 ▶", callback_data=f"rpl:p:{chat_id}:{page + 1}:{requester}:{int(all_)}"))
    kb_rows.append(nav)
    kb_rows.append([InlineKeyboardButton("📋 미처리만" if all_ else "📚 전체 보기",
                                         callback_data=f"rpl:p:{chat_id}:0:{requester}:{0 if all_ else 1}"),
                    InlineKeyboardButton("✖ 닫기", callback_data=f"rpl:x:{requester}")])
    return "\n".join(lines), InlineKeyboardMarkup(kb_rows)


async def on_list(svc, bot, q, parts: list) -> None:
    """목록 버튼 (prefix rpl). p=페이징 · v=건 열기(조치 버튼) · x=닫기. 관리자만."""
    act = parts[0] if parts else ""
    if act == "x":
        req = parts[1] if len(parts) > 1 else ""
        if str(q.from_user.id) != req and not await may(svc.perms, bot, q.message.chat_id, q.from_user.id):
            await q.answer("연 사람 또는 관리자만 닫을 수 있어요.", show_alert=True)
            return
        await q.answer("닫았어요")
        try:
            await q.message.delete()
        except (TelegramError, AttributeError):
            try:
                await q.edit_message_reply_markup(None)
            except (TelegramError, AttributeError):
                pass
        return
    if act == "v" and len(parts) >= 4:
        try:
            chat_id, no = int(parts[1]), int(parts[2])
        except ValueError:
            await q.answer()
            return
        if not await may(svc.perms, bot, chat_id, q.from_user.id):
            await q.answer("'사용자 차단' 권한이 있는 관리자만 볼 수 있어요.", show_alert=True)
            return
        case = await get_case(svc.db, no)
        if not case:
            await q.answer("없어진 신고예요.")
            return
        reporters = await _reporter_count(svc.db, no)
        text = case_text(case, reporters, expanded=True, tz=svc.cfg.tz)
        try:
            await q.edit_message_text(text, parse_mode="HTML", reply_markup=case_kb(case))
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                try:
                    await q.edit_message_text(html_plain(text), reply_markup=case_kb(case))
                except BadRequest:
                    pass
        await q.answer()
        return
    if act == "p" and len(parts) >= 5:
        try:
            chat_id, pg = int(parts[1]), int(parts[2])
        except ValueError:
            await q.answer()
            return
        if not await may(svc.perms, bot, chat_id, q.from_user.id):
            await q.answer("'사용자 차단' 권한이 있는 관리자만 볼 수 있어요.", show_alert=True)
            return
        all_ = len(parts) >= 5 and parts[4] == "1"  # 콜백 rpl:p:방:페이지:요청자:전체 → partition 이 rpl 떼면 parts=[p,방,페이지,요청자,전체] (인덱스 4)
        text, kb = await list_card(svc, chat_id, pg, parts[3], all_=all_)
        if text is None:
            await q.answer("목록이 비었어요.")
            try:
                await q.message.delete()
            except (TelegramError, AttributeError):
                pass
            return
        try:
            await q.edit_message_text(text, parse_mode="HTML", reply_markup=kb)
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                try:
                    await q.edit_message_text(html_plain(text), reply_markup=kb)
                except BadRequest:
                    pass
        await q.answer()
        return
    await q.answer()


# ── 나쁜 글에 답장 + '@관리자' = 신고 (그룹 훅) ──────────────
async def handle(svc, bot, msg, role) -> None:
    """그룹 메시지 훅: 답장 + @관리자/@admin 이면 그 글 올린 사람을 신고 접수 (report_enabled 켠 방만).
    '.신고'·'report' 는 commands.c_report_file 가 맡는다 (훅은 명령보다 먼저 돌아 이중 접수되지 않게 여기선 @관리자 류만)."""
    target = getattr(msg, "reply_to_message", None)
    reporter = getattr(msg, "from_user", None)
    if target is None or reporter is None:
        return
    text = getattr(msg, "text", None) or getattr(msg, "caption", None) or ""
    if not TRIGGER.search(text):
        return
    if not await enabled(svc.db, msg.chat_id):
        return
    reported = getattr(target, "from_user", None)
    if reported is None or reported.id == reporter.id or getattr(reported, "is_bot", False):
        return   # 본인·봇·시스템(익명 채널 등) 글 신고는 무시
    reason = strip_unsafe(TRIGGER.sub("", text).strip())[:200] or "멤버 신고 (@관리자)"
    ev, mk, mid = fedban.capture_evidence(target)   # 신고된 글을 증거로
    no, _ = await create(svc, bot, msg.chat_id, reported.id, user_name(reported), reporter.id,
                         user_name(reporter), reason, evidence=ev, media_kind=mk, media_id=mid)
    if no:
        try:   # 신고자에게 조용히 확인 (방 글은 안 늘림)
            await bot.set_message_reaction(msg.chat_id, msg.message_id, reaction="👀")
        except TelegramError:
            pass


hooks.add_group_message_hook(handle)
hooks.add_callback_handler("rpc", on_case)
hooks.add_callback_handler("rpl", on_list)
