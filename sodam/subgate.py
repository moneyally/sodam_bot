"""📢 채널 구독 필수 (subgate, 선택 기능 — 기본 꺼짐). 2026-10-07 백악관 요청 '채팅 치기 전 채팅 제한 + 구독 확인 버튼·채널 입장 링크'.

켜면 (subgate_mode=on, subgate_channel=@채널 또는 -100… ID):
- 새로 들어온 사람: 그 채널 구독자가 아니면 바로 채팅 금지 + 방에 안내 [📢 채널 들어가기][✅ 구독 확인].
- 이미 있던 사람: 말할 때 구독자가 아니면 그 글을 지우고 채팅 금지 + 같은 안내 (사람당 60초에 한 번).
- [✅ 구독 확인]은 본인만. 텔레그램에 실제로 물어봐서(getChatMember) 구독했으면 채팅 금지 풀고 안내 지움.
관리자·봇관리자·자유 멤버·봇은 제외. 소담이 그 채널 관리자가 아니면(구독 여부를 못 봄) 막지 않고 관리자에게 하루 한 번 알림.
구독 확인된 사람은 30분 캐시 (말할 때마다 텔레그램에 묻지 않게).
"""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, TelegramError

from . import free, hooks, persist
from .db import register_columns, register_schema
from .settings import register_setting
from .util import mention, user_name

if TYPE_CHECKING:
    from .services import Services

log = logging.getLogger(__name__)


def _channel(v) -> str:
    """'@name' · 't.me/name' · '-100…' → 저장 꼴. 아니면 ValueError."""
    t = str(v or "").strip()
    if not t:
        return ""
    m = re.fullmatch(r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,32})/?", t) or re.fullmatch(r"@?([A-Za-z][A-Za-z0-9_]{3,31})", t)
    if m:
        return "@" + m.group(1)
    if re.fullmatch(r"-100\d{6,15}", t):
        return t
    raise ValueError("채널은 @아이디, t.me/아이디 또는 -100으로 시작하는 숫자 ID")


register_setting("subgate_mode", "off", "채널 구독 필수",
                 choices={"off": "off", "끔": "off", "끄기": "off", "on": "on", "켬": "on", "켜기": "on"},
                 choice_labels={"off": "끔", "on": "켬"})
register_setting("subgate_channel", "", "구독할 채널", validator=_channel)
# True(기본) = 입장하자마자 채팅 금지(백악관 요청, 예전 동작) / False = 입장 땐 안 막고 '말할 때' 지우고 안내
# (2026-11-28 뉴월드 '입장하면 바로 막혀서 애들이 떠남 — 채팅 한번 치면 안내 나오게')
register_setting("subgate_on_join", True, "입장하자마자 막기")

# 구독 전 채팅 금지한 사람 기록 → 채널 구독 필수를 끄면(mode off) 틱이 자동으로 풀어 줌
# (예전엔 끄면 '새로 안 막음'만 하고 이미 막은 사람은 그대로라 "off 인데 막힘" 상태로 남았음 — 2026-11-22 오너)
register_schema("""
CREATE TABLE IF NOT EXISTS subgate_blocked (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    ts      INTEGER NOT NULL,
    channel TEXT,
    PRIMARY KEY (chat_id, user_id)
);
""")
# 어느 채널 때문에 막았는지 — 관리자가 채널을 바꾸면 예전 채널로 막아 둔 사람을 풀어 준다.
# (2026-12-22 백악관: 채널을 바꿨는데 12-16 에 예전 채널로 막힌 사람이 그대로 뮤트. 막힌 사람은 글을 못 써서
#  새 채널 안내도 영영 못 봄. 예전 안내 카드의 [채널 들어가기]는 예전 채널을 가리킴.)
register_columns("subgate_blocked", {"channel": "TEXT"})

OK_TTL = 30 * 60      # 구독 확인된 사람 캐시
NAG_GAP = 60          # 같은 사람 안내 간격
MEMBER = ("member", "administrator", "creator", "owner")
_ok: dict[tuple, float] = {}
_nag: dict[tuple, float] = {}


def active(s: dict) -> bool:
    return s.get("subgate_mode") == "on" and bool(s.get("subgate_channel"))


async def subscribed(bot, channel: str, user_id: int) -> bool | None:
    """True/False, 확인 못 하면 None (소담이 채널 관리자가 아님·채널 없음)."""
    target = int(channel) if channel.lstrip("-").isdigit() else channel
    try:
        m = await bot.get_chat_member(target, user_id)
    except BadRequest as e:
        if "user not found" in (e.message or "").lower() or "participant" in (e.message or "").lower():
            return False
        log.warning("subgate check failed %s: %s", channel, e)
        return None
    except (Forbidden, TelegramError) as e:
        log.warning("subgate check failed %s: %s", channel, e)
        return None
    st = getattr(m, "status", "")
    return st in MEMBER or (st == "restricted" and bool(getattr(m, "is_member", False)))


async def link(svc: Services, bot, channel: str) -> str | None:
    if channel.startswith("@"):
        return f"https://t.me/{channel[1:]}"
    key = f"subgate_link:{channel}"
    saved = await svc.db.get_state(0, key)
    if saved:
        return saved
    try:
        url = (await bot.create_chat_invite_link(int(channel), name="sodam 구독 확인")).invite_link
    except TelegramError as e:
        log.warning("subgate link failed %s: %s", channel, e)
        return None
    await svc.db.set_state(0, key, url)
    return url


async def _exempt(svc: Services, bot, chat_id: int, user) -> bool:
    return user.is_bot or await svc.perms.is_admin(bot, chat_id, user.id) or await free.is_free(svc.db, chat_id, user.id)


async def _warn_admins(svc: Services, bot, chat_id: int, channel: str) -> None:
    if not await persist.claim(svc.db, f"subgate_blind:{chat_id}", 86400):
        return
    try:
        await svc.mod.incident(bot, chat_id, "subgate", f"📢 채널 구독 필수가 켜져 있는데 소담이 {channel} 구독 여부를 확인 못 해요.\n"
                               "소담을 그 채널의 <b>관리자</b>로 넣어 주세요. 그 전엔 아무도 막지 않아요.")
    except Exception:
        log.exception("subgate warn failed")


async def _prompt(svc: Services, bot, chat_id: int, user, channel: str) -> None:
    key = (chat_id, user.id)
    if time.monotonic() - _nag.get(key, -1e9) < NAG_GAP:
        return
    _nag[key] = time.monotonic()
    url = await link(svc, bot, channel)
    rows = ([[InlineKeyboardButton("📢 채널 들어가기", url=url)]] if url else []) + \
           [[InlineKeyboardButton("✅ 구독 확인", callback_data=f"sg:{user.id}")]]
    try:
        sent = await bot.send_message(chat_id, f"👋 {mention(user.id, user_name(user))}님, 이 방은 <b>채널 구독</b> 후 채팅할 수 있어요.\n"
                                      "아래 채널에 들어간 뒤 [✅ 구독 확인]을 눌러 주세요.",
                                      parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows))
        await svc.db.set_state(chat_id, f"subgate_msg:{user.id}", sent.message_id)
    except TelegramError as e:
        log.warning("subgate prompt failed %s: %s", chat_id, e)


async def _show_prompt(svc: Services, bot, chat_id: int, user, channel: str, after_greet: bool = False) -> None:
    """구독 안내 카드만 띄움 (뮤트 안 함). after_greet=입장 인사 나간 뒤에."""
    greeter = getattr(svc, "greeter", None)
    busy = getattr(greeter, "busy", None)
    if after_greet and busy is not None and busy(chat_id):
        persist.spawn(_prompt_after_greet(svc, bot, chat_id, user, channel))   # 입장 인사 → 그 아래에 구독 안내
        return
    await _prompt(svc, bot, chat_id, user, channel)


async def _block(svc: Services, bot, chat_id: int, user, channel: str, after_greet: bool = False) -> None:
    try:
        await bot.restrict_chat_member(chat_id, user.id, ChatPermissions.no_permissions())
        await svc.db.log_mod(chat_id, None, user.id, "subgate", f"채널 {channel} 구독 전 채팅 금지")
        await svc.db._write("INSERT OR REPLACE INTO subgate_blocked(chat_id, user_id, ts, channel) VALUES(?, ?, ?, ?)",
                            (chat_id, user.id, int(time.time()), channel))   # 끄거나 채널을 바꾸면 자동으로 풀어 주려고 기록
    except TelegramError as e:
        log.warning("subgate restrict failed %s/%s: %s", chat_id, user.id, e)
    await _show_prompt(svc, bot, chat_id, user, channel, after_greet=after_greet)


async def _prompt_after_greet(svc: Services, bot, chat_id: int, user, channel: str) -> None:
    await svc.greeter.wait_sent(chat_id)
    await _prompt(svc, bot, chat_id, user, channel)


async def check(svc: Services, bot, chat_id: int, user, s: dict) -> bool | None:
    """구독자면 True, 아니면 False, 확인 못 하면 None (막지 않음)."""
    key = (chat_id, user.id)
    if time.monotonic() - _ok.get(key, -1e9) < OK_TTL:
        return True
    got = await subscribed(bot, s["subgate_channel"], user.id)
    if got:
        _ok[key] = time.monotonic()
    elif got is None:
        await _warn_admins(svc, bot, chat_id, s["subgate_channel"])
    return got


async def on_join(svc: Services, bot, chat_id: int, user, s: dict) -> None:
    """handlers.handle_new_member (캡차를 안 띄운 경우) 끝에서."""
    if not active(s) or await _exempt(svc, bot, chat_id, user):
        return
    got = await check(svc, bot, chat_id, user, s)
    if got is False:
        if s.get("subgate_on_join", True):
            await _block(svc, bot, chat_id, user, s["subgate_channel"], after_greet=True)
        else:   # 입장 땐 안 막고 안내 카드만 → 구독 안 하고 채팅하면 그때 gate 가 지우고 막음
            # (NASA '채팅 한번 치면', 2026-12-12 오너 '뮤트 자동 X, 들어오자마자 구독 안내는 뜨게')
            await svc.db.log_mod(chat_id, None, user.id, "subgate_softjoin", "입장 땐 안 막음, 구독 안내만")
            await _show_prompt(svc, bot, chat_id, user, s["subgate_channel"], after_greet=True)
    else:   # 입장 때 구독 여부도 기록 (막은 건 _block 이 'subgate' 로)
        await svc.db.log_mod(chat_id, None, user.id, "subgate_pass" if got else "subgate_unknown",
                             "입장 때 이미 구독" if got else "구독 여부 확인 못 함 (소담이 채널 관리자 아님?)")


async def gate(svc: Services, bot, msg, s: dict) -> bool:
    """그룹 메시지 관리 검사 안에서 (관리자·자유 멤버는 이미 빠짐). 막았으면 True (그 글은 지움)."""
    user = msg.from_user
    if not active(s) or user is None or user.is_bot:
        return False
    if await check(svc, bot, msg.chat_id, user, s) is not False:
        return False
    try:
        await msg.delete()
    except TelegramError:
        pass
    await _block(svc, bot, msg.chat_id, user, s["subgate_channel"])
    return True


async def on_button(svc, bot, q, parts) -> None:
    """[✅ 구독 확인] sg:<사람> — 본인만."""
    uid = int(parts[0]) if parts and parts[0].isdecimal() else 0
    chat_id = q.message.chat_id
    if q.from_user.id != uid:
        await q.answer("본인만 누를 수 있어요.", show_alert=True)
        return
    s = await svc.db.get_settings(chat_id)
    got = await subscribed(bot, s.get("subgate_channel") or "", uid) if active(s) else True
    if got is False:
        await q.answer("아직 구독이 확인 안 돼요. 채널에 들어간 뒤 다시 눌러 주세요.", show_alert=True)
        return
    _ok[(chat_id, uid)] = time.monotonic()
    try:
        await bot.restrict_chat_member(chat_id, uid, ChatPermissions.all_permissions())
    except TelegramError as e:
        log.warning("subgate unrestrict failed %s/%s: %s", chat_id, uid, e)
    await svc.db._write("DELETE FROM subgate_blocked WHERE chat_id=? AND user_id=?", (chat_id, uid))
    await svc.db.log_mod(chat_id, uid, uid, "subgate_ok", "구독 확인")
    await q.answer("✅ 확인됐어요! 이제 채팅할 수 있어요.")
    try:
        await q.message.delete()
    except TelegramError:
        pass


_BLOCK_DETAIL = re.compile(r"채널 (\S+) 구독 전 채팅 금지")


async def _blocked_for(svc: Services, chat_id: int, uid: int, channel: str | None) -> str | None:
    """그 사람을 어느 채널 때문에 막았나. 칸이 생기기 전 기록은 관리 기록('채널 X 구독 전 채팅 금지')에서 찾는다."""
    if channel:
        return channel
    row = await svc.db._one(
        "SELECT detail FROM mod_log WHERE chat_id=? AND target_id=? AND action='subgate' ORDER BY id DESC LIMIT 1",
        (chat_id, uid))
    m = _BLOCK_DETAIL.fullmatch(row["detail"] or "") if row else None
    return m.group(1) if m else None


async def _release(svc: Services, bot, chat_id: int, uid: int) -> None:
    try:
        await bot.restrict_chat_member(chat_id, uid, ChatPermissions.all_permissions())
    except TelegramError as e:
        log.warning("subgate release failed %s/%s: %s", chat_id, uid, e)
    mid = await svc.db.get_state(chat_id, f"subgate_msg:{uid}")
    if mid:
        try:
            await bot.delete_message(chat_id, int(mid))   # 예전 안내 카드 (예전 채널 링크)
        except TelegramError:
            pass
    await svc.db._write("DELETE FROM subgate_blocked WHERE chat_id=? AND user_id=?", (chat_id, uid))


async def release_tick(svc: Services, bot) -> None:
    """구독 필수로 막은 사람을 자동으로 풀어 준다 (30초 틱).
    ① 채널 구독 필수를 끈(mode off) 방 — 전부 (2026-11-22 오너 '수리남 소통방').
    ② 켜져 있지만 채널이 바뀐 방 — 예전 채널 때문에 막힌 사람만 (2026-12-22 백악관). 풀린 사람이 새 채널을 구독 안 했으면
       다음에 말할 때 gate 가 새 채널 안내와 함께 다시 막는다."""
    chats = await svc.db._all("SELECT DISTINCT chat_id FROM subgate_blocked")
    for r in chats:
        chat_id = r["chat_id"]
        s = await svc.db.get_settings(chat_id)
        on = active(s)
        current = s.get("subgate_channel") or ""
        users = await svc.db._all("SELECT user_id, channel FROM subgate_blocked WHERE chat_id=?", (chat_id,))
        freed = 0
        for u in users:
            uid = u["user_id"]
            if on:
                was = await _blocked_for(svc, chat_id, uid, u["channel"])
                if was is None or was == current:
                    continue   # 지금 채널로 막은 사람(또는 모름) — 구독으로 풀어야 함
            await _release(svc, bot, chat_id, uid)
            freed += 1
        if freed:
            await svc.db.log_mod(chat_id, None, None, "subgate_rechannel" if on else "subgate_off",
                                 f"구독 채널이 {current}(으)로 바뀜 → 예전 채널로 막힌 {freed}명 채팅 금지 해제 (말하면 새 채널로 다시 확인)"
                                 if on else f"채널 구독 필수 꺼짐 → {freed}명 채팅 금지 자동 해제")


hooks.add_callback_handler("sg", on_button)
hooks.add_tick_hook(release_tick)
