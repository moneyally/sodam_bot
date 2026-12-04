"""🎰 배팅내역 조회 (.배팅내역) — 최근 7일, 판별 수식표 + [◀이전][다음▶][✖닫기] 페이징.

2026-12-05 오너(수리남 클론 정산용) '.배팅내역 하면 1주일치 뜨게, 버튼식 이전/다음·닫기·색깔·수식표'.
- 누가: 아무나 (멤버도 남의 것 조회 가능 — 오너 결정). 그룹방 전용.
- 대상: 답장 / @아이디·ID / 이름, 없으면 본인.
- 어디: 방에 공개 (포인트 게임이라 공개 OK). 페이징·닫기는 '요청한 사람'만.
- 데이터: casino_ledger (bet:게임=베팅 · win:게임=당첨/타이 · refund:게임=취소 · bailout=리필) → 판별로 묶음.
  돈은 안 건드림, 읽기 전용. 핵심 로직은 여기, 명령 등록은 handlers 가 import 뒤 register_commands().
"""
from __future__ import annotations

import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError

from .. import commands
from ..util import display_name, esc, html_plain

WEEK = 7 * 86400
PER_PAGE = 10            # 한 페이지 판 수
MAX_FETCH = 4000         # 7일 원장 안전 상한 (너무 많으면 최근치만)
KST = 9 * 3600

# 게임 코드 → 짧은 한글 (reason 'bet:<코드>')
GAME_KO = {
    "baccarat": "바카라", "bactable": "바카라", "blackjack": "블랙잭", "highlow": "하이로우",
    "roulette": "룰렛", "ladder": "사다리", "slot": "슬롯", "dice": "주사위", "oddeven": "홀짝",
    "crash": "그래프", "graph": "그래프", "horse": "경마", "rps": "가위바위보",
}


def _game_ko(code: str) -> str:
    return GAME_KO.get(code, code or "게임")


async def _rounds(db, chat_id: int, uid: int, since: int) -> list[dict]:
    """casino_ledger 를 판별로 묶음 (오래된 순으로 쌓고, 당첨/환불을 같은 게임 열린 베팅에 FIFO 로 붙임)."""
    rows = await db._all(
        "SELECT reason, delta, ts FROM casino_ledger "
        "WHERE chat_id=? AND user_id=? AND ts>=? "
        "AND (reason LIKE 'bet:%' OR reason LIKE 'win:%' OR reason LIKE 'refund:%') "
        "ORDER BY id DESC LIMIT ?", (chat_id, uid, since, MAX_FETCH))
    rows = list(reversed(rows))                      # 오래된 순으로 (짝 맞추기)
    rounds: list[dict] = []
    open_by_game: dict[str, list[int]] = {}          # 게임 → 아직 결과 안 붙은 판 인덱스(FIFO)
    for r in rows:
        reason, delta, ts = r["reason"], int(r["delta"]), int(r["ts"])
        if reason.startswith("bet:"):
            g = reason[4:]
            rounds.append({"ts": ts, "game": g, "bet": -delta, "win": 0, "refunded": False, "done": False})
            open_by_game.setdefault(g, []).append(len(rounds) - 1)
        else:                                        # win: 또는 refund:
            refund = reason.startswith("refund:")
            g = reason.split(":", 1)[1]
            stack = open_by_game.get(g)
            if stack:
                rd = rounds[stack.pop(0)]
                rd["win"] += delta
                rd["refunded"] = rd["refunded"] or refund
                rd["done"] = True
            else:                                    # 베팅이 7일 밖 → 당첨만 홀로
                rounds.append({"ts": ts, "game": g, "bet": 0, "win": delta,
                               "refunded": refund, "done": True})
    for rd in rounds:
        bet, win = rd["bet"], rd["win"]
        rd["net"] = win - bet
        if rd["refunded"] and win == bet:
            rd["result"] = "취소"
        elif win == 0:
            rd["result"] = "패"
        elif win > bet:
            rd["result"] = "승"
        else:
            rd["result"] = "무"                      # 타이 환불(win==bet)
    rounds.reverse()                                 # 최신 먼저
    return rounds


async def _summary(db, chat_id: int, uid: int, since: int) -> dict:
    r = await db._one(
        "SELECT "
        " SUM(CASE WHEN reason LIKE 'bet:%' THEN 1 ELSE 0 END) AS plays,"
        " -SUM(CASE WHEN reason LIKE 'bet:%' THEN delta ELSE 0 END) AS bet,"
        " SUM(CASE WHEN reason LIKE 'win:%' THEN delta ELSE 0 END) AS win,"
        " SUM(CASE WHEN reason LIKE 'bet:%' OR reason LIKE 'win:%' OR reason LIKE 'refund:%' THEN delta ELSE 0 END) AS net,"
        " SUM(CASE WHEN reason='bailout' THEN 1 ELSE 0 END) AS refills,"
        " SUM(CASE WHEN reason='bailout' THEN delta ELSE 0 END) AS refill_sum "
        "FROM casino_ledger WHERE chat_id=? AND user_id=? AND ts>=?", (chat_id, uid, since))
    return {k: int(r[k] or 0) for k in ("plays", "bet", "win", "net", "refills", "refill_sum")} if r else {}


def _table(rounds: list[dict]) -> str:
    """판별 수식표 (<pre> 고정폭, 가로 스크롤). 숫자는 ASCII 라 정렬 맞음, 결과·게임은 줄 끝(한글 정렬 문제 회피)."""
    lines, last_day = [], None
    for rd in rounds:
        t = time.gmtime(rd["ts"] + KST)
        day = time.strftime("%m/%d", t)
        if day != last_day:
            lines.append(f"━ {day} ━")
            last_day = day
        hhmm = time.strftime("%H:%M", t)
        mark = {"승": "✅승", "패": "❌패", "무": "➖무", "취소": "↩취소"}[rd["result"]]
        lines.append(f"{hhmm} {rd['bet']:>12,} {rd['net']:>+13,}  {mark} {_game_ko(rd['game'])}")
    return "<pre>" + esc("\n".join(lines)) + "</pre>"


async def card(svc, chat_id: int, uid: int, name: str, page: int, requester: int):
    """배팅내역 카드 (글, 버튼). 내역 없으면 (None, None)."""
    since = int(time.time()) - WEEK
    rounds = await _rounds(svc.db, chat_id, uid, since)
    s = await _summary(svc.db, chat_id, uid, since)
    if not rounds and not s.get("plays"):
        return None, None
    w = sum(1 for r in rounds if r["result"] == "승")
    d = sum(1 for r in rounds if r["result"] in ("무", "취소"))
    l = sum(1 for r in rounds if r["result"] == "패")
    tot = len(rounds)
    pages = max(1, (tot + PER_PAGE - 1) // PER_PAGE)
    page = max(0, min(int(page), pages - 1))
    chunk = rounds[page * PER_PAGE:(page + 1) * PER_PAGE]

    net = s.get("net", 0)
    head = [
        f"🎰 <b>{esc(name)}</b> 배팅내역 — 최근 7일",
        f"판수 <b>{s.get('plays', 0):,}</b> (✅{w} ➖{d} ❌{l})",
        f"총베팅 {s.get('bet', 0):,} · 총당첨 {s.get('win', 0):,}",
        f"순손익 <b>{net:+,}</b>" + (f" · 리필 {s['refills']}회 {s.get('refill_sum', 0):,}" if s.get("refills") else ""),
    ]
    if len(rounds) >= MAX_FETCH:
        head.append("⚠️ 내역이 많아 최근치만 보여줘요")
    text = "\n".join(head) + "\n" + _table(chunk) + f"\n({page + 1}/{pages}페이지)"

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ 이전", callback_data=f"bh:p:{chat_id}:{uid}:{page - 1}:{requester}", style="primary"))
    nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data=f"bh:p:{chat_id}:{uid}:{page}:{requester}", style="primary"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("다음 ▶", callback_data=f"bh:p:{chat_id}:{uid}:{page + 1}:{requester}", style="primary"))
    rows = [nav] if pages > 1 else []
    rows.append([InlineKeyboardButton("✖ 닫기", callback_data=f"bh:x:{requester}", style="danger")])
    return text, InlineKeyboardMarkup(rows)


async def c_bethist(ctx: commands.CmdCtx) -> None:
    if ctx.chat_id > 0:
        await ctx.reply("그룹방에서 써 주세요. (예: <code>.배팅내역</code> 또는 <code>.배팅내역 @아이디</code>)")
        return
    if ctx.args or (ctx.msg.reply_to_message and ctx.msg.reply_to_message.from_user):
        t = await commands._target(ctx, sanction=False, outside=True)
        if not t:
            return
        uid, name, _ = t
    else:
        uid, name = ctx.user.id, display_name(ctx.user.first_name, ctx.user.last_name, ctx.user.username)
    text, kb = await card(ctx.svc, ctx.chat_id, uid, name, 0, ctx.user.id)
    if not text:
        await ctx.reply(f"🎰 <b>{esc(name)}</b>님은 최근 7일 배팅내역이 없어요.")
        return
    await ctx.reply(text, reply_markup=kb)


async def on_cb(svc, bot, q, parts: list) -> None:
    """배팅내역 버튼 (prefix bh). p=페이징 · x=닫기. 요청한 사람만."""
    act = parts[0] if parts else ""
    if act == "x":
        req = parts[1] if len(parts) > 1 else ""
        if str(q.from_user.id) != req:
            await q.answer("요청한 사람만 닫을 수 있어요.", show_alert=True)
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
    if act == "p" and len(parts) >= 5:
        try:
            chat_id, uid, page = int(parts[1]), int(parts[2]), int(parts[3])
        except ValueError:
            await q.answer()
            return
        if str(q.from_user.id) != parts[4]:
            await q.answer("요청한 사람만 넘길 수 있어요.", show_alert=True)
            return
        row = await svc.db._one("SELECT first_name, last_name, username FROM users WHERE user_id=?", (uid,))
        name = display_name(row["first_name"], row["last_name"], row["username"]) if row else str(uid)
        text, kb = await card(svc, chat_id, uid, name, page, q.from_user.id)
        if not text:
            await q.answer("내역이 없어요.")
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


def register_commands() -> None:
    cmd = commands.Cmd(("배팅내역", "베팅내역", "배팅기록", "베팅기록", "bethistory"), c_bethist,
                       usage="[답장|@아이디|이름]", help="최근 7일 배팅내역 (판별·이전/다음)", group="게임")
    if any(c.fn is cmd.fn for c in commands.COMMANDS):
        return
    commands.COMMANDS.append(cmd)
    for name in cmd.names:
        commands._INDEX.setdefault(name.lower(), cmd)


from .. import hooks  # noqa: E402

hooks.add_callback_handler("bh", on_cb)
