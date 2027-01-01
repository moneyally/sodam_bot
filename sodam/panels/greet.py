"""✏️ 인사 편집기 (그룹헬프식): 인사말 · 미디어(사진/영상/GIF) · URL 버튼을 각각 수정·보기·삭제, 전체 미리보기.

m:w:<방>            편집기 (그룹 허브에서)
m:wt / m:wm / m:wb  인사말 · 미디어 · URL 버튼 보기 (글자 입력 kind 이름과 같아서 입력 뒤 '⬅️ 메뉴로' 도 여기로)
m:in:<방>:wt|wm|wb  새로 입력 (미디어는 사진·영상·GIF 만 온 메시지도 받음)
m:wd:<방>:t|m|b|c   삭제 확인 → 1회용 토큰(m:k, 권한 새로 확인)
m:wv:<방>:m|all     1:1 로 새 메시지 미리보기 + [🗑 닫기](토큰, 누르면 그 메시지 삭제)

실제 인사는 sodam/greet.py 의 send_greeting 이 보낸다 (미리보기도 같은 함수 → 보이는 그대로 나감).
인사말은 esc() 하고 {names} 자리에만 코드가 멘션을 넣는다. 이름은 AI에게 가지 않는다.
"""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message
from telegram.error import TelegramError

from .. import mediastore, menu
from ..greet import (FALLBACKS, MAX_BUTTONS, button_key, remove_button, MAX_TEMPLATE, MEDIA_TYPES, button_rows, clean_buttons, copy_of, copy_snap,
                     fill, media_of, parse_buttons, add_buttons, button_lines, BUTTON_HELP, rich_template, send_greeting, send_rich, send_snap, snapshot_of,
                     with_names)
from ..menu import B, HubItem, PanelCtx, Route, Screen
from ..util import esc, html_balanced, josa, mention, rich_html, user_name

PARTS = {"t": "📄 인사말", "m": "🖼 미디어", "b": "🔗 URL 버튼", "c": "📋 글 복사 인사"}
MEDIA_OBJ = {"photo": "사진을", "video": "영상을", "animation": "GIF를"}
CLOSE_TTL = 48 * 3600    # 봇은 48시간 지난 메시지를 못 지운다
menu.register_toggle("greet_mention", "w")   # 🏷 이름 태그 켜기/끄기 → 편집기로 다시
menu.register_toggle("greet_reply_bot", "w")  # 🤝 다른 봇 글에 답장으로 인사


def _kb(rows):
    return InlineKeyboardMarkup([r for r in rows if r])


def _back(cid: int) -> list[InlineKeyboardButton]:
    return [B("⬅️ 인사 편집기", f"m:w:{cid}")]


async def _save(c: PanelCtx, detail: str, **values) -> None:
    """바뀐 값만 저장하고 관리 기록에 남긴다."""
    s = await c.svc.db.get_settings(c.cid)
    changed = False
    for key, value in values.items():
        if s.get(key) != value:
            await c.svc.db.set_setting(c.cid, key, value)
            changed = True
    if changed:
        await c.svc.db.log_mod(c.cid, c.uid, None, "setting", detail)


def _has(s: dict, part: str) -> bool:
    return bool({"t": s["greet_template"], "m": media_of(s), "b": clean_buttons(s["greet_buttons"]), "c": copy_of(s)}[part])


# ── 화면 ─────────────────────────────────────────────────
async def s_editor(c: PanelCtx) -> Screen:
    s = await c.svc.db.get_settings(c.cid)
    tpl, media, btns = s["greet_template"], media_of(s), clean_buttons(s["greet_buttons"])
    lines = ["✏️ <b>인사 편집기</b>",
             "새 멤버가 들어오면 (캡차가 켜져 있으면 통과한 뒤) 이렇게 인사해요.",
             "입장 인사: " + ("✅ 켜짐" if s["greet_enabled"] else "❌ 꺼짐 — 🚪 입장·인사에서 켜야 인사해요"), ""]
    if tpl:
        short = tpl if len(tpl) <= 40 else tpl[:40] + "…"
        lines.append(f"📄 인사말: <i>{esc(short)}</i>")
    else:
        lines.append("📄 인사말: 비어 있음 → AI가 매번 새로 써요")
    lines.append(f"🖼 미디어: {MEDIA_TYPES[media[0]] if media else '없음'}")
    lines.append(f"🔗 URL 버튼: {len(btns)}개" if btns else "🔗 URL 버튼: 없음")
    lines.append("🏷 이름 태그: " + ("켜짐 — 새 멤버 이름을 멘션(파란 글씨)으로" if s["greet_mention"]
                                    else "꺼짐 — 멘션 없이 (인사말에 {names} 가 없으면 이름도 안 붙여요)"))
    copied = copy_of(s)
    if copied:
        lines.insert(3, "📋 <b>글 복사 인사: 켜짐</b> — 정해 둔 글을 그대로 복사해서 올려요 (영상·움직이는 이모지·서식 그대로, "
                        "이름 태그 없음). 아래 인사말·미디어·버튼은 원본 글이 지워졌을 때만 써요.\n")
    if s["greet_reply_bot"]:
        lines.append("🤝 봇 글에 답장: 켜짐 — ✅ 믿는 봇이 방금 올린 글(환영 글 등)에 답장으로 인사해요. 그 봇이 인사말을 명령처럼 받아요"
                     + ("" if s["botlink_mode"] != "off" else "\n⚠️ 🤝 다른 봇 연동이 꺼져 있어서 지금은 그냥 인사해요"))
    cid = c.cid
    rows = [[B("📄 인사말 수정" if tpl else "📄 인사말 쓰기", f"m:in:{cid}:wt"), B("👀 보기", f"m:wt:{cid}")]
            + ([B("🗑 삭제", f"m:wd:{cid}:t")] if tpl else []),
            [B("🖼 미디어 바꾸기" if media else "🖼 미디어 추가", f"m:in:{cid}:wm")]
            + ([B("👀 보기", f"m:wm:{cid}"), B("🗑 삭제", f"m:wd:{cid}:m")] if media else []),
            [B("🔗 URL 버튼 수정" if btns else "🔗 URL 버튼 추가", f"m:in:{cid}:wb")]
            + ([B("👀 보기", f"m:wb:{cid}"), B("🗑 삭제", f"m:wbx:{cid}")] if btns else []),
            [B("📋 글 그대로 복사 바꾸기" if copied else "📋 글 그대로 복사해서 인사", f"m:in:{cid}:wc")]
            + ([B("🗑 복사 끄기", f"m:wd:{cid}:c")] if copied else []),
            [B(("✅" if s["greet_mention"] else "❌") + " 이름 태그", f"m:t:{cid}:greet_mention:{0 if s['greet_mention'] else 1}")],
            [B(("✅" if s["greet_reply_bot"] else "❌") + " 봇 글에 답장",
               f"m:t:{cid}:greet_reply_bot:{0 if s['greet_reply_bot'] else 1}")],
            [B("👀 전체 미리보기 (1:1로 받기)", f"m:wv:{cid}:all")],
            [B("⬅️ 뒤로", f"m:g:{cid}")]]
    return Screen("\n".join(lines), _kb(rows))


async def s_text(c: PanelCtx) -> Screen:
    tpl = (await c.svc.db.get_settings(c.cid))["greet_template"]
    if tpl:
        text = (f"📄 <b>인사말</b> ({len(tpl)}자)"
                + (" · ✨ 서식 있음 (인용·굵게 등 그대로)" if rich_template(await c.svc.db.get_settings(c.cid)) else "")
                + f"\n\n<blockquote>{esc(tpl)}</blockquote>\n\n"
                "<code>{names}</code> 자리에 새 멤버 이름(멘션)이 들어가요. "
                "<code>{username}</code> @아이디 · <code>{id}</code> 고유번호 · <code>{time}</code> 들어온 시각도 돼요.")
    else:
        text = ("📄 <b>인사말</b>: 비어 있음\n\n지금은 AI가 방 말투에 맞춰 매번 새로 인사해요.\n"
                f"예: <i>{esc(FALLBACKS[0].replace('{names}', '홍길동'))}</i>\n\n"
                "직접 쓰면 항상 그 글로 인사해요.")
    rows = [[B("✏️ 수정" if tpl else "✏️ 쓰기", f"m:in:{c.cid}:wt")] + ([B("🗑 삭제", f"m:wd:{c.cid}:t")] if tpl else []),
            _back(c.cid)]
    return Screen(text, _kb(rows))


async def s_media(c: PanelCtx) -> Screen:
    media = media_of(await c.svc.db.get_settings(c.cid))
    if media:
        text = (f"🖼 <b>미디어</b>: {MEDIA_TYPES[media[0]]}\n\n"
                "인사말이 이 미디어의 설명으로 붙어서 나가요.\n(설명이 1024자를 넘으면 미디어와 글을 따로 보내요)")
        rows = [[B("📨 1:1로 받아보기", f"m:wv:{c.cid}:m")],
                [B("✏️ 바꾸기", f"m:in:{c.cid}:wm"), B("🗑 삭제", f"m:wd:{c.cid}:m")]]
    else:
        text = "🖼 <b>미디어</b>: 없음\n\n사진·영상·GIF 하나를 인사에 붙일 수 있어요."
        rows = [[B("➕ 추가", f"m:in:{c.cid}:wm")]]
    return Screen(text, _kb(rows + [_back(c.cid)]))


async def s_buttons(c: PanelCtx) -> Screen:
    s = await c.svc.db.get_settings(c.cid)
    btns = clean_buttons(s["greet_buttons"])
    if btns:
        lines = [f"🔗 <b>URL 버튼</b> ({len(btns)}/{MAX_BUTTONS})", ""] + button_lines(s["greet_buttons"])
        lines.append("\n아래가 인사에 붙는 실제 모양이에요 (눌러서 주소 확인 가능). ↳ = 앞 버튼과 같은 줄")
        rows = button_rows(s) + [[B("➕ 버튼 더 넣기", f"m:in:{c.cid}:wb"), B("🗑 골라서 삭제", f"m:wbx:{c.cid}")]]
    else:
        lines = ["🔗 <b>URL 버튼</b>: 없음", "", f"인사 아래에 링크 버튼을 {MAX_BUTTONS}개까지 붙일 수 있어요."]
        rows = [[B("➕ 추가", f"m:in:{c.cid}:wb")]]
    return Screen("\n".join(lines), _kb(rows + [_back(c.cid)]))


# ── 🗑 골라서 지우기 (입장·퇴장 인사 URL 버튼 공통, 2027-01-01 오너 '삭제 누르면 골라서') ──
PICK_KEYS = {"wbx": ("greet_buttons", "w", "wd"), "fwbx": ("farewell_buttons", "fw", "fwd")}   # 화면 → (설정, 뒤로, 전부 삭제)
# 버튼 주소는 글자 그대로 (tests/test_button_args 가 'm:<화면>:…' 칸 수를 코드에서 직접 셈)
PICK_LINK = {"wbx": lambda cid, i, k: f"m:wbx:{cid}:{i}:{k}", "fwbx": lambda cid, i, k: f"m:fwbx:{cid}:{i}:{k}"}


async def s_pick_delete(c: PanelCtx, code: str, toast: str | None = None) -> Screen:
    key, back, all_del = PICK_KEYS[code]
    btns = clean_buttons((await c.svc.db.get_settings(c.cid))[key])
    if not btns:
        screen = await menu.ROUTES[back].handler(c)
        screen.toast = toast or "지울 버튼이 없어요."
        return screen
    lines = [f"🗑 <b>지울 버튼을 누르세요</b> ({len(btns)}개)", "누르면 그 버튼 하나만 바로 지워져요. ↳ = 앞 버튼과 같은 줄", ""]
    lines += button_lines(btns)
    rows = [[B(f"🗑 {i}. {'↳ ' if b[4] else ''}{b[0][:26]}", PICK_LINK[code](c.cid, i - 1, button_key(b)))]
            for i, b in enumerate(btns, 1)]
    rows.append([B("🗑 전부 삭제", f"m:{all_del}:{c.cid}:b"), B("⬅️ 뒤로", f"m:{back}:{c.cid}")])
    return Screen("\n".join(lines), _kb(rows), toast=toast)


def pick_route(code: str):
    async def run(c: PanelCtx) -> Screen:
        """m:<code>:<방> 목록 / m:<code>:<방>:<번호>:<지문> 그 버튼 하나 지우기 (지문이 안 맞으면 지우지 않고 새 목록)."""
        key, _, _ = PICK_KEYS[code]
        raw, fp = c.arg(0), c.arg(1)
        if not raw:
            return await s_pick_delete(c, code)
        btns = clean_buttons((await c.svc.db.get_settings(c.cid))[key])
        idx = int(raw) if raw.isdecimal() else -1
        if not (0 <= idx < len(btns)) or button_key(btns[idx]) != fp:
            return await s_pick_delete(c, code, "목록이 바뀌었어요. 다시 골라 주세요.")
        left = remove_button(btns, idx)
        await _save(c, f"{key}-={btns[idx][0][:30]}", **{key: left})
        return await s_pick_delete(c, code, f"🗑 '{btns[idx][0][:20]}' 지웠어요")
    return run


# ── 미리보기 (1:1 로 새 메시지 + 🗑 닫기) ──────────────────
async def _admin_name(c: PanelCtx) -> str:
    row = await c.svc.db._one("SELECT first_name, last_name, username FROM users WHERE user_id=?", (c.uid,))
    return (user_name(row) if row else "") or "대표님"


async def r_view(c: PanelCtx) -> Screen:
    what = c.arg(0)
    if what not in ("m", "all"):
        return Screen(None)
    s = await c.svc.db.get_settings(c.cid)
    media = media_of(s)
    if what == "m" and not media:
        return Screen(None, toast="붙어 있는 미디어가 없어요.", alert=True)
    ids: list[int] = []  # 보낸 뒤 채운다 → 닫기 버튼이 이 메시지들을 지움
    close = [[B("🗑 닫기", f"m:k:{menu.token(c.svc, c.uid, c.cid, 'w_close', ids, CLOSE_TTL)}")]]
    if what == "m":
        kind, file_id = media
        try:
            sent = [await mediastore.send(c.bot, c.svc.db, kind, c.uid, file_id, reply_markup=InlineKeyboardMarkup(close))]
        except mediastore.MediaLost:
            return Screen(None, toast="붙여 둔 미디어가 사라졌어요 (봇이 바뀐 경우). 🖼 미디어를 다시 넣어 주세요.", alert=True)
        toast = "1:1 로 미디어를 보냈어요 👇"
    elif copy_of(s):
        src = copy_of(s)
        try:
            sent = [await c.bot.copy_message(c.uid, src[0], src[1])]
        except TelegramError:
            snap = copy_snap(s)
            try:
                sent = [await send_snap(c.bot, c.svc.db, c.uid, snap)] if snap else None
            except TelegramError:
                sent = None
            if not sent:
                return Screen(None, toast="복사할 원본 글이 지워졌어요. 📋 글을 다시 정해 주세요.", alert=True)
        sent.append(await c.bot.send_message(c.uid, "👆 입장 인사 미리보기 (글 복사)", reply_markup=InlineKeyboardMarkup(close)))
        toast = "1:1 로 미리보기를 보냈어요 👇"
    else:
        ai = not s["greet_template"]
        tpl = FALLBACKS[0] if ai else s["greet_template"]
        tag = bool(s["greet_mention"])
        name = await _admin_name(c)
        who = mention(c.uid, name) if tag else esc(name)
        demo = {"{id}": f"<code>{c.uid}</code>", "{username}": esc("@" + c.user.username) if getattr(c, "user", None)
                and getattr(c.user, "username", None) else "@아이디", "{time}": "2026-01-01 12:00"}
        rich = None if ai else rich_template(s)
        plain_html = fill(with_names(tpl, tag), who, demo)
        sent = await send_rich(lambda t: send_greeting(c.bot, c.uid, s, t, close, db=c.svc.db),
                               fill(with_names(tpl, tag), who, demo, with_names(rich, tag)) if rich else plain_html, plain_html)
        toast = "1:1 로 미리보기를 보냈어요 👇" + (" (AI 인사는 매번 달라서 예시 문구로 보여드려요)" if ai else "")
    ids.extend(m.message_id for m in sent)
    return Screen(None, toast=toast)


async def t_close(c: PanelCtx, ids) -> Screen:
    for mid in ids if isinstance(ids, list) else []:
        try:
            await c.bot.delete_message(c.uid, mid)
        except TelegramError:
            pass  # 이미 지웠거나 48시간 지남
    return Screen(None, toast="닫았어요.")


# ── 삭제 (확인 → 1회용 토큰) ──────────────────────────────
async def r_ask_delete(c: PanelCtx) -> Screen:
    part = c.arg(0)
    if part not in PARTS:
        return Screen(None)
    if not _has(await c.svc.db.get_settings(c.cid), part):
        screen = await s_editor(c)
        screen.toast = "이미 비어 있어요."
        return screen
    note = {"t": "\n(비우면 AI가 매번 새로 인사해요)", "m": "", "b": "", "c": "\n(끄면 다시 보통 인사로 해요)"}[part]
    tok = menu.token(c.svc, c.uid, c.cid, "w_del", part)
    return Screen(f"{josa(PARTS[part])} 삭제할까요?{note}",
                  _kb([[B("🗑 삭제", f"m:k:{tok}"), B("취소", f"m:w:{c.cid}")]]))


async def t_delete(c: PanelCtx, part) -> Screen:
    if part == "t":
        await _save(c, "greet_template=", greet_template="")
    elif part == "m":
        await _save(c, "greet_media=", greet_media_type="", greet_media_id="")
    elif part == "b":
        await _save(c, "greet_buttons=", greet_buttons=[])
    elif part == "c":
        await _save(c, "greet_copy=", greet_copy=[], greet_copy_snap={})
    screen = await s_editor(c)
    screen.toast = "삭제했어요."
    return screen


# ── 글자·미디어 입력 ──────────────────────────────────────
async def in_text(c: PanelCtx, msg: Message) -> tuple[bool, str]:
    tpl = (msg.text or "").strip()
    if not tpl:
        return False, "인사말은 글자로 보내주세요."
    if len(tpl) > MAX_TEMPLATE:
        return False, f"인사말은 {MAX_TEMPLATE}자까지예요. (보낸 글: {len(tpl)}자)"
    try:
        rich = rich_html(msg)
    except (AttributeError, TypeError):
        rich = None
    if rich and not html_balanced(rich):
        rich = None
    await _save(c, f"greet_template={tpl[:80]}", greet_template=tpl,
                greet_html={"plain": tpl, "html": rich.strip()} if rich else {})
    extra = "" if "{names}" in tpl else "\n(<code>{names}</code> 가 없어서 이름은 맨 앞에 붙여요)"
    if rich:
        extra += "\n✨ 인용·굵게 같은 서식도 그대로 나가요."
    return True, "✅ 인사말을 저장했어요." + extra


async def in_media(c: PanelCtx, msg: Message) -> tuple[bool, str]:
    # GIF 는 document 도 같이 오니까 animation 을 먼저 본다
    if msg.animation:
        kind, file_id = "animation", msg.animation.file_id
    elif msg.photo:
        kind, file_id = "photo", msg.photo[-1].file_id  # 가장 큰 크기
    elif msg.video:
        kind, file_id = "video", msg.video.file_id
    else:
        return False, "사진·영상·GIF 중 하나를 보내주세요. (파일·스티커는 안 돼요)"
    await _save(c, f"greet_media={kind}", greet_media_type=kind, greet_media_id=file_id)
    mediastore.remember_soon(c.bot, c.svc.db, kind, file_id)   # 봇이 바뀌어도 다시 올릴 원본
    note = "\n(같이 보낸 설명은 쓰지 않아요. 인사말은 📄 인사말에서 바꿔요)" if msg.caption else ""
    return True, f"✅ {MEDIA_OBJ[kind]} 인사에 붙였어요." + note


async def save_buttons(c: PanelCtx, msg: Message, key: str) -> tuple[bool, str]:
    """입장·퇴장 인사 URL 버튼 공통 — 예약공지 마법사처럼 보낼 때마다 뒤에 쌓음 ('비우기' 면 다 지움)."""
    s = await c.svc.db.get_settings(c.cid)
    btns, added, err = add_buttons(s[key], msg.text or "", msg.entities)
    if err:
        return False, "❌ " + err
    await _save(c, f"{key}={len(btns)}개 " + ", ".join(b[1] for b in btns[-added:] if added), **{key: btns})
    if not added:
        return True, "🗑 URL 버튼을 다 비웠어요. 새로 보내면 처음부터 쌓여요."
    n_icon = sum(1 for b in btns[-added:] if len(b) >= 3 and b[2])
    extra = (f"\n✨ 프리미엄 이모지 {n_icon}개 붙였어요 (봇 주인이 프리미엄이 아니면 텔레그램이 빼고 보여 줘요)." if n_icon else "")
    return True, (f"✅ 버튼 {added}개 추가 — 지금 <b>{len(btns)}개</b> (최대 {MAX_BUTTONS}개){extra}\n"
                  + "\n".join(button_lines(btns)))


async def in_buttons(c: PanelCtx, msg: Message) -> tuple[bool, str]:
    return await save_buttons(c, msg, "greet_buttons")


async def in_copy(c: PanelCtx, msg: Message) -> tuple[bool, str]:
    """전달(또는 직접 보낸) 글 = 이 1:1 대화의 그 글을 그대로 복사해서 인사. 이 대화에서 글을 지우면 복사가 안 됨."""
    src = msg.reply_to_message or msg        # 이 대화에 이미 있는 글(전달해 둔 글)에 답장해도 됨
    if not (src.text or src.caption or src.photo or src.video or src.animation or src.document):
        return False, "인사로 쓸 글을 이 대화에 전달(forward)하거나, 이미 있는 그 글에 답장으로 아무 말이나 보내 주세요."
    snap = snapshot_of(src)   # 원래 글이 지워지거나 봇이 바뀌어도 같은 글을 올릴 사본
    await _save(c, f"greet_copy={src.message_id}", greet_copy=[msg.chat_id, src.message_id], greet_copy_snap=snap)
    mediastore.remember_soon(c.bot, c.svc.db, snap["kind"], snap["file_id"])
    return True, ("✅ 이 글을 그대로 복사해서 입장 인사로 올려요 (영상·움직이는 이모지·서식·버튼 그대로).\n"
                  "이 대화에서 글을 지워도 저장해 둔 사본으로 같은 글을 올려요 (버튼은 사본엔 없어요).")


# ── 등록 ──────────────────────────────────────────────────
menu.register_hub(HubItem(21, "w", "✏️ 인사 편집기"))
menu.register_screen("w", s_editor)
menu.register_screen("wt", s_text)
menu.register_screen("wm", s_media)
menu.register_screen("wb", s_buttons)
menu.register_route("wd", Route(r_ask_delete))
menu.register_route("wbx", Route(pick_route("wbx")))
menu.register_route("wv", Route(r_view))
menu.register_token_action("w_del", t_delete, fresh=True)
menu.register_token_action("w_close", t_close, need=menu.PUBLIC)  # 자기 1:1 의 미리보기만 지움 (토큰이 사용자에 묶임)

menu.register_input("wt", (
    "📄 새 <b>인사말</b>을 보내주세요. 아래 칸은 자동으로 채워져요:\n"
    "<code>{name}</code> 들어온 사람 이름(멘션) · <code>{username}</code> @아이디 · "
    "<code>{id}</code> 숫자 ID · <code>{time}</code> 들어온 시각\n"
    "예: <code>{name} 님 환영합니다! 🙌\n아이디 {username} · 번호 {id} · 입장 {time}</code>\n"
    f"<code>{{name}}</code> 가 없으면 이름을 맨 앞에 붙여요. (최대 {MAX_TEMPLATE}자)"), "w", in_text, s_editor)
menu.register_input("wm", (
    "🖼 인사에 붙일 <b>사진·영상·GIF</b> 하나를 보내주세요.\n"
    "인사말은 그 미디어의 설명으로 붙어요."), "w", in_media, s_editor, media=True)
menu.register_input("wc", (
    "📋 입장 인사로 <b>그대로 올릴 글</b>을 이 대화에 <b>전달(forward)</b>해 주세요.\n"
    "(이미 이 대화에 전달해 둔 글이면 그 글에 <b>답장</b>으로 아무 말이나 보내도 돼요)\n"
    "다른 봇이 올린 안내 글도 돼요. 영상·움직이는 이모지·서식이 그대로 복사돼요 (이름 태그는 안 붙어요)."),
    "w", in_copy, s_editor, media=True)
menu.register_input("wb", (
    "🔗 입장 인사에 붙일 <b>URL 버튼</b>을 보내주세요.\n" + BUTTON_HELP), "w", in_buttons, s_buttons, keep=True)
