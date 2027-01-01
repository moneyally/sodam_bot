"""예약·반복 공지.

관리자가 단계별로 만든다 — 방 안에서(.예약공지 만들기) 또는 1:1 버튼 메뉴(🗓️ 예약공지 → ➕/✏️)에서:
  1) 제목 → 2) 내용 → 3) 사진·영상 → 4) 시간 (매일 09:00 / 매주 월 / 매월 15일 / 반복 120)
  → 5) 고정 → 6) 지난 회차 지우기/쌓기 → 7) 기간·시간대 제한(선택) → 미리보기 → 저장
Draft.ui_chat_id = 대화가 오가는 곳(방 또는 관리자 1:1), Draft.chat_id = 공지를 올릴 방.
drafts 키는 (ui_chat_id, user_id) → 1:1 에선 (uid, uid) 라서 1:1 메시지로 찾을 수 있다.
만드는 동안 오간 메시지는 저장/취소 시 지워서 채팅을 깨끗하게 둔다. 저장할 때 그 방 관리자인지 다시 확인한다.
"""
from __future__ import annotations

import calendar
import json
import logging
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from telegram import (Bot, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, InputFile,
                      InputMediaPhoto, InputMediaVideo, Message)
from telegram.error import BadRequest, TelegramError

from . import mediastore, persist
from .db import register_schema
from .settings import parse_hhmm, register_setting

# 📢 몰림 방지: 같은 방에서 '반복(interval)' 예약공지 여러 개가 같은 시각에 걸려도 한꺼번에
# 쏟아지지 않게 방마다 최소 간격(초). 0=제한 없음. 한 틱엔 방당 1개만 올리고, 미룬 건 오버듀로
# 남아 다음 틱에 → 위상이 자동으로 벌어진다(de-phase). (2026-11-03 뉴월드: 18개가 150분마다 우르르)
register_setting("announce_gap_sec", 120, "예약공지 한 방 최소 간격(초)", range_=(0, 1800),
                 render_fn=lambda v: "제한 없음" if not v else (f"{int(v) // 60}분" if int(v) % 60 == 0 else f"{int(v)}초"))
from .util import banner_spacer, channel_html, esc, html_plain, rich_html, rich_input, rich_of

if TYPE_CHECKING:
    from .services import Services

log = logging.getLogger(__name__)

MAX_PER_CHAT = 120            # 방당 예약공지 수 (2026-10-27 오너 '100개 넘게')
WIZARD_TTL = 600
DAILY_GRACE = 15 * 60          # 정각을 놓쳤을 때(재시작 등) 이 시간 안이면 늦게라도 보냄
MIN_INTERVAL, MAX_INTERVAL = 30, 7 * 1440
CAPTION_LIMIT, TEXT_LIMIT = 1024, 4096
MEDIA_LABEL = {"photo": "사진", "video": "영상", "animation": "GIF", "document": "파일"}
MAX_MEDIA = 10                # 텔레그램 앨범(미디어 그룹) 한 번에 2~10개
GREET_MAX = 20                # 🌅 인사멘트 멘트 풀 최대 개수 (그 시각마다 돌려가며 하나)
ALBUM_KINDS = ("photo", "video")   # 앨범에 섞어 넣을 수 있는 건 사진·영상뿐 (GIF·파일은 한 개만)
KEEP = {"그대로", "유지", "="}
CANCEL = {"취소", ".취소", "/cancel"}


# ── 순수 함수 (테스트 대상) ───────────────────────────────
def extract_media(msg: Message) -> tuple[str | None, str | None]:
    if msg.photo:
        return "photo", msg.photo[-1].file_id
    if msg.video:
        return "video", msg.video.file_id
    if msg.animation:  # GIF 는 document 도 같이 채워져 오므로 먼저 확인
        return "animation", msg.animation.file_id
    if msg.document:
        return "document", msg.document.file_id
    return None, None


def media_json(items: list) -> str | None:
    """여러 장(2개 이상)일 때만 JSON 으로 저장 (한 개·없음은 media_type/media_id 로만 — 단일 경로 그대로)."""
    return json.dumps(items, ensure_ascii=False) if items and len(items) >= 2 else None


def media_items(row) -> list[dict]:
    """예약공지 행에서 미디어 목록을 꺼낸다: 여러 장이면 media_list, 아니면 [첫 장] 또는 []."""
    raw = _col(row, "media_list", None)
    if raw:
        try:
            got = [it for it in json.loads(raw) if isinstance(it, dict) and it.get("id")]
            if got:
                return got
        except (ValueError, TypeError):
            pass
    mid, mt = _col(row, "media_id", None), _col(row, "media_type", None)
    return [{"t": mt, "id": mid}] if mid else []


def _prev_msg_ids(row) -> list[int]:
    """지난 회차에 올린 글 id 들 (앨범이면 전부, 아니면 [첫 글])."""
    raw = _col(row, "last_msg_ids", None)
    if raw:
        try:
            got = [int(x) for x in json.loads(raw) if isinstance(x, int)]
            if got:
                return got
        except (ValueError, TypeError):
            pass
    last = _col(row, "last_msg_id", None)
    return [last] if last else []


_WHEN_DAILY = re.compile(r"^(?:매일|daily)?\s*(\d{1,2}:\d{2})$", re.I)
DAYS = "월화수목금토일"                  # datetime.weekday() 순서
_WHEN_WEEKLY = re.compile(r"^(?:매주\s*((?:[월화수목금토일](?:요일)?[,·\s]*)+)|(평일|주말))\s*(\d{1,2}:\d{2})$")
_WHEN_MONTHLY = re.compile(r"^(?:매월|매달|monthly)\s*(\d{1,2})\s*일?\s*(\d{1,2}:\d{2})$", re.I)
_WHEN_EVERY = re.compile(r"^(?:반복|매|every)\s*(\d+)\s*(분|m|min|시간|h)?(?:\s*마다)?$", re.I)
# 시작 시각 맞춰 반복: '00:15 반복 4시간' · '매일 00:15부터 4시간마다' · '00:15 반복 240' (다른 봇처럼 정렬 발송)
_WHEN_ANCHORED = re.compile(r"^(?:매일\s*)?(\d{1,2}:\d{2})\s*(?:부터)?\s*(?:반복\s*)?(\d+)\s*(분|m|시간|h)?(?:\s*마다)?$", re.I)


def _col(row, name: str, default):
    """예전 DB·테스트 행에 없는 컬럼을 안전하게 (마이그레이션 전/가짜 행 대비)."""
    try:
        v = row[name]
        return default if v is None else v
    except (KeyError, IndexError):
        return default


def parse_when(text: str) -> tuple[str, str | None, int | None]:
    """'매일 09:00' → ('daily','09:00',None) / '반복 120' '반복 2시간' → ('interval',None,120)
    '매주 월 10:00' '매주 월,수,금 10:00' '매주 월요일 10:00' '평일 09:00' '주말 11:00' → ('weekly','월수금 10:00',None)"""
    t = " ".join(text.split())
    m = _WHEN_DAILY.match(t)
    if m:
        return "daily", parse_hhmm(m.group(1)), None
    m = _WHEN_WEEKLY.match(t)
    if m:
        days = {"평일": "월화수목금", "주말": "토일"}.get(m.group(2) or "") or "".join(
            d for d in DAYS if d in (m.group(1) or "").replace("요일", ""))
        return "weekly", f"{days} {parse_hhmm(m.group(3))}", None
    m = _WHEN_MONTHLY.match(t)                        # '매월 15일 09:00' · '매달 1일 10:00' = 매달 그 날짜
    if m:
        day = int(m.group(1))
        if not 1 <= day <= 31:
            raise ValueError("날짜는 1일~31일 사이로 해주세요 (없는 날은 그 달 말일에 올라가요)")
        return "monthly", f"{day} {parse_hhmm(m.group(2))}", None
    m = _WHEN_ANCHORED.match(t)                       # '00:15 반복 4시간' · '매일 00:15부터 4시간마다' = 그 시각 맞춰 반복
    if m:
        minutes = int(m.group(2)) * (60 if (m.group(3) or "").lower() in ("시간", "h") else 1)
        if not MIN_INTERVAL <= minutes <= MAX_INTERVAL:
            raise ValueError(f"반복 간격은 {MIN_INTERVAL}분 ~ {MAX_INTERVAL // 1440}일 사이로 해주세요")
        return "interval", parse_hhmm(m.group(1)), minutes
    m = _WHEN_EVERY.match(t)
    if m:
        minutes = int(m.group(1)) * (60 if (m.group(2) or "").lower() in ("시간", "h") else 1)
        if not MIN_INTERVAL <= minutes <= MAX_INTERVAL:
            raise ValueError(f"반복 간격은 {MIN_INTERVAL}분 ~ {MAX_INTERVAL // 1440}일 사이로 해주세요")
        return "interval", None, minutes
    raise ValueError("한 줄에 <b>하나만</b> 보내세요 (슬래시·'또는' 같이 쓰지 말고):\n"
                     "• 매일 그 시각 한 번: <code>매일 09:00</code>\n"
                     "• 요일: <code>매주 월 10:00</code> · <code>평일 09:00</code>\n"
                     "• 매월 정해진 날: <code>매월 15일 09:00</code>\n"
                     "• 그냥 N 간격: <code>반복 120</code>(분) · <code>반복 3시간</code>\n"
                     "• <b>그 시각 맞춰 반복</b>: <code>00:15 반복 4시간</code> (0시15분·4시15분·8시15분…)")


_WHEN_AFTER = re.compile(r"^(\d+)\s*(분|시간)\s*(?:뒤|후)(?:에)?$")
_WHEN_ONCE = re.compile(r"^(?:(오늘|내일|모레)|(?:(\d{4})[-./])?(\d{1,2})[-./](\d{1,2}))\s*(\d{1,2}:\d{2})$")
# 날짜 없이 시각만 ('11시55분', '23:55', '오후 3시 반', '내일 아침 8시') → 한 번, 지금 이후 가장 가까운 그 시각.
# 오전/오후를 안 말한 12시간제(1~12시)면 h 와 h+12 중 지금 이후 가장 가까운 쪽 (실제 '11시55분에 나한테 보내줘').
_WHEN_AT = re.compile(r"^(?:(오늘|내일|모레)\s*)?(오전|오후|아침|새벽|저녁|밤|낮)?\s*(\d{1,2})\s*(?::|시)\s*(?:(\d{1,2})\s*분?|(반))?\s*(?:에)?$")
_PM = ("오후", "저녁", "밤", "낮")
ONCE_GRACE = 6 * 3600          # 한 번 예약을 놓쳤을 때(재시작 등) 이 안이면 늦게라도 실행


def parse_time(text: str, tz, now_ts: int | None = None) -> tuple[str, str | None, int | None, int | None]:
    """parse_when + 한 번: '30분 뒤' '2시간 후' '오늘 21:00' '내일 09:00' '09-28 09:00' '2026-09-28 09:00'
    → ('once', 'MM-DD HH:MM'(표시용), None, 실행 시각). 나머지는 parse_when (+ None)."""
    t = " ".join(text.split())
    now = datetime.fromtimestamp(now_ts or time.time(), tz)
    m = _WHEN_AFTER.match(t)
    if m:
        minutes = int(m.group(1)) * (60 if m.group(2) == "시간" else 1)
        if not 1 <= minutes <= 30 * 1440:
            raise ValueError("1분 ~ 30일 뒤까지 예약할 수 있어요")
        at = now + timedelta(minutes=minutes)
    elif m := _WHEN_AT.match(t):
        day, ampm, hh = m.group(1), m.group(2), int(m.group(3))
        mm = 30 if m.group(5) else int(m.group(4) or 0)
        if hh > 23 or mm > 59:
            raise ValueError("없는 시각이에요")
        if ampm in _PM and hh < 12:
            hh += 12
        elif ampm in ("오전", "새벽", "아침") and hh == 12:
            hh = 0
        hours = [hh] if ampm or hh == 0 or hh > 12 else [hh % 12, hh % 12 + 12]   # 오전/오후 없으면 둘 다 후보
        days = [("오늘", "내일", "모레").index(day)] if day else [0, 1]
        cands = [(now + timedelta(days=d)).replace(hour=h, minute=mm, second=0, microsecond=0) for d in days for h in hours]
        later = sorted(c for c in cands if c > now)
        if not later:
            raise ValueError("지금보다 뒤의 시각으로 해주세요")
        at = later[0]
    elif m := _WHEN_ONCE.match(t):
        hh, mm = map(int, parse_hhmm(m.group(5)).split(":"))
        if m.group(1):
            at = (now + timedelta(days=("오늘", "내일", "모레").index(m.group(1)))).replace(hour=hh, minute=mm)
        else:
            try:
                at = now.replace(year=int(m.group(2) or now.year), month=int(m.group(3)), day=int(m.group(4)),
                                 hour=hh, minute=mm)
            except ValueError:
                raise ValueError("없는 날짜예요") from None
            if not m.group(2) and at <= now:          # 연도 없이 지난 날짜 = 내년
                at = at.replace(year=at.year + 1)
        at = at.replace(second=0, microsecond=0)
        if not now.timestamp() < at.timestamp() <= now.timestamp() + 366 * 86400:
            raise ValueError("지금보다 뒤의 시각(1년 안)으로 해주세요")
    else:
        return (*parse_when(t), None)
    return "once", at.strftime("%m-%d %H:%M"), None, int(at.timestamp())


def describe_when(kind: str, at_time: str | None, interval_min: int | None) -> str:
    if kind == "once":
        return f"{at_time} 한 번"
    if kind == "daily":
        return f"매일 {at_time}"
    if kind == "weekly":
        days, hhmm = (at_time or " ").split(" ", 1)
        label = {"월화수목금": "평일", "토일": "주말", DAYS: "매일"}.get(days) or "매주 " + "·".join(days)
        return f"{label} {hhmm}"
    if kind == "monthly":
        day, hhmm = (at_time or " ").split(" ", 1)
        return f"매월 {day}일 {hhmm}"
    every = f"{interval_min // 60}시간마다" if interval_min and interval_min % 60 == 0 else f"{interval_min}분마다"
    return f"매일 {at_time}부터 {every}" if at_time else every


def describe_limits(start_ts, end_ts, active_from, active_to, tz) -> str:
    """시작/종료 날짜·시간대 제한을 사람이 읽는 한 줄로 (없으면 '')."""
    parts = []
    if start_ts or end_ts:
        a = datetime.fromtimestamp(start_ts, tz).strftime("%m-%d") if start_ts else "지금"
        b = datetime.fromtimestamp(end_ts, tz).strftime("%m-%d") if end_ts else "계속"
        parts.append(f"📅 {a}~{b}")
    if active_from is not None and active_to is not None:
        parts.append(f"⏰ {active_from}~{active_to}시만")
    return " · ".join(parts)


_LIM_DATE = re.compile(r"(\d{1,2})[-/.](\d{1,2})\s*[~\-]\s*(\d{1,2})[-/.](\d{1,2})")   # 10-01~10-31
_LIM_ONE = re.compile(r"(시작|종료|부터|까지)\s*(\d{1,2})[-/.](\d{1,2})")                # 시작 10-01 / 종료 10-31
_LIM_HOUR = re.compile(r"(\d{1,2})\s*시\s*[-~]\s*(\d{1,2})\s*시?|(\d{1,2})\s*~\s*(\d{1,2})")  # 9시~18시 / 9~18 ('-'는 날짜라 시엔 ~만)


def parse_limits(text: str, tz, now_ts: int | None = None):
    """'10-01~10-31' 기간 · '9시~18시' 시간대 (줄·쉼표로 여럿) → (start_ts, end_ts, active_from, active_to).
    날짜 범위와 시간대 둘 다 넣을 수 있다. 하나도 못 읽으면 ValueError."""
    now = datetime.fromtimestamp(now_ts or time.time(), tz)
    start_ts = end_ts = active_from = active_to = None
    found = False

    def md_ts(mon: int, day: int, *, end: bool):
        if not (1 <= mon <= 12 and 1 <= day <= 31):
            raise ValueError("없는 날짜예요 (월·일을 확인해 주세요)")
        year = now.year if (mon, day) >= (now.month, now.day) else now.year + 1   # 지난 날짜 = 내년
        day = min(day, calendar.monthrange(year, mon)[1])
        t = now.replace(year=year, month=mon, day=day, hour=23 if end else 0,
                        minute=59 if end else 0, second=59 if end else 0, microsecond=0)
        return int(t.timestamp())

    for part in re.split(r"[\n,]+", text):
        part = part.strip()
        if not part or part in KEEP:
            continue
        if m := _LIM_DATE.search(part):
            start_ts = md_ts(int(m.group(1)), int(m.group(2)), end=False)
            end_ts = md_ts(int(m.group(3)), int(m.group(4)), end=True)
            found = True
        elif m := _LIM_ONE.search(part):
            ts = md_ts(int(m.group(2)), int(m.group(3)), end=m.group(1) in ("종료", "까지"))
            if m.group(1) in ("종료", "까지"):
                end_ts = ts
            else:
                start_ts = ts
            found = True
        elif m := _LIM_HOUR.search(part):
            a, b = int(m.group(1) or m.group(3)), int(m.group(2) or m.group(4))
            if not (0 <= a <= 23 and 0 <= b <= 24) or a == b:
                raise ValueError("시간대는 0~23시 사이·시작≠끝 으로 해주세요 (예: 9시~18시)")
            active_from, active_to = a, b % 24
            found = True
        else:
            raise ValueError("기간은 <code>10-01~10-31</code>, 시간대는 <code>9시~18시</code> 모양으로 보내주세요.")
    if not found:
        raise ValueError("기간·시간대를 못 읽었어요. <code>10-01~10-31</code> 또는 <code>9시~18시</code>")
    if start_ts and end_ts and end_ts <= start_ts:
        raise ValueError("종료일이 시작일보다 빨라요.")
    return start_ts, end_ts, active_from, active_to


def _within_limits(row, now_ts: int, tz) -> bool:
    """유효 기간(start_ts~end_ts)·하루 시간대(active_from~active_to) 안인지. 없으면 늘 True."""
    s, e = _col(row, "start_ts", None), _col(row, "end_ts", None)
    if (s and now_ts < s) or (e and now_ts > e):
        return False
    af, at = _col(row, "active_from", None), _col(row, "active_to", None)
    if af is not None and at is not None:
        hr = datetime.fromtimestamp(now_ts, tz).hour
        inside = af <= hr < at if af < at else (hr >= af or hr < at)   # 자정 넘김 (22~6) 지원
        if not inside:
            return False
    return True


def is_due(row, now_ts: int, tz) -> bool:
    if not row["enabled"]:
        return False
    if row["kind"] == "once":
        return row["last_sent"] is None and 0 <= now_ts - (row["at_ts"] or 0) < ONCE_GRACE
    if not _within_limits(row, now_ts, tz):                   # 기간·시간대 밖 (once 는 at_ts 로 이미 정해져 제외)
        return False
    if row["kind"] in ("daily", "weekly"):
        days, _, hhmm = row["at_time"].rpartition(" ")          # weekly: '월수금 10:00' · daily: '10:00'
        hh, mm = map(int, hhmm.split(":"))
        now = datetime.fromtimestamp(now_ts, tz)
        if days and DAYS[now.weekday()] not in days:
            return False
        sched = int(now.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp())
        if not 0 <= now_ts - sched < DAILY_GRACE:
            return False
        return row["last_sent"] is None or row["last_sent"] < sched
    if row["kind"] == "monthly":
        day_s, _, hhmm = row["at_time"].rpartition(" ")         # '15 09:00'
        target, (hh, mm) = int(day_s), map(int, hhmm.split(":"))
        now = datetime.fromtimestamp(now_ts, tz)
        last_day = calendar.monthrange(now.year, now.month)[1]
        if now.day != min(target, last_day):                    # 31일 지정 + 30일 달 = 말일에
            return False
        sched = int(now.replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp())
        if not 0 <= now_ts - sched < DAILY_GRACE:
            return False
        return row["last_sent"] is None or row["last_sent"] < sched
    interval_min = row["interval_min"] or MAX_INTERVAL
    anchor = row["at_time"]                                    # interval + 시작 시각 = 그 시각 맞춰 정렬 발송 (00:15 → 00:15·04:15·…)
    if anchor:
        hh, mm = map(int, anchor.split(":"))
        now = datetime.fromtimestamp(now_ts, tz)
        base = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if base.timestamp() > now_ts:                         # 오늘 그 시각 아직 안 지남 → 어제 시각부터 세어 칸 맞춤
            base -= timedelta(days=1)
        step = interval_min * 60
        slot = int(base.timestamp()) + ((now_ts - int(base.timestamp())) // step) * step
        if not 0 <= now_ts - slot < DAILY_GRACE:
            return False
        return row["last_sent"] is None or row["last_sent"] < slot
    return now_ts - (row["last_sent"] or 0) >= interval_min * 60


_EMOJI_TAG = re.compile(r'<tg-emoji emoji-id="([^"]+)">(.*?)</tg-emoji>', re.S)


async def _emoji_sendable(bot: Bot, chat_id: int, html: str) -> bool:
    """html 한 덩이를 조용히 보냈다 지워서 '봇이 보낼 수 있는지' 확인 (못 보내는 커스텀 이모지 탐지용)."""
    try:
        m = await bot.send_message(chat_id, html, parse_mode="HTML", disable_notification=True)
    except BadRequest:
        return False                       # Document_invalid 등 = 못 보냄
    except TelegramError:
        return True                        # 네트워크·1:1 막힘 등 = 판정 불가 → 통과로 봄
    try:
        await bot.delete_message(chat_id, m.message_id)
    except TelegramError:
        pass
    return True


async def unsendable_emojis(bot: Bot, test_chat: int | None, text_html: str) -> list[tuple[str, int]]:
    """공지 글에서 '봇이 못 올리는' 커스텀 이모지를 (보이는 글자, 줄번호) 목록으로. 없으면 [].
    getCustomEmojiStickers 로는 못 거른다(삭제·특수 이모지도 조회는 '살아있음' 으로 나옴, 2026-10-27 실측:
    죽은 💎 가 조회엔 있는데 send 는 Document_invalid) → 관리자 1:1 로 실제 보냈다 지워서 확인."""
    pairs = _EMOJI_TAG.findall(text_html or "")
    if not pairs or not test_chat:
        return []
    uniq: dict[str, str] = {}
    for eid, ch in pairs:
        uniq.setdefault(eid, ch)
    whole = "".join(f'<tg-emoji emoji-id="{i}">{c}</tg-emoji>' for i, c in uniq.items())
    if await _emoji_sendable(bot, test_chat, whole):
        return []                          # 통째로 OK → 문제 없음 (대부분 여기서 끝, 호출 1번)
    bad = {i for i, c in uniq.items()
           if not await _emoji_sendable(bot, test_chat, f'<tg-emoji emoji-id="{i}">{c}</tg-emoji>')}
    if not bad:
        return []                          # 개별론 다 되는데 통째 안 됨(개수 등) → 여기선 못 집음
    lines = html_plain(text_html).split("\n")
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    for eid in bad:
        ch = uniq[eid]
        if ch in seen:
            continue
        seen.add(ch)
        ln = next((n for n, line in enumerate(lines, 1) if ch and ch in line), 0)
        out.append((ch, ln))
    out.sort(key=lambda x: x[1])
    return out


def render(title: str, text: str, *, has_media: bool, rules: str, tz, fmt: str = "") -> str:
    """HTML 본문. 사용자 입력은 전부 escape 하고 자리표시자만 치환.
    길이는 escape '전' 글자를 줄여서 맞춘다 (escape 후에 자르면 &amp; 같은 기호가 반쯤 잘려 발송이 실패함).
    fmt='html': 제목·내용이 이미 텔레그램 HTML (움직이는 이모지·굵게 보관) → escape 안 함. 넘치면 서식 빼고 글자로."""
    rules_txt = rules or "(등록된 규칙이 없어요)"
    today = datetime.now(tz).strftime("%Y-%m-%d (%a)")
    limit = CAPTION_LIMIT if has_media else TEXT_LIMIT
    if fmt == "html":
        body = text.replace("{규칙}", esc(rules_txt)).replace("{날짜}", today)
        out = (f"📢 <b>{title}</b>\n\n{body}" if title else f"📢 {body}").strip()
        out = banner_spacer(out)   # 🎞 모션 배너(커스텀 이모지 격자)면 전체폭 스페이서 → 반복 공지도 안 깨짐
        if len(html_plain(out)) <= limit:
            return out
        title, text = html_plain(title), html_plain(text)
    raw = text.replace("{규칙}", rules_txt)
    raw = raw.replace("{날짜}", today)

    def build(body_raw: str) -> str:
        body = esc(body_raw)
        return (f"📢 <b>{esc(title)}</b>\n\n{body}" if title else f"📢 {body}").strip()

    out = build(raw)
    while len(out) > limit and raw:
        raw = raw[: max(0, len(raw) - (len(out) - limit) - 1)]
        out = build(raw + "…")
    return out


# ── 만들기 마법사 상태 ────────────────────────────────────
@dataclass
class Draft:
    chat_id: int                  # 공지를 올릴 방
    user_id: int
    edit_id: int | None = None
    step: str = "title"
    title: str = ""
    text: str = ""
    media_type: str | None = None   # 첫 장 (여러 장이면 media 의 [0])
    media_id: str | None = None
    media: list = field(default_factory=list)   # 여러 장(앨범): [{"t":종류,"id":file_id}, …] 사진·영상만, 최대 MAX_MEDIA
    media_prompt_id: int | None = None          # "N장 담겼어요" 안내 메시지 (앨범 여러 장 올 때 새 글 대신 그걸 고침)
    fmt: str = ""                 # 'html' = 제목·내용이 텔레그램 HTML (움직이는 이모지·서식 보관)
    rich: str | None = None       # 네이티브 표(리치 메시지) JSON {blocks, is_rtl} — 있으면 표 그대로 올림 (제목·미디어 없음)
    kind: str | None = None
    at_time: str | None = None
    interval_min: int | None = None
    pin: bool = False
    del_prev: bool = True         # True = 새 회차 올릴 때 지난 회차 지움(기본) / False = 그대로 쌓기
    start_ts: int | None = None   # 유효 기간 시작/끝 (None=무제한)
    end_ts: int | None = None
    active_from: int | None = None  # 하루 중 올릴 시간대 [from,to) 한국 시 (None=종일)
    active_to: int | None = None
    buttons: list = field(default_factory=list)   # URL 버튼 [[글자,url,이모지id,색], …] (greet_buttons 와 같은 꼴)
    category: str = "announce"    # 'announce' 예약공지(제휴) / 'greet' 🌅 인사멘트 (멘트 풀 돌리기)
    variants: list = field(default_factory=list)   # 🌅 인사멘트 멘트 풀 [멘트, …] — 그 시각마다 돌려가며 하나
    token: str = field(default_factory=lambda: secrets.token_hex(3))
    expires: float = field(default_factory=lambda: time.time() + WIZARD_TTL)
    cleanup: list[int] = field(default_factory=list)
    ui_chat_id: int | None = None  # 대화가 오가는 곳 (없으면 chat_id = 방 안에서 만드는 중)
    at_ts: int | None = None      # 한 번(once) 올릴 시각 ('내일 09:00' · '30분 뒤')
    post_now: bool = False        # 📤 지금 바로 올리기 (저장하자마자 한 번)
    silent: bool = False          # 🔕 알림 없이 조용히

    def __post_init__(self):
        if self.ui_chat_id is None:
            self.ui_chat_id = self.chat_id

    def set_media(self, items: list) -> None:
        """미디어 목록을 정하고 첫 장을 media_type/media_id 에 맞춘다 (기존 단일 경로·목록·미리보기 호환)."""
        self.media = items[:MAX_MEDIA]
        self.media_type = self.media[0]["t"] if self.media else None
        self.media_id = self.media[0]["id"] if self.media else None

    def add_media(self, kind: str, fid: str) -> bool:
        """사진·영상 한 장 더. 넣었으면 True (중복·한도 초과·종류 안 맞으면 False)."""
        if kind not in ALBUM_KINDS or len(self.media) >= MAX_MEDIA or any(m["id"] == fid for m in self.media):
            return False
        self.set_media(self.media + [{"t": kind, "id": fid}])
        return True

    @property
    def key(self) -> tuple[int, int]:
        return self.ui_chat_id, self.user_id

    @property
    def in_dm(self) -> bool:
        return self.ui_chat_id == self.user_id


CLOSE_KB = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 닫기", callback_data="an:x")]])


BTN_FOLLOW_TEXT = "🔗 바로가기"   # 앨범(여러 장) 뒤에 버튼만 따로 올릴 때의 짧은 문구 (앨범엔 인라인 버튼을 못 닮)


def row_buttons(row) -> list:
    """저장된 예약공지의 URL 버튼 목록 (buttons 칸 JSON → [[글자,url,이모지id,색], …])."""
    raw = _col(row, "buttons", None)
    try:
        got = json.loads(raw) if raw else []
    except (ValueError, TypeError):
        return []
    return got if isinstance(got, list) else []


def row_rich(row) -> dict | None:
    """저장된 예약공지의 네이티브 표(리치 메시지) — rich 칸 JSON → {blocks, is_rtl} 또는 None.
    blocks 가 있어야 유효 (없으면 표 아님 → 보통 글·미디어 경로로)."""
    raw = _col(row, "rich", None)
    if not raw:
        return None
    try:
        got = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return got if (isinstance(got, dict) and got.get("blocks")) else None


def _msg_id(res) -> int | None:
    """sendRichMessage(raw _post) 응답에서 message_id. 실봇은 dict, 테스트 FakeBot 도 dict."""
    if isinstance(res, dict):
        return res.get("message_id")
    return getattr(res, "message_id", None)


async def send_rich_message(bot: Bot, chat_id: int, rich: dict, *, reply_markup=None, silent: bool = False):
    """네이티브 리치 메시지(표 등, Bot API 10.1 sendRichMessage) 전송. PTB 22.8 미지원 → raw _post.
    받을 때 챙긴 output blocks 를 그대로 input blocks 로 다시 보냄 (자동답글과 같은 방식, 왕복 실측 ok).
    표 보내기는 PTB 래퍼가 없어 raw _post — 다른 기능도 표 보내려면 이 패턴 (util.rich_of 로 받아 이걸로 보냄)."""
    blocks = (rich or {}).get("blocks")
    if not blocks:
        raise BadRequest("리치 메시지에 blocks 가 없어요")
    data = {"chat_id": chat_id, "rich_message": rich_input(rich)}   # 받은 모양 → 보낼 모양 (사진 칸 등)
    if reply_markup is not None:
        data["reply_markup"] = json.loads(reply_markup.to_json())
    if silent:
        data["disable_notification"] = True
    return await bot._post("sendRichMessage", data)


def row_variants(row) -> list[str]:
    """🌅 인사멘트의 멘트 풀 (variants 칸 JSON → [멘트, …]). 비었으면 [] → 그러면 text 하나만 쓴다 (기존 공지).
    인사멘트는 그 시각마다 이 풀에서 돌려가며(무반복 순환) 하나를 올린다 — '복붙 티' 방지 (2026-11 오너)."""
    raw = _col(row, "variants", None)
    try:
        got = json.loads(raw) if raw else []
    except (ValueError, TypeError):
        return []
    return [v for v in got if isinstance(v, str) and v.strip()] if isinstance(got, list) else []


def button_markup(buttons: list, *, icons: bool = True, extra: list | None = None):
    """예약공지 URL 버튼 → InlineKeyboardMarkup (greet 버튼 재사용: 색·여러 개·프리미엄 이모지).
    extra = 뒤에 붙일 줄(미리보기 저장/취소 등). 버튼·extra 둘 다 없으면 None."""
    from . import greet   # 늦게 import (순환 방지)
    rows = greet.button_rows({"greet_buttons": buttons}, icons=icons) if buttons else []
    rows = rows + (extra or [])
    return InlineKeyboardMarkup(rows) if rows else None


register_schema("""
CREATE TABLE IF NOT EXISTS announce_drafts (
    ui_chat_id INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL,   -- 공지를 올릴 방 (그룹 전환 때 버림)
    data       TEXT NOT NULL,
    expires    REAL NOT NULL,
    PRIMARY KEY (ui_chat_id, user_id)
);
""", migrate={"announce_drafts": "drop"})


_CHANNEL_CACHE: dict[int, tuple[bool, float]] = {}   # 채널 ID → (등록된 채널?, 캐시 끝 시각)
CHANNEL_EMOJI_NOTE = ("📢 <b>채널엔 움직이는 이모지가 보통 이모지로 나가요</b> (텔레그램 규칙 — 봇은 1:1·그룹방에서만 움직이는 "
                      "이모지를 쓸 수 있어요). 버튼 앞 이모지도 빠지고 색은 그대로예요. 미리보기도 채널에 나갈 모양 그대로 보여 드려요.")


class Announcer:
    def __init__(self, svc: Services):
        self.svc = svc
        db = svc.db

        async def write(key, d: Draft) -> None:
            await db._write("INSERT OR REPLACE INTO announce_drafts(ui_chat_id, user_id, chat_id, data, expires) "
                            "VALUES(?,?,?,?,?)", (*key, d.chat_id, json.dumps(asdict(d), ensure_ascii=False), d.expires))

        async def drop(key) -> None:
            await db._write("DELETE FROM announce_drafts WHERE ui_chat_id=? AND user_id=?", key)
        # 만드는 중인 마법사도 DB 에 (배포 재시작 뒤 다음 말이 마법사로 이어지게). 넣기·빼기는 자동, 단계 진행은 save
        self.drafts: dict[tuple[int, int], Draft] = persist.MirrorDict(write, drop) if db is not None else {}

    async def restore(self) -> int:
        """봇 시작 때: 기한 안 지난 마법사를 메모리로."""
        rows = await self.svc.db._all("SELECT data FROM announce_drafts WHERE expires > ?", (time.time(),))
        n = 0
        for r in rows:
            try:
                d = Draft(**json.loads(r["data"]))
            except (ValueError, TypeError) as e:
                log.warning("announce draft unreadable: %r", e)
                continue
            dict.__setitem__(self.drafts, d.key, d)
            n += 1
        await self.svc.db._write("DELETE FROM announce_drafts WHERE expires <= ?", (time.time(),))
        return n

    def _saved(self, key) -> None:
        if isinstance(self.drafts, persist.MirrorDict):
            self.drafts.save(key)

    # ── 채널 (그룹방과 같은 예약공지, 2027-01-01 오너) ─────────
    async def is_channel(self, chat_id: int | None) -> bool:
        """소담이 등록한 채널인지 (채널 ID 는 chats 표에 없음). 발송·미리보기 때마다 물으니 1분 캐시."""
        if not chat_id or chat_id > 0:
            return False
        now = time.time()
        hit = _CHANNEL_CACHE.get(chat_id)
        if hit and hit[1] > now:
            return hit[0]
        try:
            row = await self.svc.db._one("SELECT 1 FROM channels WHERE chat_id=?", (chat_id,))
        except Exception as e:   # channels 표가 없는 DB (채널 모듈을 안 읽은 시험 등) = 채널 아님
            log.debug("announce channel check failed: %s", e)
            return False
        _CHANNEL_CACHE[chat_id] = (row is not None, now + 60)
        return row is not None

    async def can_post(self, chat_id: int) -> bool:
        """이용 기간: 그룹방은 paid_features, 채널은 연결된 방이 이용 중일 때 (channel.covered 와 같은 기준).
        채널 ID 로 paid_features 를 물으면 안 됨 — billing.status 가 처음 보는 ID 에 3일 체험을 새로 만들어 버림."""
        if not await self.is_channel(chat_id):
            return await self.svc.paid_features(chat_id)
        billing = self.svc.billing
        if not (billing and billing.enabled):
            return True
        row = await self.svc.db._one("SELECT room_id FROM channels WHERE chat_id=?", (chat_id,))
        return bool(row and row["room_id"]) and await self.svc.paid_features(row["room_id"])

    # ── 발송 ──────────────────────────────────────────────
    async def _rules(self, chat_id: int) -> str:
        return (await self.svc.db.get_settings(chat_id))["rules"]

    async def send(self, bot: Bot, chat_id: int, *, title: str, text: str, media_type: str | None,
                   media_id: str | None, reply_markup=None, rules_chat: int | None = None, fmt: str = "",
                   silent: bool = False) -> Message:
        """chat_id 로 보낸다. {규칙} 은 rules_chat(기본 chat_id) 방의 규칙 (1:1 미리보기용).
        서식(fmt=html)이 거절되면(움직이는 이모지를 못 쓰는 봇 등) 글자만으로 한 번 더 — 공지가 안 올라가는 것보단 낫다."""
        target = rules_chat if rules_chat is not None else chat_id
        rules = await self._rules(target)
        html = render(title, text, has_media=bool(media_id), rules=rules, tz=self.svc.cfg.tz, fmt=fmt)
        if fmt == "html" and await self.is_channel(target):   # 채널엔 움직이는 이모지가 안 나감 → 미리보기도 같은 모양
            html = channel_html(html)
        try:
            return await self._send_html(bot, chat_id, html, media_type, media_id, reply_markup, silent)
        except mediastore.MediaLost:
            raise
        except BadRequest as e:
            if fmt != "html":
                raise
            log.warning("announce rich send refused, plain retry: %s", e)
            plain = render(html_plain(title), html_plain(text), has_media=bool(media_id), rules=rules, tz=self.svc.cfg.tz)
            return await self._send_html(bot, chat_id, plain, media_type, media_id, reply_markup, silent)

    async def _send_html(self, bot: Bot, chat_id: int, html: str, media_type: str | None, media_id: str | None,
                         reply_markup, silent: bool = False) -> Message:
        """미디어는 mediastore 로 (봇이 바뀌어 file_id 가 안 먹으면 보관 원본으로 다시 올림). silent = 알림 없이."""
        kw = {"parse_mode": "HTML", "reply_markup": reply_markup}
        if silent:
            kw["disable_notification"] = True
        if media_type in mediastore.KINDS and media_id:
            return await mediastore.send(bot, self.svc.db, media_type, chat_id, media_id, caption=html, **kw)
        return await bot.send_message(chat_id, html, **kw)

    async def send_album(self, bot: Bot, chat_id: int, items: list, *, title: str, text: str,
                         rules_chat: int | None = None, fmt: str = "", silent: bool = False) -> list[Message]:
        """여러 장(사진·영상)을 앨범(미디어 그룹)으로. 설명은 첫 장에만 (텔레그램 규칙). 서식 거절이면 글자만으로 다시.
        앨범은 send() 의 '안 먹으면 다시 올리기'를 못 타므로 미리 alias 로 바꿔 끼우고, 그래도 안 먹으면 보관 원본으로."""
        target = rules_chat if rules_chat is not None else chat_id
        rules = await self._rules(target)
        html = render(title, text, has_media=True, rules=rules, tz=self.svc.cfg.tz, fmt=fmt)
        if fmt == "html" and await self.is_channel(target):   # 채널: 움직이는 이모지 → 보통 이모지 (send 와 같게)
            html = channel_html(html)
        try:
            return await self._send_album_html(bot, chat_id, items, html, silent)
        except mediastore.MediaLost:
            raise
        except BadRequest as e:
            if fmt != "html":
                raise
            log.warning("announce album rich send refused, plain retry: %s", e)
            plain = render(html_plain(title), html_plain(text), has_media=True, rules=rules, tz=self.svc.cfg.tz)
            return await self._send_album_html(bot, chat_id, items, plain, silent)

    async def _send_album_html(self, bot: Bot, chat_id: int, items: list, caption: str,
                               silent: bool = False) -> list[Message]:
        db = self.svc.db
        quiet = {"disable_notification": True} if silent else {}

        async def build(resolver):
            out = []
            for i, it in enumerate(items):
                cls = InputMediaVideo if it["t"] == "video" else InputMediaPhoto
                cap = caption if i == 0 else None          # 설명은 첫 장에만 (앨범은 첫 장 설명이 전체에 보임)
                out.append(cls(await resolver(it["id"]), caption=cap,
                               parse_mode="HTML" if cap else None))
            return out

        try:
            media = await build(lambda fid: mediastore.aliased(db, bot, fid))
            return list(await bot.send_media_group(chat_id, media, **quiet))
        except BadRequest as e:
            if not mediastore.is_bad_file(e):
                raise
        # 이 봇에서 file_id 가 안 먹음 → 보관 원본으로 다시 올림 (하나라도 원본 없으면 MediaLost → 글만)
        async def from_store(fid):
            data = await mediastore.load(db, fid)
            if data is None:
                raise mediastore.MediaLost("album media id refused and no kept original")
            return InputFile(data, filename="photo.jpg")
        media = await build(from_store)
        sent = list(await bot.send_media_group(chat_id, media, **quiet))
        for it, m in zip(items, sent):   # 새 봇의 file_id 를 기억 (다음부터 바로)
            new = mediastore.new_file_id(m, it["t"])
            if new:
                await mediastore.record_alias(db, bot, it["id"], new)
        return sent

    async def send_buttons(self, bot: Bot, chat_id: int, *, title: str, text: str, media_type: str | None,
                           media_id: str | None, buttons: list, extra: list | None = None,
                           rules_chat: int | None = None, fmt: str = "", silent: bool = False) -> Message:
        """URL 버튼을 달아 공지를 보낸다. 봇 주인이 프리미엄이 아니라 프리미엄 이모지를 텔레그램이 거절하면
        이모지를 빼고 한 번 다시 보낸다 (greet 와 같은 폴백 — 공지가 안 올라가는 것보단 낫다)."""
        from . import greet   # 늦게 import (순환 방지)
        # 채널은 버튼 앞 이모지도 조용히 뺌 (색은 남음, 2027-01-01 실측) → 미리보기도 이모지 없이
        icons = not greet._icons_off[0] and not await self.is_channel(rules_chat if rules_chat is not None else chat_id)
        while True:
            markup = button_markup(buttons, icons=icons, extra=extra)
            try:
                return await self.send(bot, chat_id, title=title, text=text, media_type=media_type,
                                       media_id=media_id, reply_markup=markup, rules_chat=rules_chat, fmt=fmt,
                                       silent=silent)
            except BadRequest as e:
                if buttons and icons and greet._ICON_REFUSED.search(str(e)):
                    log.info("announce button emoji refused (%s) — 이모지 빼고 다시", e)
                    greet._icons_off[0] = True
                    icons = False
                    continue
                raise

    async def _send_rich_buttons(self, bot: Bot, chat_id: int, rich: dict, buttons: list, extra: list | None = None,
                                 target: int | None = None, silent: bool = False):
        """📊 표(리치 메시지) + URL 버튼(+ extra 줄, 미리보기 저장/취소 등). 프리미엄 이모지를 텔레그램이 거절하면
        이모지 빼고 한 번 다시 (send_buttons 와 같은 폴백 — 공지가 안 올라가는 것보단 낫다).
        target = 실제로 올릴 곳 (미리보기면 그 방·채널) — 채널이면 버튼 앞 이모지 없이."""
        from . import greet   # 늦게 import (순환 방지)
        icons = not greet._icons_off[0] and not await self.is_channel(target if target is not None else chat_id)
        while True:
            markup = button_markup(buttons, icons=icons, extra=extra)
            try:
                return await send_rich_message(bot, chat_id, rich, reply_markup=markup, silent=silent)
            except BadRequest as e:
                if buttons and icons and greet._ICON_REFUSED.search(str(e)):
                    log.info("announce rich button emoji refused (%s) — 이모지 빼고 다시", e)
                    greet._icons_off[0] = True
                    icons = False
                    continue
                raise

    async def _publish_rich(self, bot: Bot, row, rich: dict, now_ts: int) -> None:
        """📊 표 공지 올리기 (지난 회차 삭제는 publish 가 이미 함): 발송 → (옵션) 고정 → 기록.
        표는 미디어·제목과 못 섞어 앨범·mediastore 경로 없음 — URL 버튼만 붙는다."""
        btns = row_buttons(row)
        msg_id = None
        try:
            res = await self._send_rich_buttons(bot, row["chat_id"], rich, btns, silent=bool(_col(row, "silent", 0)))
            msg_id = _msg_id(res)
            await self.svc.db.bump(datetime.now(self.svc.cfg.tz).strftime("%Y-%m-%d"), row["chat_id"], "rep_announce")
            if row["pin"] and msg_id:
                try:
                    await bot.pin_chat_message(row["chat_id"], msg_id, disable_notification=True)
                except TelegramError as e:
                    log.warning("announce rich pin failed: %s", e)
        except TelegramError as e:
            log.warning("announce #%s rich send failed: %s", row["id"], e)
            from . import opsdesk   # 📥 운영 인박스용 기록 (늦게 import — 순환 방지)
            await opsdesk.schedule_failed(self.svc, row, "send", e.message)
        # 실패해도 기록: 안 그러면 다음 틱마다 계속 재시도 (표는 앨범 아님 → msg_ids 는 None)
        await self.svc.db.mark_schedule_sent(row["id"], now_ts, msg_id, None)

    async def publish(self, bot: Bot, row) -> None:
        """예약 공지 1건 올리기: 지난 회차 삭제 → 발송 → (옵션) 고정 → 기록. 알람·AI 작업은 cron.fire.
        🌅 인사멘트(variants 여러 개)면 그 풀에서 무반복 순환으로 하나 골라 text 대신 쓴다.
        📊 표 공지(rich)면 sendRichMessage 로 그대로 올린다 (미디어·제목 없이, URL 버튼은 붙임)."""
        now_ts = int(time.time())
        variants = row_variants(row)
        if variants and _col(row, "action", "post") == "post":   # 멘트 풀 돌리기 (무반복 순환)
            idx = (_col(row, "variant_cursor", 0) or 0) % len(variants)
            row = dict(row)                                       # 원본 Row 는 불변 → 복사본에 멘트 끼움
            row["text"] = variants[idx]
            await self.svc.db._write("UPDATE schedules SET variant_cursor=? WHERE id=?",
                                     ((idx + 1) % len(variants), row["id"]))
        if row["kind"] == "once":   # 한 번짜리는 차지한 쪽만 올림 ('지금 바로' 저장 직후와 30초 틱이 겹쳐도 한 번)
            sid = row["id"]
            took = await self.svc.db.atomic(
                lambda c: c.execute("UPDATE schedules SET enabled=0 WHERE id=? AND enabled=1", (sid,)).rowcount)
            if not took:
                return
        if row["action"] != "post":
            from . import cron   # 늦게 import (순환 방지)
            await self.svc.db.mark_schedule_sent(row["id"], now_ts, None)   # 먼저 기록: AI 가 느려도 다음 틱에 또 안 돌게
            await cron.fire(self.svc, bot, row)
            return
        if _col(row, "del_prev", 1):   # del_prev=0 이면 지난 회차 글을 안 지우고 쌓음 (泰山 루디)
            for mid in _prev_msg_ids(row):   # 앨범이면 지난 회차 글 전부 지움
                try:
                    await bot.delete_message(row["chat_id"], mid)
                except TelegramError:
                    pass
        rich = row_rich(row)
        if rich:   # 📊 네이티브 표 공지 — sendRichMessage 로 그대로 (미디어·앨범 경로 안 탐)
            await self._publish_rich(bot, row, rich, now_ts)
            return
        items = media_items(row)
        btns = row_buttons(row)                      # URL 버튼 (색·여러 개·프리미엄 이모지)
        quiet = bool(_col(row, "silent", 0))        # 🔕 알림 없이 (채널 새 글 마법사)
        msg_id, msg_ids = None, None
        try:
            if len(items) >= 2:   # 여러 장 → 앨범 (텔레그램 앨범은 버튼을 못 달아 → 버튼은 뒤 메시지에)
                try:
                    sent = await self.send_album(bot, row["chat_id"], items, title=row["title"],
                                                 text=row["text"], fmt=row["fmt"] or "", silent=quiet)
                except mediastore.MediaLost:
                    # 봇이 바뀌어 미디어가 안 먹고 원본도 없음 → 글만이라도 (버튼은 글에 붙임)
                    sent = [await self.send_buttons(bot, row["chat_id"], title=row["title"], text=row["text"],
                                                    media_type=None, media_id=None, buttons=btns, fmt=row["fmt"] or "",
                                                    silent=quiet)]
                    await self._media_lost(bot, row)
                    btns = []   # 글에 이미 붙였으니 뒤 메시지는 생략
                ids = [m.message_id for m in sent]
                if btns:   # 앨범 뒤에 버튼만 한 줄 (앨범엔 인라인 버튼을 못 달아서)
                    try:
                        b = await self.send_buttons(bot, row["chat_id"], title="", text=BTN_FOLLOW_TEXT,
                                                    media_type=None, media_id=None, buttons=btns, silent=quiet)
                        ids.append(b.message_id)
                    except TelegramError as e:
                        log.warning("announce album buttons failed: %s", e)
                msg_id = ids[0] if ids else None
                msg_ids = json.dumps(ids) if len(ids) >= 2 else None
            else:
                try:
                    sent = await self.send_buttons(bot, row["chat_id"], title=row["title"], text=row["text"],
                                                   media_type=row["media_type"], media_id=row["media_id"],
                                                   buttons=btns, fmt=row["fmt"] or "", silent=quiet)
                except mediastore.MediaLost:
                    # 봇이 바뀌어 미디어가 안 먹고 원본도 없음 → 공지는 글만이라도 올리고 만든 관리자에게 하루 한 번 알림
                    sent = await self.send_buttons(bot, row["chat_id"], title=row["title"], text=row["text"],
                                                   media_type=None, media_id=None, buttons=btns, fmt=row["fmt"] or "",
                                                   silent=quiet)
                    await self._media_lost(bot, row)
                msg_id = sent.message_id
            await self.svc.db.bump(datetime.now(self.svc.cfg.tz).strftime("%Y-%m-%d"), row["chat_id"], "rep_announce")
            if row["pin"] and msg_id:   # 앨범이면 첫 장을 고정
                try:
                    await bot.pin_chat_message(row["chat_id"], msg_id, disable_notification=True)
                except TelegramError as e:
                    log.warning("announce pin failed: %s", e)
        except TelegramError as e:
            log.warning("announce #%s send failed: %s", row["id"], e)
            from . import opsdesk   # 📥 운영 인박스용 기록 (sodam/opsdesk.py, 늦게 import — 순환 방지)
            await opsdesk.schedule_failed(self.svc, row, "send", e.message)
        # 실패해도 기록: 안 그러면 다음 틱마다 계속 재시도하며 에러를 쏟아냄
        await self.svc.db.mark_schedule_sent(row["id"], now_ts, msg_id, msg_ids)

    async def _media_lost(self, bot: Bot, row) -> None:
        from . import opsdesk   # 늦게 import (순환 방지)
        await opsdesk.schedule_failed(self.svc, row, "media")
        what = {"photo": "사진", "video": "영상", "animation": "GIF"}.get(row["media_type"], "파일")
        name = html_plain(row["title"] or "") or html_plain(row["text"] or "")[:20] or "(제목 없음)"
        await mediastore.notify_lost(
            bot, self.svc.db, f"s{row['id']}", row["created_by"],
            f"🗓️ 예약공지 <b>#{row['id']}</b> {esc(name)} — {what}이 사라져서 <b>글만</b> 올렸어요.\n"
            f"소담 1:1 → 🗓️ 예약공지에서 그 공지를 눌러 {what}을 다시 넣어 주세요.")

    async def run_due(self, bot: Bot) -> None:
        now_ts = int(time.time())
        rows = await self.svc.db.schedules()
        room_last: dict[int, int] = {}          # 방마다 가장 최근 발송 시각 (몰림 방지 기준)
        for r in rows:
            ls = r["last_sent"] or 0
            if ls > room_last.get(r["chat_id"], 0):
                room_last[r["chat_id"]] = ls
        gaps: dict[int, int] = {}               # 방별 최소 간격(설정) 캐시
        sent_now: set[int] = set()              # 이번 틱에 반복 공지를 이미 올린 방
        for row in rows:
            if row["kind"] == "once" and now_ts - (row["at_ts"] or 0) >= ONCE_GRACE:    # 너무 늦게 켜짐: 안 하고 끔
                await self.svc.db._write("UPDATE schedules SET enabled=0 WHERE id=?", (row["id"],))
                from . import opsdesk   # 📥 운영 인박스용 기록 (sodam/opsdesk.py)
                await opsdesk.schedule_failed(self.svc, row, "missed")
            elif row["enabled"] and row["kind"] != "once" and _col(row, "end_ts", None) \
                    and now_ts > row["end_ts"]:                                          # 종료일 지남 → 깔끔하게 끔
                await self.svc.db._write("UPDATE schedules SET enabled=0 WHERE id=?", (row["id"],))
            elif is_due(row, now_ts, self.svc.cfg.tz) and await self.can_post(row["chat_id"]):
                cid = row["chat_id"]
                # 📢 몰림 방지: 방에 올리는 '반복(시작시각 없는 interval)' 공지만 한 틱에 방당 1개 + 최소 간격.
                # (시각 지정 공지·once·1:1 전달은 제때 가야 하므로 제외)
                spread = (row["kind"] == "interval" and not row["at_time"]
                          and row["action"] == "post" and _col(row, "deliver", "room") == "room")
                if spread:
                    if cid not in gaps:
                        gaps[cid] = int((await self.svc.db.get_settings(cid)).get("announce_gap_sec", 120))
                    if cid in sent_now or (gaps[cid] and now_ts - room_last.get(cid, 0) < gaps[cid]):
                        continue                                                         # 이번 틱엔 미룸 → 다음 틱에 (위상 벌어짐)
                await self.publish(bot, row)
                if spread:
                    sent_now.add(cid)
                    room_last[cid] = now_ts

    # ── 목록 ──────────────────────────────────────────────
    async def list_text(self, chat_id: int) -> str:
        rows = await self.svc.db.schedules(chat_id)
        if not rows:
            return ("등록된 예약공지가 없어요.\n<code>.예약공지 만들기</code> 로 제목·내용·사진/영상·시간을 "
                    "차례로 설정할 수 있어요.")
        lines = ["🗓️ <b>예약공지</b>"]
        for r in rows:
            nmedia = len(media_items(r))
            flags = ("📌" if r["pin"] else "") + (
                f"[{MEDIA_LABEL.get(r['media_type'], '미디어')}{('×' + str(nmedia)) if nmedia >= 2 else ''}]"
                if r["media_type"] else "")
            state = "" if r["enabled"] else " (꺼짐)"
            title, body = (html_plain(r["title"]), html_plain(r["text"])) if r["fmt"] == "html" else (r["title"], r["text"])
            name = title or (body[:20] + ("…" if len(body) > 20 else "")) or "(내용 없음)"
            lines.append(f"<code>#{r['id']}</code> {describe_when(r['kind'], r['at_time'], r['interval_min'])} "
                         f"{flags} {esc(name)}{state}")
        lines.append("\n수정 <code>.예약공지 수정 ID</code> · 미리보기 <code>.예약공지 미리보기 ID</code> · "
                     "지금 올리기 <code>.예약공지 지금 ID</code> · <code>켜기/끄기/삭제 ID</code>")
        return "\n".join(lines)

    # ── 마법사 ────────────────────────────────────────────
    def _get(self, ui_chat_id: int, user_id: int) -> Draft | None:
        draft = self.drafts.get((ui_chat_id, user_id))
        if draft and draft.expires < time.time():
            del self.drafts[(ui_chat_id, user_id)]
            return None
        return draft

    def active(self, ui_chat_id: int, user_id: int) -> bool:
        return self._get(ui_chat_id, user_id) is not None

    async def _say(self, bot: Bot, draft: Draft, text: str, markup=None) -> Message:
        sent = await bot.send_message(draft.ui_chat_id, text, parse_mode="HTML", reply_markup=markup)
        draft.cleanup.append(sent.message_id)
        return sent

    async def _warn_bad_emoji(self, bot: Bot, draft: Draft) -> None:
        """내용에 '봇이 못 올리는 커스텀 이모지'(삭제됐거나 특수 이모지)가 있으면 어느 이모지·몇 번째 줄인지
        콕 집어 알려 준다 (2026-10-27 오너: 예약공지가 Document_invalid 로 조용히 씹히던 걸, 원인을 사람 말로).
        막지는 않음 — 발송 땐 글자로 폴백되니, 경고만 하고 다음 단계로 진행. 경고는 지우지 않고 남긴다."""
        if draft.fmt != "html":
            return
        if await self.is_channel(draft.chat_id):   # 채널: 봇의 움직이는 이모지는 전부 보통 이모지로 나감 (텔레그램 규칙)
            if "<tg-emoji" in (draft.title or "") + (draft.text or ""):
                await bot.send_message(draft.ui_chat_id, CHANNEL_EMOJI_NOTE, parse_mode="HTML")
            return
        try:
            bad = await unsendable_emojis(bot, draft.user_id, draft.text)
        except TelegramError:
            return
        if not bad:
            return
        lst = "\n".join(f"• {ch} — {ln}번째 줄" if ln else f"• {ch}" for ch, ln in bad)
        await bot.send_message(draft.ui_chat_id,
                               "⚠️ <b>텔레그램이 못 올리는 이모지</b>가 있어요 (삭제됐거나 봇이 못 쓰는 특수 이모지):\n"
                               f"{lst}\n\n이대로 올리면 그 이모지는 <b>글자로 바뀌어</b> 나가요. 원래 모양으로 올리려면 "
                               "그 이모지를 빼거나 키보드 이모지로 바꿔서 <b>내용을 다시 보내주세요</b>.", parse_mode="HTML")

    async def start(self, bot: Bot, msg: Message, edit_row=None) -> None:
        """방 안에서 .예약공지 만들기/수정 (대화도 그 방에서)."""
        chat_id = msg.chat_id
        if edit_row is None and await self.svc.db.count_schedules(chat_id) >= MAX_PER_CHAT:
            await msg.reply_text(f"예약공지는 방당 {MAX_PER_CHAT}개까지예요. 안 쓰는 걸 지워주세요.")
            return
        await self._begin(bot, Draft(chat_id, msg.from_user.id), edit_row, trigger_msg_id=msg.message_id)

    async def start_dm(self, bot: Bot, user_id: int, chat_id: int, edit_row=None,
                       category: str = "announce", head: str | None = None) -> str | None:
        """1:1 버튼 메뉴에서 시작: 대화는 관리자 1:1, 공지는 chat_id 방에. 못 하면 이유(문자열).
        category='greet' 면 🌅 인사멘트 마법사 (제목 없이 멘트 여러 개 쌓기 → 시각)."""
        if edit_row is None and await self.svc.db.count_schedules(chat_id) >= MAX_PER_CHAT:
            what = "인사멘트" if category == "greet" else "예약공지"
            return f"{what}는 방당 {MAX_PER_CHAT}개까지예요. 안 쓰는 걸 지워주세요."
        from .subscription import chat_title  # 순환 import 방지
        chan = await self.is_channel(chat_id)
        if chan:   # 채널 ID 는 chats 표에 없어서 제목은 channels 표에서
            row = await self.svc.db._one("SELECT title FROM channels WHERE chat_id=?", (chat_id,))
            where = (row and row["title"]) or str(chat_id)
        else:
            where = await chat_title(self.svc, chat_id)
        await self._begin(bot, Draft(chat_id, user_id, ui_chat_id=user_id, category=category), edit_row,
                          where=where, place="📢 올릴 채널" if chan else "💬 올릴 방", head=head)
        return None

    async def _begin(self, bot: Bot, draft: Draft, edit_row=None, *, trigger_msg_id: int | None = None,
                     where: str | None = None, place: str = "💬 올릴 방", head: str | None = None) -> None:
        if edit_row is not None:
            draft.edit_id = edit_row["id"]
            draft.category = _col(edit_row, "category", "announce")
            draft.variants = row_variants(edit_row)
            for k in ("title", "text", "kind", "at_time", "interval_min"):
                setattr(draft, k, edit_row[k])
            draft.set_media(media_items(edit_row))   # 여러 장(앨범)이면 전부 불러옴 (media_type/id 는 첫 장)
            draft.pin = bool(edit_row["pin"])
            draft.del_prev = bool(_col(edit_row, "del_prev", 1))
            for k in ("start_ts", "end_ts", "active_from", "active_to"):
                setattr(draft, k, _col(edit_row, k, None))
            draft.fmt = edit_row["fmt"] or ""
            draft.rich = _col(edit_row, "rich", None)   # 📊 표 공지 수정: 표 그대로 불러옴 ('그대로' 로 유지)
            draft.buttons = row_buttons(edit_row)
            draft.at_ts = _col(edit_row, "at_ts", None)
            draft.silent = bool(_col(edit_row, "silent", 0))
        if trigger_msg_id is not None:
            draft.cleanup.append(trigger_msg_id)
        if draft.in_dm:  # 1:1 에선 입력 흐름을 하나만 (메뉴 글자 입력과 서로 취소)
            self.svc.inputs.pop(draft.user_id, None)
        old = self.drafts.pop(draft.key, None)
        if old and old.cleanup:  # 같은 곳에서 하던 마법사는 버리고 새로 시작
            await self._cleanup(bot, old)
        self.drafts[draft.key] = draft
        room = f"\n{place}: <b>{esc(where)}</b>" if where else ""
        if draft.category == "greet":   # 🌅 인사멘트 — 제목 없이 멘트 쌓기부터
            draft.step = "body"
            head = f"✏️ 🌅 인사멘트 #{draft.edit_id} 수정" if draft.edit_id else "🌅 인사멘트 만들기"
            await self._ask_greet_body(bot, draft, f"{head} (언제든 <code>취소</code>){room}")
            self._saved(draft.key)
            return
        head = f"✏️ 예약공지 #{draft.edit_id} 수정" if draft.edit_id else (head or "🗓️ 예약공지 만들기")
        now_title = draft.title if draft.fmt == "html" else esc(draft.title)
        keep = f"\n(지금: {now_title or '없음'} · 그대로 두려면 <code>그대로</code>)" if draft.edit_id else ""
        await self._say(bot, draft, f"{head} (언제든 <code>취소</code>){room}\n\n"
                                    f"<b>1/7 제목</b>을 보내주세요. 제목 없이 하려면 <code>없음</code>{keep}")
        self._saved(draft.key)

    def _greet_more_kb(self, draft: Draft):
        rows = []
        if draft.variants:
            rows.append([InlineKeyboardButton(f"✅ 이대로 ({len(draft.variants)}개)",
                                              callback_data=f"an:{draft.token}:gdone")])
        rows.append([InlineKeyboardButton("🗑 취소", callback_data=f"an:{draft.token}:cancel")])
        return InlineKeyboardMarkup(rows)

    async def _ask_greet_body(self, bot: Bot, draft: Draft, head: str = "") -> None:
        """🌅 인사멘트 멘트 쌓기 안내 — 여러 개 넣으면 그 시각마다 돌려가며 하나씩 (복붙 티 방지)."""
        draft.step = "body"
        now = ""
        if draft.variants:
            now = (f"\n\n📌 지금 <b>{len(draft.variants)}개</b> 담겼어요 — 더 보내면 계속 추가, "
                   "다 됐으면 <b>✅ 이대로</b>.")
        pre = (head + "\n\n") if head else ""
        await self._say(bot, draft, pre +
                        "<b>인사 멘트</b>를 보내주세요 — <b>여러 개</b> 넣으면 그 시각마다 "
                        "<b>돌려가며 하나씩</b> 올려요 (매번 같은 글이 아니라 자연스럽게).\n"
                        "• <b>한 개씩 따로 보내도 쌓여요</b> (하나 보내고 또 보내고)\n"
                        "• 겨울 느낌·이모지·움직이는 이모지 다 돼요\n"
                        "• <code>{규칙}</code>·<code>{날짜}</code> 도 쓸 수 있어요" + now,
                        self._greet_more_kb(draft))

    async def handle_message(self, bot: Bot, msg: Message) -> bool:
        """마법사 진행 중인 관리자의 메시지면 처리하고 True."""
        if not msg.from_user or (msg.chat_id, msg.from_user.id) not in self.drafts:
            return False      # 대부분의 메시지: 메모리만 보고 끝 (DB 안 읽음)
        try:
            return await self._handle_message(bot, msg)
        finally:
            self._saved((msg.chat_id, msg.from_user.id))

    @staticmethod
    def _take(draft: Draft, text: str, rich: str | None, field_name: str) -> str:
        """입력 한 칸(제목/내용) 보관. 서식(움직이는 이모지 등)이 있으면 HTML 로 — 그때 이미 받은 다른 칸도 HTML 로 바꿔
        제목·내용이 같은 형식이 되게 (fmt 하나로)."""
        if rich is not None and draft.fmt != "html":
            other = "text" if field_name == "title" else "title"
            setattr(draft, other, esc(getattr(draft, other)))
            draft.variants[:] = [esc(v) for v in draft.variants]   # 앞서 쌓은 평문 멘트도 esc (안 하면 'A & B'·'<3' 가 HTML 로 깨짐)
            draft.fmt = "html"
        if draft.fmt == "html":
            if rich is not None and field_name == "title" and len(html_plain(rich)) > 100:
                return esc(text)         # 제목이 넘치면 서식 빼고 (태그 중간을 자르지 않게)
            return (rich or esc(text)).strip()
        return text

    async def _handle_message(self, bot: Bot, msg: Message) -> bool:
        draft = self._get(msg.chat_id, msg.from_user.id)
        if not draft or draft.step not in ("title", "body", "media", "when", "limits", "buttons"):
            return False
        text = (msg.text or msg.caption or "").strip()
        if text and text[0] in "./" and text not in CANCEL:
            return False  # 다른 명령어는 그대로 통과
        draft.cleanup.append(msg.message_id)
        draft.expires = time.time() + WIZARD_TTL
        if text in CANCEL:
            await self._finish(bot, draft, "예약공지 만들기를 취소했어요.")
            return True
        editing = draft.edit_id is not None

        if draft.step == "title":
            if not text:
                await self._say(bot, draft, "제목은 글자로 보내주세요. (없으면 <code>없음</code>)")
                return True
            if not (editing and text in KEEP):
                draft.title = "" if text in ("없음", "-") else self._take(draft, text[:100], rich_html(msg), "title")
            draft.step = "body"
            keep = " · 그대로 두려면 <code>그대로</code>" if editing else ""
            await self._say(bot, draft,
                            "<b>2/7 내용</b>을 보내주세요.\n"
                            "• 글만 보내면 다음 단계에서 사진·영상을 따로 받아요 (사진에 설명을 붙여 한 번에 보내도 돼요)\n"
                            "• 📊 <b>텔레그램 표</b>(리치 메시지)를 보내면 그 표 그대로 올라가요 (제목·사진은 생략)\n"
                            "• <code>{규칙}</code> 을 쓰면 방 규칙이, <code>{날짜}</code> 를 쓰면 오늘 날짜가 들어가요"
                            + keep)
            return True

        if draft.step == "body" and draft.category == "greet":   # 🌅 인사멘트: 멘트 여러 개 쌓기
            if editing and text in KEEP:                          # '그대로' = 지금 멘트로 완료 → 시각
                await self._ask_when(bot, draft)
                return True
            ment = self._take(draft, text, rich_html(msg), "text").strip()
            if not ment:
                await self._say(bot, draft, "인사 멘트를 글로 보내주세요. (다 됐으면 아래 <b>✅ 이대로</b>)",
                                self._greet_more_kb(draft))
                return True
            if len(ment) > 500:
                await self._say(bot, draft, "인사 멘트는 짧게 500자 이내로요.", self._greet_more_kb(draft))
                return True
            if len(draft.variants) >= GREET_MAX:
                await self._say(bot, draft, f"멘트는 최대 {GREET_MAX}개예요. 아래 <b>✅ 이대로</b> 로 넘어가세요.",
                                self._greet_more_kb(draft))
                return True
            draft.variants.append(ment)                          # 쌓기 (한 개씩 보내도 쌓임)
            await self._ask_greet_body(bot, draft)               # "N개 · 더 보내 또는 ✅ 이대로"
            return True

        if draft.step == "body":
            if not (editing and text in KEEP):
                rich = rich_of(msg)
                if rich is not None:   # 📊 네이티브 표 — 표가 곧 내용 (제목·미디어·{규칙} 치환과 못 섞음, 블록 그대로)
                    draft.rich = json.dumps(rich, ensure_ascii=False)
                    draft.title, draft.text, draft.fmt = "", "", ""   # 표는 제목·사진 없이 그대로 (안 쓰는 값 남기지 않게)
                    draft.set_media([])
                    await self._ask_when(bot, draft)   # 사진 단계 건너뜀 (표는 사진·앨범과 함께 못 올림)
                    return True
                draft.rich = None   # 글·사진이면 표 아님 (수정 중 표→글 전환도 깨끗이)
                media_type, media_id = extract_media(msg)
                if not text and not media_id:
                    await self._say(bot, draft, "글이나 사진·영상·GIF·파일을 보내주세요. 📊 텔레그램 표(리치 메시지)도 돼요.")
                    return True
                limit = CAPTION_LIMIT - 150 if media_id else TEXT_LIMIT - 150
                if len(text) > limit:   # 보이는 글자 수 (서식 태그는 안 셈)
                    await self._say(bot, draft, f"내용이 너무 길어요. {limit}자 이내로 줄여주세요"
                                                f"{' (사진·영상 설명은 텔레그램 제한이 1024자예요)' if media_id else ''}.")
                    return True
                draft.text = self._take(draft, text, rich_html(msg), "text")
                await self._warn_bad_emoji(bot, draft)   # 못 올리는 커스텀 이모지면 어느 줄인지 콕 집어 알림 (막진 않음)
                if media_id:   # 사진에 설명을 붙여 한 번에
                    mediastore.remember_soon(bot, self.svc.db, media_type, media_id)   # 봇이 바뀌어도 다시 올릴 원본
                    if media_type in ALBUM_KINDS:   # 사진·영상 → 한 장 담고 '더 넣기' 단계로 (여러 장 가능)
                        draft.step = "media"
                        draft.add_media(media_type, media_id)
                        await self._collect_prompt(bot, draft, first=True)
                    else:                           # GIF·파일 → 한 개만 → 다음 단계
                        draft.set_media([{"t": media_type, "id": media_id}])
                        await self._ask_when(bot, draft)
                    return True
            if draft.rich:   # 표 공지 수정 중 '그대로' → 미디어 없이 바로 시각 (표는 사진 단계 없음)
                await self._ask_when(bot, draft)
                return True
            await self._ask_media(bot, draft)
            return True

        if draft.step == "media":
            media_type, media_id = extract_media(msg)
            if media_id:
                if not draft.media and len(html_plain(draft.text) if draft.fmt == "html" else draft.text) > CAPTION_LIMIT - 150:
                    await self._say(bot, draft, f"내용이 길어서 사진·영상 설명으로 못 붙여요 (텔레그램 제한 1024자 → "
                                                f"{CAPTION_LIMIT - 150}자 이내). 사진 없이 하려면 <code>없음</code>")
                    return True
                mediastore.remember_soon(bot, self.svc.db, media_type, media_id)   # 봇이 바뀌어도 다시 올릴 원본
                if media_type not in ALBUM_KINDS:   # GIF·파일은 앨범 불가 → 그거 하나로 교체하고 다음
                    draft.set_media([{"t": media_type, "id": media_id}])
                    await self._ask_when(bot, draft)
                    return True
                if not draft.add_media(media_type, media_id):   # 사진·영상 한 장 더 (중복·10장 초과면 안내만)
                    await self._collect_prompt(bot, draft, full=len(draft.media) >= MAX_MEDIA)
                    return True
                await self._collect_prompt(bot, draft, first=not draft.media_prompt_id)
                return True
            if text in ("없음", "-", "건너뛰기", "패스"):
                draft.set_media([])
                await self._ask_when(bot, draft)
            elif text in KEEP:                       # 그대로 = 지금 담긴 것으로 다음
                await self._ask_when(bot, draft)
            elif draft.media:                        # 사진 담는 중 딴 글 → 버튼 누르라고 안내만 (실수로 안 넘어가게)
                await self._collect_prompt(bot, draft)
            else:
                await self._say(bot, draft, "사진·영상·GIF·파일을 보내주세요. 사진 없이 하려면 <code>없음</code>")
            return True

        if draft.step == "limits":
            if text in ("없음", "-", "건너뛰기", "패스") or text in KEEP:
                draft.start_ts = draft.end_ts = draft.active_from = draft.active_to = None
            else:
                try:
                    draft.start_ts, draft.end_ts, draft.active_from, draft.active_to = \
                        parse_limits(text, self.svc.cfg.tz)
                except ValueError as e:
                    await self._say(bot, draft, f"❌ {e}")
                    return True
            await self._ask_buttons(bot, draft)
            return True

        if draft.step == "buttons":
            if text in ("없음", "-", "건너뛰기", "패스", "비우기") or (editing and text in KEEP):
                if not (editing and text in KEEP):
                    draft.buttons = []
                await self._ask_confirm(bot, draft)          # 없음/그대로 = 완료
                return True
            from . import greet   # 늦게 import (순환 방지)
            btns, err = greet.parse_buttons(msg.text or msg.caption or "",
                                            msg.entities or msg.caption_entities)
            if err:
                await self._say(bot, draft, f"❌ {err}\n다시 보내주세요 (없으면 <code>없음</code>).")
                return True
            if not btns:
                await self._say(bot, draft, "URL 버튼을 못 읽었어요. <code>글자 - https://주소</code> 꼴로, "
                                            "색은 줄 맨 앞 🔵🟢🔴. 없으면 <code>없음</code>.")
                return True
            # 이어붙이기 — 한 줄씩 여러 번(또는 여러 줄 한 번에) 보내도 쌓인다 (덮어쓰기 X, 2026-11 오너 '버튼 여러 개 안 먹힘')
            room = greet.MAX_BUTTONS - len(draft.buttons)
            if room <= 0:
                await self._say(bot, draft, f"🔗 버튼은 최대 {greet.MAX_BUTTONS}개까지예요 (지금 {len(draft.buttons)}개 다 찼어요). "
                                            "아래 <code>✅ 이대로</code> 로 넘어가거나 <code>없음</code> 으로 비워요.")
                return True
            if len(btns) > room:
                await self._say(bot, draft, f"🔗 버튼은 최대 {greet.MAX_BUTTONS}개까지예요. 지금 {len(draft.buttons)}개라 "
                                            f"{room}개만 더 돼요 (보낸 건 {len(btns)}개).")
                return True
            draft.buttons = draft.buttons + btns             # 쌓기
            await self._ask_buttons(bot, draft)              # 더 추가하거나 ✅ 이대로
            return True

        # step == "when"
        if not (editing and text in KEEP):
            try:
                if draft.category == "greet":   # 🌅 인사멘트는 반복만
                    draft.kind, draft.at_time, draft.interval_min = parse_when(text)
                else:                           # 반복 + 한 번('내일 09:00' · '30분 뒤', 2027-01-01 채널 새 글)
                    draft.kind, draft.at_time, draft.interval_min, draft.at_ts = parse_time(text, self.svc.cfg.tz)
                    draft.post_now = False
            except ValueError as e:
                await self._say(bot, draft, f"❌ {e}")
                return True
        if draft.category == "greet":   # 🌅 인사멘트는 고정·유효기간·버튼 단계 생략 → 바로 미리보기
            await self._ask_confirm(bot, draft)
            return True
        await self._ask_pin(bot, draft)
        return True

    def _pin_kb(self, draft: Draft) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("📌 고정해서 올리기", callback_data=f"an:{draft.token}:pin1"),
             InlineKeyboardButton("고정 안 함", callback_data=f"an:{draft.token}:pin0")],
            [InlineKeyboardButton("🔕 조용히 보내기: 켜짐" if draft.silent else "🔔 알림 보내기 (누르면 조용히)",
                                  callback_data=f"an:{draft.token}:sil")]])

    async def _ask_pin(self, bot: Bot, draft: Draft) -> None:
        """5/7 고정 + 🔕 조용히(알림 없이) — 조용히는 눌러서 켜고 끄고, 고정 버튼을 누르면 다음으로."""
        draft.step = "pin"
        once = draft.kind == "once"
        await self._say(bot, draft, "<b>5/7 고정</b>할까요?"
                        + ("" if once else " (고정하면 지난 회차 공지는 지우고 새로 고정해요)")
                        + "\n🔔/🔕 아래 버튼으로 <b>알림 없이 조용히</b> 올릴 수도 있어요.", self._pin_kb(draft))

    async def _ask_keep(self, bot: Bot, draft: Draft) -> None:
        """6/7 반복 공지: 새 회차 올릴 때 지난 회차 글을 지울지(기본) 그대로 쌓을지."""
        draft.step = "keep"
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("🗑 지우고 새로 (기본)", callback_data=f"an:{draft.token}:keep1"),
            InlineKeyboardButton("📚 그대로 쌓기", callback_data=f"an:{draft.token}:keep0"),
        ]])
        await self._say(bot, draft, "<b>6/7 지난 회차 글</b>을 어떻게 할까요? (반복 공지일 때)\n"
                                    "• <b>지우고 새로</b> = 새 글 올릴 때 이전 회차 글을 지워요 (하나만 남음)\n"
                                    "• <b>그대로 쌓기</b> = 이전 글을 안 지워요 (글이 계속 쌓여요)", kb)

    async def _ask_limits(self, bot: Bot, draft: Draft) -> None:
        """7/7 (선택) 유효 기간·하루 시간대 제한. 안 쓰면 [⏭ 제한 없음]."""
        draft.step = "limits"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⏭ 제한 없음 (계속·종일)", callback_data=f"an:{draft.token}:nolimit")]])
        await self._say(bot, draft, "<b>7/7 기간·시간대 제한</b> (선택)\n"
                                    "특정 기간·시간대에만 올리고 싶으면 보내주세요 (둘 다 가능, 한 줄에 하나):\n"
                                    "• 기간: <code>10-01~10-31</code> (이 기간만 올림)\n"
                                    "• 하루 시간대: <code>9시~18시</code> (그 시간대에만)\n"
                                    "• 없으면 아래 버튼 또는 <code>없음</code>", kb)

    async def _ask_buttons(self, bot: Bot, draft: Draft) -> None:
        """(선택) URL 버튼 — 글자와 주소를 '글자 - 주소' 한 줄에 하나. 색은 줄 맨 앞 🔵🟢🔴, 여러 개 가능.
        인사말 버튼과 같은 입력이라 프리미엄 이모지 아이콘도 됨 (봇 주인이 프리미엄일 때)."""
        from . import greet   # 늦게 import (순환 방지) — MAX_BUTTONS
        draft.step = "buttons"
        rows = [[InlineKeyboardButton("⏭ 버튼 없이", callback_data=f"an:{draft.token}:nobtn")]]
        now = ""
        if draft.buttons:
            rows[0].insert(0, InlineKeyboardButton(f"✅ 이대로 ({len(draft.buttons)}개)",
                                                   callback_data=f"an:{draft.token}:keepbtn"))
            now = (f"\n\n📌 지금 <b>{len(draft.buttons)}개</b> 담겼어요 — 더 보내면 계속 <b>추가</b>돼요 "
                   f"(최대 {greet.MAX_BUTTONS}개). 다 됐으면 <code>✅ 이대로</code>, 비우려면 <code>없음</code>.")
        await self._say(bot, draft, "<b>🔗 URL 버튼</b> (선택) — 글 밑에 누르는 버튼을 달까요?\n"
                                    "• <code>글자 - https://주소</code> — 한 줄에 하나씩, 한 번에 여러 줄도 OK\n"
                                    "• <b>한 줄에 2개</b> 넣으려면 <code>|</code> 로: <code>렛츠벳 - 주소 | 벳더블유 - 주소</code>\n"
                                    "• <b>한 개씩 따로 보내도 쌓여요</b> (하나 보내고 또 보내면 추가)\n"
                                    "• 색: 줄 맨 앞에 🔵(파랑)·🟢(초록)·🔴(빨강)\n"
                                    "• 예: <code>🟢 테더코인 받기 - https://t.me/june0247</code>\n"
                                    "• 없으면 아래 버튼 또는 <code>없음</code>" + now,
                        InlineKeyboardMarkup(rows))

    async def _ask_confirm(self, bot: Bot, draft: Draft) -> None:
        from . import greet   # 늦게 import (순환 방지)
        draft.step = "confirm"
        keep = "" if draft.del_prev else " · 📚 이전 글 쌓기"
        lim = describe_limits(draft.start_ts, draft.end_ts, draft.active_from, draft.active_to, self.svc.cfg.tz)
        btn_note = f" · 🔗 버튼 {len(draft.buttons)}개" if draft.buttons else ""
        rich_note = " · 📊 표" if draft.rich else ""
        greet_note = (f" · 🌅 멘트 {len(draft.variants)}개 돌아가며"
                      if draft.category == "greet" and draft.variants else "")
        chan = await self.is_channel(draft.chat_id)
        if draft.kind == "once":   # 한 번짜리엔 '지난 회차 쌓기' 가 없음
            keep = ""
        when = "📤 지금 바로" if draft.post_now else describe_when(draft.kind, draft.at_time, draft.interval_min)
        await self._say(bot, draft, "👀 <b>미리보기</b> — " + ("📢 채널에 나갈 모양 그대로 · " if chan else "") +
                                    f"{when}{' · 🔕 조용히' if draft.silent else ''}"
                                    f"{' · 📌 고정' if draft.pin else ''}{keep}"
                                    f"{' · ' + lim if lim else ''}{rich_note}{btn_note}{greet_note}")
        save_cancel = [[
            InlineKeyboardButton("📤 지금 올리기" if draft.post_now else "✅ 저장", callback_data=f"an:{draft.token}:save"),
            InlineKeyboardButton("❌ 취소", callback_data=f"an:{draft.token}:cancel"),
        ]]
        try:
            if draft.rich:   # 📊 표 미리보기 — sendRichMessage 로 표 그대로 (URL 버튼·저장/취소 같이)
                res = await self._send_rich_buttons(bot, draft.ui_chat_id, json.loads(draft.rich),
                                                    draft.buttons, extra=save_cancel, target=draft.chat_id)
                mid = _msg_id(res)
                if mid:
                    draft.cleanup.append(mid)
            elif len(draft.media) >= 2:   # 앨범은 인라인 버튼을 못 달아 → 앨범 미리보기 + (버튼·저장/취소)는 바로 다음 메시지
                album = await self.send_album(bot, draft.ui_chat_id, draft.media, title=draft.title,
                                              text=draft.text, rules_chat=draft.chat_id, fmt=draft.fmt)
                for m in album:
                    draft.cleanup.append(m.message_id)
                kb = button_markup(draft.buttons, icons=not greet._icons_off[0] and not chan, extra=save_cancel)
                note = " (버튼은 올릴 땐 글 아래로 따로 올라가요)" if draft.buttons else ""
                sent = await self._say(bot, draft, f"👆 위가 미리보기예요 (사진 {len(draft.media)}장).{note} 저장할까요?", kb)
                if sent is not None:
                    draft.cleanup.append(sent.message_id)
            else:
                preview = await self.send_buttons(bot, draft.ui_chat_id, title=draft.title, text=draft.text,
                                                  media_type=draft.media_type, media_id=draft.media_id,
                                                  buttons=draft.buttons, extra=save_cancel,
                                                  rules_chat=draft.chat_id, fmt=draft.fmt)
                draft.cleanup.append(preview.message_id)
        except (TelegramError, mediastore.MediaLost) as e:
            again = "메뉴에서 다시 눌러주세요" if draft.in_dm else "다시 <code>.예약공지 만들기</code> 해주세요"
            await self._say(bot, draft, f"미리보기 실패: {esc(getattr(e, 'message', str(e)))}\n{again}.")
            self.drafts.pop(draft.key, None)

    async def _ask_media(self, bot: Bot, draft: Draft) -> None:
        """3/7 사진·영상 (선택) — 글을 먼저 쓰고 사진을 따로 올리는 관리자가 많음 (오너 요청 2026-10-05).
        사진·영상은 여러 장(최대 10장) 담을 수 있어요 (앨범). GIF·파일은 한 개만."""
        draft.step = "media"
        rows = [[InlineKeyboardButton("⏭ 사진 없이", callback_data=f"an:{draft.token}:nomedia")]]
        now = ""
        if draft.media:
            what = f"{MEDIA_LABEL.get(draft.media[0]['t'], '미디어')} {len(draft.media)}개" if len(draft.media) >= 2 \
                else MEDIA_LABEL.get(draft.media[0]["t"], "미디어")
            rows[0].insert(0, InlineKeyboardButton(f"✅ 지금 {what} 그대로", callback_data=f"an:{draft.token}:keepmedia"))
            now = f"\n(지금 담긴 게 있어요: {what} · 그대로 두려면 <code>그대로</code>)"
        await self._say(bot, draft, "<b>3/7 사진·영상</b>을 같이 올릴까요?\n"
                                    "• 사진·영상을 보내주세요 — <b>여러 장(최대 10장)</b>도 돼요 (앨범으로 올라가요)\n"
                                    "• GIF·파일은 한 개만 · 공지 글이 설명으로 붙어요\n"
                                    "• 없으면 <code>없음</code> 또는 아래 버튼" + now, InlineKeyboardMarkup(rows))

    async def _collect_prompt(self, bot: Bot, draft: Draft, *, first: bool = False, full: bool = False) -> None:
        """사진을 담는 동안 '📸 N장 담겼어요 · 더 보내거나 [✅ 이대로]'. 앨범을 여러 장 보내면 새 글을 계속 띄우지 않고
        이 안내 하나를 고쳐서 수를 갱신한다 (앨범은 메시지가 한꺼번에 와서 안내가 도배되는 걸 막음)."""
        n = len(draft.media)
        cap = " (최대 10장까지예요)" if full else ""
        body = (f"📸 <b>{n}장</b> 담겼어요{cap}. 더 보내거나, 이대로 다음으로 가려면 아래 버튼을 눌러주세요.\n"
                "(사진 없이 하려면 <code>없음</code>)")
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"✅ 이대로 ({n}장) 다음", callback_data=f"an:{draft.token}:mdone")]])
        if draft.media_prompt_id and not first:   # 이미 안내가 있으면 수만 고침 (도배 방지)
            try:
                await bot.edit_message_text(body, chat_id=draft.ui_chat_id, message_id=draft.media_prompt_id,
                                            parse_mode="HTML", reply_markup=kb)
                return
            except TelegramError:
                pass   # 지워졌거나 못 고치면 새로
        sent = await self._say(bot, draft, body, kb)
        if sent is not None:
            draft.media_prompt_id = sent.message_id

    async def _ask_when(self, bot: Bot, draft: Draft) -> None:
        draft.step = "when"
        if draft.category == "greet":   # 🌅 인사멘트: 시간대 프리셋 버튼 + 직접 입력
            now = (f"\n(지금: {describe_when(draft.kind, draft.at_time, draft.interval_min)} · "
                   f"<code>그대로</code>)") if draft.edit_id is not None else ""
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("🌅 아침 8시", callback_data=f"an:{draft.token}:gt:0800"),
                InlineKeyboardButton("🌞 점심 12시", callback_data=f"an:{draft.token}:gt:1200"),
                InlineKeyboardButton("🌙 저녁 7시", callback_data=f"an:{draft.token}:gt:1900"),
            ]])
            await self._say(bot, draft, "<b>언제</b> 올릴까요? 아래 시간대를 누르거나 직접 보내주세요.\n"
                                        "• 직접: <code>매일 08:30</code> · <code>평일 09:00</code> · "
                                        "<code>주말 11:00</code>" + now, kb)
            return
        now = (f"\n(지금: {describe_when(draft.kind, draft.at_time, draft.interval_min)} · "
               f"<code>그대로</code>)") if draft.edit_id is not None else ""
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📤 지금 바로 올리기", callback_data=f"an:{draft.token}:now")]])
        await self._say(bot, draft, "<b>4/7 언제</b> 올릴까요? (한 줄에 하나만, 또는 아래 <b>📤 지금 바로</b>)\n"
                                    "• <b>한 번만</b>: <code>내일 09:00</code> · <code>30분 뒤</code> · <code>오늘 21:00</code> · "
                                    "<code>01-05 10:00</code>\n"
                                    "• 매일 정해진 시각: <code>매일 09:00</code>\n"
                                    "• 요일: <code>매주 월 10:00</code> · <code>평일 09:00</code>\n"
                                    "• <b>매월 정해진 날</b>: <code>매월 15일 09:00</code> (없는 날은 말일)\n"
                                    "• 일정 간격: <code>반복 120</code>(분) · <code>반복 3시간</code>\n"
                                    "• 그 시각 맞춰 반복: <code>00:15 반복 4시간</code> (0시15분·4시15분·…)" + now, kb)

    async def on_callback(self, bot: Bot, query: CallbackQuery, parts: list[str]) -> None:
        token = (parts + [""])[0]
        draft = next((d for d in self.drafts.values() if d.token == token), None)
        try:
            await self._on_callback(bot, query, parts)
        finally:
            if draft is not None:
                self._saved(draft.key)

    async def _on_callback(self, bot: Bot, query: CallbackQuery, parts: list[str]) -> None:
        token, action = (parts + ["", ""])[:2]
        if token == "x":  # 1:1 미리보기의 [🗑 닫기]
            if not query.message or query.message.chat_id != query.from_user.id:
                await query.answer()  # 그룹 메시지에 위조 콜백을 붙여 봇 메시지를 지우는 것 방지
                return
            await query.answer()
            try:
                await bot.delete_message(query.message.chat_id, query.message.message_id)
            except TelegramError:
                pass
            return
        draft = next((d for d in self.drafts.values() if d.token == token), None)
        if not draft or draft.expires < time.time():
            await query.answer("만료됐어요. 다시 만들어주세요.")
            return
        if query.from_user.id != draft.user_id:
            await query.answer("만들고 있는 관리자만 누를 수 있어요.", show_alert=True)
            return
        draft.expires = time.time() + WIZARD_TTL
        if action in ("nomedia", "keepmedia", "mdone") and draft.step == "media":
            await query.answer()
            if action == "nomedia":
                draft.set_media([])
            draft.media_prompt_id = None   # 담기 끝 → 다음에 또 쓰지 않게
            await self._ask_when(bot, draft)
            return
        if action == "sil" and draft.step == "pin":   # 🔕 조용히 켜기/끄기 — 같은 안내의 버튼만 바꿈
            draft.silent = not draft.silent
            await query.answer("🔕 알림 없이 올려요" if draft.silent else "🔔 알림과 함께 올려요")
            try:
                await query.message.edit_reply_markup(reply_markup=self._pin_kb(draft))
            except (TelegramError, AttributeError):
                pass
            return
        if action in ("pin1", "pin0") and draft.step == "pin":
            draft.pin = action == "pin1"
            await query.answer()
            if draft.kind == "once":   # 한 번만 올리는 글은 '지난 회차'·'기간' 이 없음 → 바로 버튼
                draft.del_prev = True
                draft.start_ts = draft.end_ts = draft.active_from = draft.active_to = None
                await self._ask_buttons(bot, draft)
            else:
                await self._ask_keep(bot, draft)
            return
        if action == "now" and draft.step == "when" and draft.category != "greet":   # 📤 지금 바로 올리기
            now_ts = int(time.time())
            draft.kind, draft.at_time, draft.interval_min = "once", \
                datetime.fromtimestamp(now_ts, self.svc.cfg.tz).strftime("%m-%d %H:%M"), None
            draft.at_ts, draft.post_now = now_ts, True
            await query.answer()
            await self._ask_pin(bot, draft)
            return
        if action in ("keep1", "keep0") and draft.step == "keep":
            draft.del_prev = action == "keep1"
            await query.answer()
            await self._ask_limits(bot, draft)
            return
        if action == "nolimit" and draft.step == "limits":
            draft.start_ts = draft.end_ts = draft.active_from = draft.active_to = None
            await query.answer()
            await self._ask_buttons(bot, draft)
            return
        if action in ("nobtn", "keepbtn") and draft.step == "buttons":
            if action == "nobtn":
                draft.buttons = []
            await query.answer()
            await self._ask_confirm(bot, draft)
            return
        if action == "gdone" and draft.step == "body" and draft.category == "greet":   # 🌅 멘트 다 넣음 → 시각
            if not draft.variants:
                await query.answer("인사 멘트를 하나 이상 넣어주세요", show_alert=True)
                return
            draft.text = draft.variants[0]   # 미리보기·호환용 첫 멘트
            await query.answer()
            await self._ask_when(bot, draft)
            return
        if action == "gt" and draft.step == "when" and draft.category == "greet":   # 🌅 시간대 프리셋
            hhmm = (parts + ["", "", ""])[2]
            if len(hhmm) == 4 and hhmm.isdecimal():
                draft.kind, draft.at_time, draft.interval_min = "daily", f"{hhmm[:2]}:{hhmm[2:]}", None
                await query.answer()
                await self._ask_confirm(bot, draft)
            else:
                await query.answer()
            return
        if action == "cancel":
            await query.answer()
            await self._finish(bot, draft, "예약공지 만들기를 취소했어요.")
            return
        if action == "save" and draft.step == "confirm":
            draft.step = "saving"  # 두 번 눌러도 한 번만 (await 전에 바꿔야 동시에 온 두 번째가 막힘)
            await query.answer("올리는 중…" if draft.post_now else "저장했어요!")
            await self._save(bot, draft)
            return
        await query.answer()

    async def _save(self, bot: Bot, draft: Draft) -> None:
        db, perms = self.svc.db, self.svc.perms
        # 만드는 사이 관리자에서 내려왔을 수도 있으니 저장 직전에 캐시 말고 지금 상태로 확인
        try:
            perms.forget(draft.chat_id)
            allowed = await perms.is_admin(bot, draft.chat_id, draft.user_id)
        except TelegramError:
            allowed = False  # 봇이 나간 방 등
        if not allowed:
            await self._finish(bot, draft, "그 그룹의 관리자만 예약공지를 저장할 수 있어요. 저장하지 않았어요.")
            return
        fields = dict(kind=draft.kind, at_time=draft.at_time, interval_min=draft.interval_min,
                      title=draft.title, text=draft.text, media_type=draft.media_type,
                      media_id=draft.media_id, media_list=media_json(draft.media),
                      pin=int(draft.pin), del_prev=int(draft.del_prev),
                      start_ts=draft.start_ts, end_ts=draft.end_ts,
                      active_from=draft.active_from, active_to=draft.active_to, fmt=draft.fmt,
                      buttons=json.dumps(draft.buttons, ensure_ascii=False) if draft.buttons else None,
                      category=draft.category, rich=draft.rich, silent=int(draft.silent),
                      variants=json.dumps(draft.variants, ensure_ascii=False) if draft.variants else None)
        once = draft.kind == "once"
        if once:   # 한 번짜리: 그 시각(지금 바로면 지금)에 한 번
            fields["at_ts"] = int(time.time()) if draft.post_now else draft.at_ts
        if draft.edit_id:
            if not await db.update_schedule(draft.chat_id, draft.edit_id, **fields):
                await self._finish(bot, draft, f"예약공지 #{draft.edit_id} 는 그사이 삭제됐어요. 저장하지 않았어요.")
                return
            sid = draft.edit_id
        else:
            if await db.count_schedules(draft.chat_id) >= MAX_PER_CHAT:
                await self._finish(bot, draft, f"예약공지는 방당 {MAX_PER_CHAT}개까지예요. 저장하지 않았어요.")
                return
            at_ts = fields.pop("at_ts", None)
            sid = await db.add_schedule(draft.chat_id, created_by=draft.user_id, at_ts=at_ts, **fields)
        if once:   # 수정해서 다시 예약하는 한 번짜리(이미 올라가 꺼진 것)도 다시 켬
            await db._write("UPDATE schedules SET enabled=1, last_sent=NULL WHERE id=?", (sid,))
        await db.log_mod(draft.chat_id, draft.user_id, None, "schedule",
                         f"#{sid} {html_plain(draft.title) if draft.fmt == 'html' else draft.title}")
        when = describe_when(draft.kind, draft.at_time, draft.interval_min)
        if draft.post_now:   # 📤 지금 바로: 저장한 그 글을 바로 올림 (30초 틱과 겹쳐도 publish 가 한 번만 차지)
            await self._finish(bot, draft, await self._post_now(bot, draft, sid))
            return
        if draft.category == "greet":
            await self._finish(bot, draft, f"✅ 🌅 인사멘트 <code>#{sid}</code> {'수정' if draft.edit_id else '저장'}: "
                                           f"{when} · 멘트 <b>{len(draft.variants)}개</b> (그 시각마다 돌려가며 하나씩)")
            return
        await self._finish(bot, draft, f"✅ 예약공지 <code>#{sid}</code> {'수정' if draft.edit_id else '저장'}: "
                                       f"{when}{' · 📌' if draft.pin else ''}{' · 📊 표' if draft.rich else ''} "
                                       f"{draft.title if draft.fmt == 'html' else esc(draft.title)}")

    async def _post_now(self, bot: Bot, draft: Draft, sid: int) -> str:
        """📤 지금 바로 올리기 — 이용 기간 확인 → publish → 결과 한 줄 (HTML)."""
        name = draft.title if draft.fmt == "html" else esc(draft.title)
        if not await self.can_post(draft.chat_id):
            await self.svc.db._write("UPDATE schedules SET enabled=0 WHERE id=?", (sid,))
            where = ("채널에 연결된 방의 이용 기간이 끝나서" if await self.is_channel(draft.chat_id)
                     else "이용 기간이 끝나서")
            return f"⚠️ {where} 못 올렸어요. 글은 <code>#{sid}</code> 로 저장해 뒀어요 (🗓️ 목록에서 다시 올릴 수 있어요)."
        row = await self.svc.db.get_schedule(draft.chat_id, sid)
        await self.publish(bot, row)
        after = await self.svc.db.get_schedule(draft.chat_id, sid)
        if after and after["last_msg_id"]:
            return f"📤 올렸어요 <code>#{sid}</code>{' · 🔕 조용히' if draft.silent else ''} {name}"
        return f"⚠️ 텔레그램이 글을 안 받아 줬어요 <code>#{sid}</code>. 소담 권한(글 올리기)을 확인하고 🗓️ 목록에서 다시 올려 주세요."

    async def _cleanup(self, bot: Bot, draft: Draft) -> None:
        if draft.cleanup:
            try:
                await bot.delete_messages(draft.ui_chat_id, draft.cleanup[:100])
            except TelegramError:
                pass

    async def _finish(self, bot: Bot, draft: Draft, text: str) -> None:
        if self.drafts.get(draft.key) is draft:
            del self.drafts[draft.key]
        await self._cleanup(bot, draft)
        # 1:1 에서 만들었으면 예약공지 목록(버튼 메뉴)으로 돌아가는 버튼
        kb = (InlineKeyboardMarkup([[InlineKeyboardButton("🗓️ 예약공지 목록", callback_data=f"m:sc:{draft.chat_id}")]])
              if draft.in_dm and draft.chat_id != draft.user_id else None)
        await bot.send_message(draft.ui_chat_id, text, parse_mode="HTML", reply_markup=kb)
