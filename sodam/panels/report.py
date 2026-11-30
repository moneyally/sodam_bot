"""🚨 신고 접수센터 화면 (그룹 허브, 1:1) + AI 도구. 동작은 sodam/report.py.

m:rpt:<방>            켜기/끄기 · 미처리 신고 목록(열어서 조치) · 📚 전체
AI 도구 report_member(name, reason): [누구나] 멤버 신고 ('쟤 사기꾼이야 신고' · '@아이디 신고해줘').
AI 도구 report_cases(): [관리자] 미처리 신고 목록 요약.
"""
from __future__ import annotations

from .. import menu, report, tools
from ..menu import B, HubItem, PanelCtx, Screen, _back, _kb
from ..permissions import Role, may
from ..util import esc

GUIDE = ("멤버가 <code>.신고 @아이디|ID|답장 사유</code> 로 신고하면 접수번호가 매겨지고, "
         "관리자에게 1:1 로 알려드려요 (방엔 비공개). 아래에서 열어 [🔇 뮤트]·[🚫 밴]·[🚨 수배]·[✖ 반려] 로 처리해요.\n"
         "처리하면 신고한 사람에게도 결과를 알려줘요.")


async def s_rpt(c: PanelCtx) -> Screen:
    svc, cid = c.svc, c.cid
    s = await svc.db.get_settings(cid)
    on = s.get("report_enabled", False)
    n_open = await report.open_count(svc.db, cid)
    cases = await report._cases_page(svc.db, cid, 0, 6, all_=False)
    lines = ["🚨 <b>신고 접수센터</b>", GUIDE, "",
             f"지금: <b>{'켜짐' if on else '꺼짐'}</b> · 미처리 신고 <b>{n_open}건</b>"]
    if cases:
        lines.append("")
        for r in cases:   # 미처리 목록은 글로 보여주고, 열어서 조치는 아래 안내대로 (버튼 카드는 1:1 알림·.신고목록)
            lines.append(f"• <b>#{r['no']}</b> {report.STATUS.get(r['status'], '')} "
                         f"{esc((r['target_name'] or '')[:14])} <code>{r['target_id']}</code> — "
                         f"{esc((r['reason'] or '')[:30])}")
        lines.append("\n열어서 조치(뮤트·밴·수배·반려) 하려면 방에서 <code>.신고목록</code> 을 쳐주세요 (카드가 1:1 로 와요).")
    else:
        lines.append("\n미처리 신고가 없어요.")
    rows = [[B(("✅ " if on else "❌ ") + "신고 접수", f"m:t:{cid}:report_enabled:{0 if on else 1}")],
            _back(cid)]
    return Screen("\n".join(lines), _kb(rows))


# ── AI 도구 ───────────────────────────────────────────────
async def t_report_member(ctx: tools.ToolCtx, a: dict) -> str:
    if not await report.enabled(ctx.svc.db, ctx.chat_id):
        return "이 방은 신고 접수가 꺼져 있음. 그렇게 짧게 안내할 것 (관리자가 ⚙️ 🚨 에서 켤 수 있음)."
    reason = str(a.get("reason", "")).strip()
    if not reason:
        return "신고 사유가 필요함. 무엇 때문에 신고하는지 한 줄로 물어볼 것."
    row, err = await tools._resolve(ctx, str(a.get("name", "")))
    if err:
        return err
    uid, name = row["user_id"], tools._row_name(row)
    rep_name = " ".join(x for x in (ctx.caller.first_name, ctx.caller.last_name) if x) \
        or (f"@{ctx.caller.username}" if ctx.caller.username else str(ctx.caller.id))
    # 답장한 글이 있으면 원글을 증거로 (handlers 가 request_msg 를 넣어 줌)
    from .. import fedban
    reply = getattr(ctx.request_msg, "reply_to_message", None)
    ev, mk, mid = fedban.capture_evidence(reply) if reply else (None, None, None)
    no, msg = await report.create(ctx.svc, ctx.bot, ctx.chat_id, uid, name, ctx.caller.id, rep_name, reason,
                                  evidence=ev, media_kind=mk, media_id=mid)
    if not no:
        return msg + " 그렇게 짧게 안내."
    return (f"{name}님을 신고 접수함 (#{no}, 사유: {reason}). 관리자에게 1:1 로 알렸고, 방엔 비공개임. "
            f"신고한 사람에게 '접수됐어요 (#{no})' 정도로 짧게 답할 것.")


async def t_report_cases(ctx: tools.ToolCtx, a: dict) -> str:
    if not await may(ctx.svc.perms, ctx.bot, ctx.chat_id, ctx.caller.id):
        return "신고 목록은 '사용자 차단' 권한이 있는 관리자만 볼 수 있음. 그렇게 안내."
    rows = await report._cases_page(ctx.svc.db, ctx.chat_id, 0, 10, all_=False)
    if not rows:
        return "미처리 신고가 없음. '지금 처리할 신고가 없어요' 정도로."
    out = [f"미처리 신고 {len(rows)}건:"]
    for r in rows:
        out.append(f"#{r['no']} [{report.STATUS.get(r['status'], r['status'])}] {r['target_name'] or r['target_id']} "
                   f"(ID {r['target_id']}) — {(r['reason'] or '')[:40]}")
    out.append("처리는 ⚙️ 🚨 신고 접수센터 또는 .신고목록 에서. 이 목록을 사람 말로 간단히 전할 것.")
    return "\n".join(out)


menu.register_toggle("report_enabled", "rpt")
menu.register_hub(HubItem(45, "rpt", "🚨 신고 접수센터"))
menu.register_screen("rpt", s_rpt)
tools.register_tool(tools.Tool(
    "report_member",
    "[누구나] 멤버를 신고 접수한다('쟤 사기꾼이야 신고해줘'·'@아이디 신고'·'이 사람 광고 신고 (답장)'). 접수번호가 매겨지고 "
    "관리자에게 1:1 로 알려 검토·조치(뮤트/밴/수배)하게 한다 (방엔 비공개). 사유가 꼭 필요하다. 제재는 직접 하지 말고 이걸로 접수만.",
    {"name": {"type": "string", "description": "신고 대상: @아이디·이름·숫자 ID (답장한 사람이면 그 사람)"},
     "reason": {"type": "string", "description": "신고 사유 (무엇을 했는지)"}},
    ["name", "reason"], t_report_member, Role.MEMBER, where="room", setting="report_enabled"))
tools.register_tool(tools.Tool(
    "report_cases",
    "[관리자] 이 방의 미처리 신고 목록을 본다 ('신고 뭐 들어왔어?'·'미처리 신고 보여줘').",
    {}, [], t_report_cases, Role.ADMIN, where="room"), read_only=True)
