"""🧹 그룹 메시지 청소 화면·명령·AI 도구 (동작은 sodam/roomclean.py).

m:rcl:<방>            지금 상태 + 단계 버튼
m:rclt:<방>[:<번호>]   ⏰ 시간 고르기 (누르면 켜지고 다시 누르면 빠짐, 최대 4개) · ✏️ 직접 입력 = m:in:<방>:rclw
m:rclk:<방>[:<칸>:<값>] 📌 남길 것·알림
m:rclo:<방>           켜기 전 확인 → 토큰 rcl_on · m:rclf:<방> 끄기
m:rcln:<방>           지금 비우기 고르기 → 토큰 rcl_now (new | all)
m:rcls:<방>           비우는 중 멈추기
지우는 일이라 켜기·지금 비우기는 텔레그램 '메시지 삭제' 권한이 있는 관리자만 (누를 때 다시 확인) + 확인 한 번.
"""
from __future__ import annotations

from .. import cards, menu, roomclean, tools
from ..menu import B, HubItem, PanelCtx, Screen
from ..permissions import Role, may
from ..util import esc, fmt_time
from . import log as logpanel

logpanel.ACTIONS.setdefault("room_clean", "🧹 방 비우기 시작")
logpanel.ACTIONS.setdefault("room_clean_done", "🧹 방 비우기 끝")
logpanel.ACTIONS.setdefault("room_clean_set", "🧹 메시지 청소 설정")

PICKS: list[tuple[str, list]] = [
    ("매일 새벽 6시", ["daily", "06:00", None]), ("매일 자정", ["daily", "00:00", None]),
    ("매일 정오", ["daily", "12:00", None]), ("매일 저녁 6시", ["daily", "18:00", None]),
    ("매주 월 새벽 6시", ["weekly", "월 06:00", None]), ("12시간마다", ["interval", None, 720]),
    ("6시간마다", ["interval", None, 360]), ("3시간마다", ["interval", None, 180])]
KEEP = {"keep_pin": ("📌 고정 글 남기기", (0, 1)), "keep_admin": ("👮 관리자 글 남기기", (0, 1)),
        "keep_min": ("🕐 최근 글", (0, 10, 60, 180)), "warn": ("🔔 5분 전 예고", (0, 1)), "notice": ("💬 끝나면 한 줄 알림", (0, 1))}
NEED_RIGHT = "텔레그램 '메시지 삭제' 권한이 있는 관리자만 할 수 있어요."
GONE = "지운 글은 <b>되돌릴 수 없어요</b>. 채팅 순위와 AI 기억은 그대로 남아요."


def _recent(m: int) -> str:
    return "안 남김" if not m else f"{m}분" if m < 60 else f"{m // 60}시간"


def _keeps(cfg: dict) -> str:
    got = [n for k, n in (("keep_pin", "고정 글"), ("keep_admin", "관리자 글")) if cfg[k]]
    if cfg["keep_min"]:
        got.append(f"최근 {_recent(cfg['keep_min'])} 글")
    return "·".join(got) or "없음 (전부 지움)"


async def _ok(c: PanelCtx) -> bool:
    return await may(c.svc.perms, c.bot, c.cid, c.uid, "delete")


async def s_main(c: PanelCtx, toast: str | None = None, alert: bool = False) -> Screen:
    cfg = await roomclean.get(c.svc.db, c.cid)
    j = await roomclean.job(c.svc.db, c.cid)
    lines = ["🧹 <b>그룹 메시지 청소</b>",
             "정한 시간마다 방 메시지를 싹 비워요. 지금 바로 한 번 비울 수도 있어요.", "",
             f"지금: <b>{'✅ 켜짐' if cfg['enabled'] else '❌ 꺼짐'}</b>",
             f"⏰ 시간: <b>{esc(roomclean.labels(cfg))}</b>",
             f"📌 남길 것: <b>{_keeps(cfg)}</b>"]
    if j:
        lines += ["", "🧹 <b>지금 비우는 중</b>" + (f" · {j['deleted']:,}개 지움" if j["exact"] and j["deleted"] else "")]
    elif cfg["result"]:
        lines.append(f"마지막: {fmt_time(cfg['result']['ts'], c.svc.cfg.tz)} · {esc(roomclean.result_line(cfg['result']))}")
    why = await roomclean.problem(c.svc, c.bot, c.cid)
    if why:
        lines += ["", f"⚠️ {esc(why)}"]
    rows = [[B("⏰ 시간 정하기", f"m:rclt:{c.cid}"), B("📌 남길 것·알림", f"m:rclk:{c.cid}")]]
    rows.append([B("⏸ 자동 청소 끄기", f"m:rclf:{c.cid}")] if cfg["enabled"] else [B("✅ 자동 청소 켜기", f"m:rclo:{c.cid}")])
    rows.append([B("⏹ 비우는 거 멈추기", f"m:rcls:{c.cid}")] if j else [B("🧹 지금 한 번 비우기", f"m:rcln:{c.cid}")])
    rows.append(menu._back(c.cid))
    return Screen("\n".join(lines), menu._kb(rows), toast=toast, alert=alert)


async def s_times(c: PanelCtx) -> Screen:
    cfg, toast = await roomclean.get(c.svc.db, c.cid), None
    if c.arg(0).isdecimal() and int(c.arg(0)) < len(PICKS):
        if not await _ok(c):
            return Screen(None, toast=NEED_RIGHT, alert=True)
        name, when = PICKS[int(c.arg(0))]
        try:
            if any(w[:3] == when for w in cfg["whens"]):
                await roomclean.remove_when(c.svc.db, c.cid, when)
                toast = f"{name} 뺐어요"
            else:
                await roomclean.add_when(c.svc.db, c.cid, when)
                toast = f"{name} 넣었어요"
        except ValueError as e:
            return Screen(None, toast=str(e), alert=True)
        cfg = await roomclean.get(c.svc.db, c.cid)
    have = [w[:3] for w in cfg["whens"]]
    rows = menu._chunks([B(("✅ " if w in have else "") + n, f"m:rclt:{c.cid}:{i}") for i, (n, w) in enumerate(PICKS)], 2)
    known = [w for _, w in PICKS]
    for w in have:                                         # 직접 넣은 시간은 눌러서 빼기
        if w not in known:
            rows.append([B(f"✅ {roomclean.label(w)} (눌러서 빼기)",
                           f"m:k:{menu.token(c.svc, c.uid, c.cid, 'rcl_rm', w)}")])
    rows += [[B("✏️ 직접 입력", f"m:in:{c.cid}:rclw")]]
    if cfg["whens"] and not cfg["enabled"]:
        rows.append([B("✅ 이대로 켜기", f"m:rclo:{c.cid}")])
    rows.append(menu._back(c.cid, "rcl"))
    return Screen("⏰ <b>언제 비울까요?</b>\n누르면 켜지고 다시 누르면 빠져요. 4개까지 같이 쓸 수 있어요.\n\n"
                  f"지금: <b>{esc(roomclean.labels(cfg))}</b>", menu._kb(rows), toast=toast)


async def s_keep(c: PanelCtx) -> Screen:
    key, val = c.arg(0), c.arg(1)
    if key in KEEP and val.isdecimal() and int(val) in KEEP[key][1]:
        if not await _ok(c):
            return Screen(None, toast=NEED_RIGHT, alert=True)
        await roomclean.save(c.svc.db, c.cid, **{key: int(val)})
        await c.svc.db.log_mod(c.cid, c.uid, None, "room_clean_set", f"{key}={val}")
    cfg = await roomclean.get(c.svc.db, c.cid)
    rows = [[B(f"{'✅' if cfg[k] else '❌'} {KEEP[k][0]}", f"m:rclk:{c.cid}:{k}:{0 if cfg[k] else 1}")]
            for k in ("keep_pin", "keep_admin")]
    rows.append([B(("✅ " if cfg["keep_min"] == m else "") + ("🕐 최근 글 안 남김" if not m else _recent(m)),
                   f"m:rclk:{c.cid}:keep_min:{m}") for m in KEEP["keep_min"][1]])
    rows += [[B(f"{'✅' if cfg[k] else '❌'} {KEEP[k][0]}", f"m:rclk:{c.cid}:{k}:{0 if cfg[k] else 1}")] for k in ("warn", "notice")]
    rows.append(menu._back(c.cid, "rcl"))
    return Screen("📌 <b>남길 것·알림</b>\n"
                  "• 고정 글 — 고정된 글은 안 지워요\n"
                  "• 관리자 글 — 관리자가 쓴 글과 연결 채널 글은 안 지워요 (봇 글은 지워요)\n"
                  "• 최근 글 — 한창 얘기 중일 때 방금 글까지 사라지지 않게\n"
                  "• 5분 전 예고 — 비우기 전에 방에 미리 알려요\n\n"
                  "입장 확인(캡차)·채널 구독 확인 글은 늘 남겨요. 지우면 그 사람이 못 들어와요.", menu._kb(rows))


async def s_ask_on(c: PanelCtx) -> Screen:
    cfg = await roomclean.get(c.svc.db, c.cid)
    if not cfg["whens"]:
        s = await s_times(PanelCtx(c.svc, c.bot, c.uid, c.cid, []))
        s.toast = "먼저 시간을 골라 주세요"
        return s
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    why = await roomclean.problem(c.svc, c.bot, c.cid)
    if not why and not await c.svc.paid_features(c.cid):
        why = "이용 기간이 끝난 방이라 자동 청소는 못 켜요. 지금 한 번 비우기는 돼요."
    if why:
        return Screen(None, toast=why, alert=True)
    tok = menu.token(c.svc, c.uid, c.cid, "rcl_on", 1)
    first = "" if cfg["floor"] else "\n처음 한 번은 이틀 안 글까지 비워요. 더 옛날 글은 [🧹 지금 한 번 비우기]에서 지울 수 있어요."
    return Screen("🧹 <b>자동 청소를 켤까요?</b>\n"
                  f"⏰ {esc(roomclean.labels(cfg))}\n📌 남길 것: {_keeps(cfg)}\n\n{GONE}{first}",
                  menu._kb([[B("✅ 켜기", f"m:k:{tok}"), B("❌ 취소", f"m:rcl:{c.cid}")]]))


async def t_on(c: PanelCtx, _arg) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    if not (await roomclean.get(c.svc.db, c.cid))["whens"]:
        return await s_main(c, "먼저 시간을 골라 주세요", True)
    await roomclean.turn_on(c.svc.db, c.cid, c.uid)
    await c.svc.db.log_mod(c.cid, c.uid, None, "room_clean_set", "켬")
    return await s_main(c, "✅ 자동 청소를 켰어요")


async def s_off(c: PanelCtx) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    await roomclean.save(c.svc.db, c.cid, enabled=0)
    await c.svc.db.log_mod(c.cid, c.uid, None, "room_clean_set", "끔")
    return await s_main(c, "자동 청소를 껐어요")


async def s_ask_now(c: PanelCtx) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    why = await roomclean.problem(c.svc, c.bot, c.cid)
    if why:
        return Screen(None, toast=why, alert=True)
    cfg = await roomclean.get(c.svc.db, c.cid)
    rows = [[B(label, f"m:k:{menu.token(c.svc, c.uid, c.cid, 'rcl_now', arg)}")] for label, arg in
            (("🧹 지난 청소 뒤 새 글만" if cfg["floor"] else "🧹 이틀 안 글만", "new"), ("🗑 옛날 글까지 전부", "all"))]
    rows.append([B("❌ 취소", f"m:rcl:{c.cid}")])
    return Screen(f"🧹 <b>지금 방을 비울까요?</b>\n📌 남길 것: {_keeps(cfg)}\n\n{GONE}\n"
                  "글이 많으면 몇 분에서 몇 시간 걸려요. 그동안 멈출 수 있어요.", menu._kb(rows))


async def t_now(c: PanelCtx, arg) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    why = await roomclean.start(c.svc, c.bot, c.cid, c.uid, everything=arg == "all")
    return await s_main(c, why or "🧹 비우기 시작했어요", bool(why))


async def s_stop(c: PanelCtx) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    done = await roomclean.stop(c.svc.db, c.cid)
    return await s_main(c, "⏹ 곧 멈춰요" if done else "비우는 중이 아니에요")


async def t_rm(c: PanelCtx, when) -> Screen:
    if not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    await roomclean.remove_when(c.svc.db, c.cid, list(when))
    s = await s_times(PanelCtx(c.svc, c.bot, c.uid, c.cid, []))
    s.toast = "뺐어요"
    return s


async def in_when(c: PanelCtx, msg) -> tuple[bool, str]:
    if not await _ok(c):
        return False, f"❌ {NEED_RIGHT}"
    try:
        whens = roomclean.parse_times(msg.text or "")
        for w in whens:
            await roomclean.add_when(c.svc.db, c.cid, w)
    except ValueError as e:
        return False, f"❌ {e}"
    return True, "✅ " + esc(" · ".join(roomclean.label(w) for w in whens)) + " 넣었어요."


async def _times_plain(c: PanelCtx) -> Screen:
    return await s_times(PanelCtx(c.svc, c.bot, c.uid, c.cid, []))


menu.register_hub(HubItem(25, "rcl", "🧹 그룹 메시지 청소"))
for _code, _fn in (("rcl", s_main), ("rclt", s_times), ("rclk", s_keep), ("rclo", s_ask_on), ("rclf", s_off),
                   ("rcln", s_ask_now), ("rcls", s_stop)):
    menu.register_screen(_code, _fn)
for _act, _fn in (("rcl_on", t_on), ("rcl_now", t_now), ("rcl_rm", t_rm)):
    menu.register_token_action(_act, _fn)
menu.register_input("rclw", "⏰ 언제 비울까요?\n" + roomclean.TIME_HELP, "rclt", in_when, _times_plain)


# ── 방 명령 .방비우기 ──────────────────────────────────────
USAGE = ("🧹 <b>그룹 메시지 청소</b>\n• <code>.방비우기 매일 새벽 6시</code> — 그 시간마다 비우기\n"
         "• <code>.방비우기 지금</code> — 지금 한 번\n• <code>.방비우기 끄기</code> · <code>.방비우기</code>(상태)")


async def _propose(svc, bot, cid: int, user, action: str, whens: list) -> None:
    """방에 확인 카드 (요청한 사람만 · 30분 · 한 번)."""
    cfg = await roomclean.get(svc.db, cid)
    spec = {"op": action, "whens": whens}
    if action == "set":
        head = f"🧹 <b>{esc(' · '.join(roomclean.label(w) for w in whens))}</b> 에 방 메시지를 비울까요?"
    else:
        head = "🧹 <b>지금 방 메시지를 비울까요?</b>" + (" (옛날 글까지 전부)" if action == "all" else "")
    kb = await cards.card(svc, user.id, cid, "room_clean", "rcl_ok", "rcl_no", spec, ok_label="✅ 비우기" if action != "set" else "✅ 켜기")
    await bot.send_message(cid, f"{head}\n📌 남길 것: {_keeps(cfg)}\n{GONE}\n(요청한 {esc(user.first_name)}님만 누를 수 있어요)",
                           parse_mode="HTML", reply_markup=kb)


async def t_card_ok(c: PanelCtx, spec) -> Screen:
    if not isinstance(spec, dict) or not await _ok(c):
        return Screen(None, toast=NEED_RIGHT, alert=True)
    if not await cards.claim(c.svc, spec, "ok"):
        return Screen(None, toast=cards.ALREADY)
    if spec["op"] == "set":
        await roomclean.save(c.svc.db, c.cid, whens=[])    # 말로 정하면 그 시간으로 바꿈 (더하기는 화면에서)
        for w in spec["whens"]:
            await roomclean.add_when(c.svc.db, c.cid, w)
        await roomclean.turn_on(c.svc.db, c.cid, c.uid)
        await c.svc.db.log_mod(c.cid, c.uid, None, "room_clean_set", "켬 " + " · ".join(roomclean.label(w) for w in spec["whens"]))
        text = "✅ 자동 청소를 켰어요 — " + esc(roomclean.labels(await roomclean.get(c.svc.db, c.cid)))
        await cards.pressed(c.svc, c.cid, c.uid, "room_clean", spec, text, done=True)
        return Screen(text, None)
    why = await roomclean.start(c.svc, c.bot, c.cid, c.uid, everything=spec["op"] == "all")
    text = f"못 했어요: {esc(why)}" if why else "🧹 비우기 시작했어요."
    await cards.pressed(c.svc, c.cid, c.uid, "room_clean", spec, text, done=not why)
    return Screen(text, None)


async def t_card_no(c: PanelCtx, spec) -> Screen:
    if not await cards.claim(c.svc, spec, "no"):
        return Screen(None, toast=cards.ALREADY)
    await cards.pressed(c.svc, c.cid, c.uid, "room_clean", spec, "❌ 방 비우기 취소", done=False)
    return Screen("그대로 뒀어요.", None)


menu.register_token_action("rcl_ok", t_card_ok)
menu.register_token_action("rcl_no", t_card_no)


async def _status(svc, cid: int) -> str:
    cfg = await roomclean.get(svc.db, cid)
    res = f"\n마지막: {fmt_time(cfg['result']['ts'], svc.cfg.tz)} · {esc(roomclean.result_line(cfg['result']))}" if cfg["result"] else ""
    return (f"🧹 자동 청소 {'켜짐' if cfg['enabled'] else '꺼짐'} · {esc(roomclean.labels(cfg))}\n남길 것: {_keeps(cfg)}{res}")


async def c_clean(ctx) -> None:
    arg = " ".join(ctx.args).strip()
    svc, cid = ctx.svc, ctx.chat_id
    if not arg or arg in ("상태", "status"):
        return await ctx.reply(await _status(svc, cid) + "\n\n" + USAGE)
    if arg in ("끄기", "꺼", "off", "해제", "중지"):
        await roomclean.save(svc.db, cid, enabled=0)
        await svc.db.log_mod(cid, ctx.user.id, None, "room_clean_set", "끔")
        return await ctx.reply("🧹 자동 청소를 껐어요.")
    if arg in ("멈춰", "멈추기", "그만", "stop"):
        return await ctx.reply("⏹ 곧 멈춰요." if await roomclean.stop(svc.db, cid) else "비우는 중이 아니에요.")
    why = await roomclean.problem(svc, ctx.bot, cid)
    if why:
        return await ctx.reply(f"❌ {esc(why)}")
    if arg in ("지금", "now", "바로", "전부"):
        return await _propose(svc, ctx.bot, cid, ctx.user, "all" if arg == "전부" else "now", [])
    try:
        whens = roomclean.parse_times(arg)
        if len(whens) > roomclean.MAX_WHENS:
            raise ValueError(f"시간은 {roomclean.MAX_WHENS}개까지 정할 수 있어요.")
    except ValueError as e:
        return await ctx.reply(f"❌ {e}")
    await _propose(svc, ctx.bot, cid, ctx.user, "set", whens)


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→panels 순환 피함)."""
    from .. import commands
    if any(c.fn is c_clean for c in commands.COMMANDS):
        return
    cmd = commands.Cmd(("방비우기", "메시지청소", "방청소"), c_clean, Role.ADMIN, usage="[매일 새벽 6시 | 지금 | 전부 | 끄기]",
                       help="정한 시간마다 방 메시지 비우기·지금 비우기", group="관리자", right="delete")
    commands.COMMANDS.append(cmd)
    for name in cmd.names:
        commands._INDEX.setdefault(name.lower(), cmd)


# ── 말로 ('매일 새벽 6시에 방 비워 줘') ─────────────────────
async def t_room_clean(ctx: tools.ToolCtx, a: dict) -> str:
    action, svc, cid = str(a.get("action") or "status"), ctx.svc, ctx.chat_id
    if action == "status":
        return await _status(svc, cid)
    if not await may(svc.perms, ctx.bot, cid, ctx.caller.id, "delete"):
        return "요청한 관리자에게 텔레그램 '메시지 삭제' 권한이 없어서 못 함. 그렇게 짧게 안내할 것."
    if action == "off":
        await roomclean.save(svc.db, cid, enabled=0)
        await svc.db.log_mod(cid, ctx.caller.id, None, "room_clean_set", "끔")
        return "자동 청소를 껐음. 짧게 안내."
    if action == "stop":
        return "곧 멈춤." if await roomclean.stop(svc.db, cid) else "지금 비우는 중이 아님."
    if action not in ("set", "now", "all"):
        return "action 은 status / set / now / all / off / stop 중 하나."
    why = await roomclean.problem(svc, ctx.bot, cid)
    if why:
        return f"못 함: {why} 그대로 짧게 안내."
    whens: list = []
    if action == "set":
        try:
            whens = roomclean.parse_times(str(a.get("when") or ""))
        except ValueError:
            return "시간을 못 읽음. when 은 '매일 06:00' / '매주 월 05:00' / '12시간마다' / '06:00, 18:00' 모양. 시간이 없으면 몇 시에 비울지 물어볼 것."
        if len(whens) > roomclean.MAX_WHENS:
            return f"시간은 {roomclean.MAX_WHENS}개까지. 그렇게 안내."
    await _propose(svc, ctx.bot, cid, ctx.caller, action, whens)
    return "확인 버튼을 보냈음 (아직 안 비움·안 켬). 버튼을 눌러 달라고 짧게."


tools.register_tool(tools.Tool(
    "room_clean",
    "방 메시지 싹 비우기. set=정한 시간마다 자동으로 비우기(when), now=지금 한 번(지난 청소 뒤 글, 처음이면 이틀치), "
    "all=옛날 글까지 지금 전부, off=자동 청소 끄기, stop=비우는 중 멈춤, status=상태. "
    "'매일 새벽 6시에 방 비워줘', '채팅방 싹 지워줘'. 최근 글 몇 개만 지우는 건 room_control purge. set·now·all 은 확인 버튼이 뜸.",
    {"action": {"type": "string", "enum": ["status", "set", "now", "all", "off", "stop"]},
     "when": {"type": "string", "description": "set 일 때: '매일 06:00', '06:00, 18:00', '매주 월 05:00', '12시간마다'"}},
    ["action"], t_room_clean, Role.ADMIN, where="room"), read_only=False)
