"""🚨 피싱·사칭 인식 (텔레그램 공식 사칭 등). AI 0원 — 신호는 코드가 셈.

계기(2026-12-01): 오너가 '텔레그래프 보안 센터'(글자 사이 투명문자로 "텔레그램 보안센터" 사칭) 피싱 DM 을
소담 1:1 로 전달 → 소담은 그냥 이름 조회만 하고 "피싱"이라곤 안 했다. 클로드가 손으로 추적한 걸 소담도 하게.

부품(신호)+값 틀 — 이름 하나(텔레그램 보안센터)를 박지 말고 **권위 사칭 낱말·협박 낱말·투명문자·외부 버튼**을
점수로 합쳐 가린다 (프레임워크 교훈: 고정 목록 말고 부품 조합). 자동 제재는 없음 — 전달한 사람에게 '피싱이야' 알림만.

1:1 에 전달된 메시지에서 `maybe_warn` 이 돈다(handlers). 피싱이면 네이티브 표 추적카드(util.table_blocks →
announce.send_rich_message) + 경고. 아니면 평소 이름 조회로 넘어감(회귀 0 — 안 걸린 전달은 예전 그대로)."""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field

# 투명·방향 제어 문자 (이름/글 사이에 끼워 필터를 피하는 수법) — 사칭의 가장 강한 신호
_INVISIBLE = "".join(chr(c) for c in (
    0x200b, 0x200c, 0x200d, 0x200e, 0x200f, 0x202a, 0x202b, 0x202c, 0x202d, 0x202e,
    0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0x2066, 0x2067, 0x2068, 0x2069,
    0x206a, 0x206b, 0x206c, 0x206d, 0x206e, 0x206f, 0x3164, 0xfeff, 0x115f, 0x1160, 0x180e, 0xffa0))
_INVIS_RE = re.compile("[" + re.escape(_INVISIBLE) + "]")

# 권위 사칭 낱말 (공식·보안·운영 행세). 넓게 — 실제 요청으로 더함.
_AUTH = ("보안", "센터", "텔레그램", "telegram", "공식", "운영", "관리자", "admin", "support", "서포트",
         "안전", "계정팀", "시스템", "system", "official", "고객센터", "본사", "인증센터", "security", "verify center")
# 협박·제재
_THREAT = ("삭제", "차단", "정지", "제한", "로그아웃", "블록", "block", "delete", "영구", "신고")
# 기한·긴급
_DEADLINE = ("이내", "시간 내", "시간내", "안에", "내에", "까지", "within", "12시간", "24시간", "48시간", "즉시", "지금 바로")
# 인증 유도
_VERIFY = ("인증", "본인확인", "신원", "verify", "활성화", "제한을 해제", "해제해", "확인을 완료")

THRESHOLD = 50   # 점수 이 이상이면 피싱


@dataclass
class Verdict:
    score: int = 0
    reasons: list[str] = field(default_factory=list)

    @property
    def is_phish(self) -> bool:
        return self.score >= THRESHOLD


def clean(s: str) -> str:
    """투명문자·제어문자 빼고 NFKC 정규화 (사칭 이름 복원용)."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if ch not in _INVISIBLE and unicodedata.category(ch)[0] != "C")


def _has(text: str, words) -> bool:
    t = (text or "").lower()
    return any(w in t for w in words)


def scan(name: str = "", text: str = "", *, username: str | None = None, has_button: bool = False) -> Verdict:
    """이름·글·@아이디·버튼 유무 → 피싱 점수. 투명문자+공식사칭+협박/기한+외부버튼을 합산."""
    name = name or ""
    text = text or ""
    cname = clean(name)
    ctext = clean(text)
    v = Verdict()
    invisible = bool(_INVIS_RE.search(name)) or bool(_INVIS_RE.search(text))
    auth = _has(cname, _AUTH)
    threat = _has(ctext, _THREAT)
    deadline = _has(ctext, _DEADLINE)
    verify = _has(ctext, _VERIFY)
    if invisible:
        v.score += 40
        v.reasons.append("이름·글에 투명문자(필터 회피)")
    if auth:
        v.score += 25
        v.reasons.append("공식·보안·운영 사칭 이름")
    if threat and (deadline or verify):
        v.score += 35
        v.reasons.append("협박+기한/인증 요구 (영구삭제·시간 내 인증 등)")
    elif threat:
        v.score += 15
        v.reasons.append("협박 문구")
    if has_button:
        v.score += 20
        v.reasons.append("외부 유도 버튼/링크")
    if auth and not username:
        v.score += 15
        v.reasons.append("공식 사칭인데 @아이디 없음")
    return v


WARN_TEXT = ("⚠️ 텔레그램 공식은 '보안센터·계정 인증' DM 을 보내지 않아요. 100% 피싱이에요.\n"
             "• 버튼·링크 누르지 마세요. 눌렀으면 → 비밀번호·2단계 인증을 바꾸고 활성 세션을 모두 종료하세요.\n"
             "• 그 계정은 신고·차단하면 끝이에요.")


def _has_url_button(msg) -> bool:
    mk = getattr(msg, "reply_markup", None)
    rows = getattr(mk, "inline_keyboard", None) or ()
    return any(getattr(b, "url", None) for row in rows for b in row)


async def _room_activity(db, uid: int) -> str:
    try:
        m = await db._one("SELECT COUNT(*) AS n FROM messages WHERE user_id=?", (uid,))
        r = await db._one("SELECT COUNT(*) AS n FROM members WHERE user_id=?", (uid,))
        msgs = (m["n"] if m else 0) or 0
        rooms = (r["n"] if r else 0) or 0
    except Exception:
        return "모름"
    if not msgs and not rooms:
        return "0 — 소담 방 활동 없음 (순수 1:1 피싱)"
    return f"방 {rooms}개 · 글 {msgs}개"


async def _photos(bot, uid: int):
    try:
        p = await bot.get_user_profile_photos(uid, limit=1)
        return getattr(p, "total_count", None)
    except Exception:
        return None


def _text_card(rows) -> str:
    """리치 표를 못 보낼 때(API 미지원·거절) 글자 폴백."""
    from .util import esc
    body = "\n".join(f"<b>{esc(str(k))}</b>: {esc(str(val))}" for k, val in rows[1:])
    return "🚨 <b>계정 추적</b>\n" + body


async def _send_card(svc, bot, msg, uid, name, username, v: Verdict) -> None:
    from . import accountage, announce, util
    cname = clean(name) or "(이름 없음)"
    invis = bool(_INVIS_RE.search(name or ""))
    rows = [["항목", "내용"],
            ["🚨 판정", "피싱 / 사칭 의심"]]
    if uid:
        rows.append(["ID", str(uid)])
    rows.append(["이름", cname + (" (투명문자 사칭)" if invis else "")])
    rows.append(["@아이디", f"@{username}" if username else "없음"])
    if uid:
        ts, _ = accountage.estimate(uid)
        lt = time.localtime(ts)
        rows.append(["가입시기", f"{lt.tm_year}년 {lt.tm_mon}월경"])
        rows.append(["소담 방 활동", await _room_activity(svc.db, uid)])
        cnt = await _photos(bot, uid)
        if cnt is not None:
            rows.append(["프사", f"{cnt}장 (가짜 로고 주의)" if cnt else "없음"])
    rows.append(["근거", " · ".join(v.reasons) or "사칭 신호"])
    try:
        await announce.send_rich_message(bot, msg.chat_id, util.table_blocks(rows))
    except Exception:
        await msg.reply_text(_text_card(rows), parse_mode="HTML")
    await msg.reply_text(WARN_TEXT)


async def maybe_warn(svc, bot, msg, user) -> bool:
    """1:1 에 전달된 메시지가 피싱이면 네이티브 표 추적카드+경고를 보내고 True.
    피싱 아니면 False → handlers 가 평소 이름 조회로 넘어감 (안 걸린 전달은 예전 그대로)."""
    origin = getattr(msg, "forward_origin", None)
    if origin is None:
        return False
    su = getattr(origin, "sender_user", None)
    if su is not None:
        if getattr(su, "is_bot", False):
            return False
        uid = su.id
        name = ((su.first_name or "") + " " + (su.last_name or "")).strip()
        username = su.username
    elif getattr(origin, "sender_user_name", None):
        uid, name, username = None, origin.sender_user_name, None
    else:
        return False   # 채널 명의 글 등 — 사람 아님
    text = msg.text or msg.caption or ""
    v = scan(name, text, username=username, has_button=_has_url_button(msg))
    if not v.is_phish:
        return False
    await _send_card(svc, bot, msg, uid, name, username, v)
    return True
