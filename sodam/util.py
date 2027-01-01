import asyncio
import html
import re
import time
from collections import deque
from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from telegram.error import NetworkError, TelegramError

esc = html.escape

# 움직이는 이모지(custom_emoji)·굵게 같은 '서식' — 이게 있으면 글자만(msg.text) 저장하면 사라짐 → 텔레그램 HTML 로 보관.
# 봇이 움직이는 이모지를 보내려면 봇 주인이 텔레그램 프리미엄이거나(방·1:1 직접 발송) Fragment 추가 아이디 필요 (Bot API).
RICH_ENTITIES = frozenset({"custom_emoji", "bold", "italic", "underline", "strikethrough", "spoiler", "code", "pre",
                           "text_link", "blockquote", "expandable_blockquote"})
_TAG = re.compile(r"<[^>]+>")


def rich_html(msg) -> str | None:
    """메시지 글·설명에 서식(움직이는 이모지 등)이 있으면 그 텔레그램 HTML, 없으면 None (그냥 글자)."""
    ents = (msg.entities if msg.text else msg.caption_entities) or ()
    if not any(e.type in RICH_ENTITIES for e in ents):
        return None
    return msg.text_html if msg.text else msg.caption_html


def rich_of(msg) -> dict | None:
    """네이티브 리치 메시지(표·수식 등, Bot API 10.1 sendRichMessage)의 원본 dict({blocks, is_rtl, …}).
    PTB 22.8 은 rich_message 를 몰라 api_kwargs 에 원본 dict 가 그대로 남는다 (실측). blocks 없으면 None.
    ⚠️ PTB 는 api_kwargs 를 dict 가 아니라 MappingProxyType(읽기전용)으로 줌 → isinstance(dict) 는 False 라 놓침
       (2026-11-21 실측: 오너가 표 보냈는데 '글이나 사진 보내주세요' 폴백만 떴음). Mapping 으로 봐야 잡힘.
    돌려줄 땐 평범한 dict 로(쓰는 쪽이 json.dumps·수정하니까). 단일 출처 — 자동답글·예약공지 다 이걸 씀."""
    ak = getattr(msg, "api_kwargs", None)
    rm = ak.get("rich_message") if isinstance(ak, Mapping) else None
    return dict(rm) if (isinstance(rm, Mapping) and rm.get("blocks")) else None


_RICH_MEDIA = ("photo", "video", "animation", "audio", "document", "voice_note")


def _media_file_id(v):
    """받은 미디어 칸 → file_id. 사진은 크기별 PhotoSize 목록(가장 큰 것), 나머지는 객체 하나."""
    if isinstance(v, (list, tuple)):
        sizes = [x for x in v if isinstance(x, Mapping) and x.get("file_id")]
        if not sizes:
            return None
        best = max(sizes, key=lambda x: (x.get("width", 0) * x.get("height", 0), x.get("file_size", 0)))
        return best["file_id"]
    if isinstance(v, Mapping):
        return v.get("file_id")
    return None


def _rich_block_input(node):
    if isinstance(node, (list, tuple)):
        return [_rich_block_input(x) for x in node]
    if not isinstance(node, Mapping):
        return node
    out = {k: _rich_block_input(v) for k, v in node.items()}
    t = out.get("type")
    if t in _RICH_MEDIA and t in node:
        v = node[t]
        if not (isinstance(v, Mapping) and "media" in v):          # 이미 보내는 모양이면 그대로
            fid = _media_file_id(v)
            if fid:
                media = {"type": t, "media": fid}
                if out.pop("has_spoiler", None) and t in ("photo", "video", "animation"):
                    media["has_spoiler"] = True
                out[t] = media
    elif t == "list_item":
        out.pop("label", None)                                     # 받을 때만 있는 칸
    return out


def rich_input(rich: dict) -> dict:
    """받은 리치 메시지(RichMessage) → 보낼 모양(InputRichMessage).
    받을 땐 사진 칸이 크기별 PhotoSize 목록·영상은 Video 객체인데, 보낼 땐 InputMediaPhoto 처럼
    {"type":"photo","media":file_id} 여야 한다 (아니면 'field "photo" must be of type object' 거절,
    2026-12-14 꼬꼬의 소통방 예약공지 미리보기 실측). 목록 항목의 label 도 받을 때만 있는 칸이라 뺀다.
    표·글 블록은 양쪽 모양이 같아 그대로 — 이미 보내는 모양인 블록(table_blocks 등)도 그대로 통과."""
    out = {"blocks": _rich_block_input((rich or {}).get("blocks") or [])}
    if (rich or {}).get("is_rtl"):
        out["is_rtl"] = True
    return out


def table_blocks(rows, *, header: bool = True) -> dict:
    """사람이 읽는 2차원 표(rows) → 네이티브 리치 메시지(sendRichMessage) 입력 blocks.
    받은 표를 되쏘는 게 아니라 **처음부터 조립** — announce.send_rich_message 로 보냄 (왕복 실측된 셀 구조 그대로).
    rows[0] = 머리글(header=True 일 때). 셀 = 글자(str) 또는 URL 셀 ('url', 보이는글자, 주소) 튜플.
    새 기능이 표를 보내려면 이걸로 blocks 만들어 announce.send_rich_message 에 넘기면 됨."""
    cells = []
    for i, row in enumerate(rows):
        line = []
        for cell in row:
            if isinstance(cell, (tuple, list)) and len(cell) == 3 and cell[0] == "url":
                c = {"text": {"type": "url", "text": str(cell[1]), "url": str(cell[2])}}
            else:
                c = {"text": str(cell)}
            if header and i == 0:
                c["is_header"] = True
            line.append(c)
        cells.append(line)
    return {"blocks": [{"type": "table", "cells": cells}]}


def html_balanced(s: str) -> bool:
    """여는·닫는 태그 짝이 맞는지 (잘린 HTML 을 그대로 저장하지 않게)."""
    stack = []
    for close, name in re.findall(r"<(/?)([a-z-]+)[^>]*>", s or ""):
        if not close:
            stack.append(name)
        elif not stack or stack.pop() != name:
            return False
    return not stack


# 프리미엄 '글자' 커스텀 이모지의 fallback 네모 (🔠🔡🔢🔣🔤 = U+1F520~U+1F524). 봇 주인이 프리미엄이 아니면
# 텔레그램이 커스텀 이모지 발송을 거절(Document_invalid) → 글자로 폴백할 때 이 네모가 'abc' 처럼 떠서 글이 깨져 보인다.
# 그래서 글자 폴백·목록 표시에선 이 '글자 이모지'를 통째로 뺀다 (보통 이모지 💰💗😀 는 그 기본 이모지로 그대로).
_TOFU_EMOJI = re.compile(r"<tg-emoji\b[^>]*>[\U0001F520-\U0001F524]</tg-emoji>")


def html_plain(s: str) -> str:
    """텔레그램 HTML → 보이는 글자 (길이 재기·목록 표시용). 움직이는 이모지는 대신 보이는 기본 이모지로.
    단 봇이 못 띄우는 '글자' 커스텀 이모지(fallback 이 🔤 등 네모)는 통째로 뺀다 (예전: 글이 'abc abc' 로 깨짐)."""
    return html.unescape(_TAG.sub("", _TOFU_EMOJI.sub("", s or "")))


_HTML_TOKEN = re.compile(r"<tg-emoji\b[^>]*>.*?</tg-emoji>|<[^>]+>|&#?\w+;|[^<&]", re.S)


def html_truncate(s: str, limit: int) -> str:
    """텔레그램 HTML 을 보이는 글자 limit 개까지 자르고 열린 태그를 닫음 (움직이는 이모지는 통째로 — 반쪽 태그 X).
    짝이 안 맞는 HTML 이면 글자만 잘라서 이스케이프."""
    s = s or ""
    if not html_balanced(s):
        p = html_plain(s)
        return esc(p[:limit] + ("…" if len(p) > limit else ""))
    out, stack, n = [], [], 0
    for tok in _HTML_TOKEN.findall(s):
        if tok.startswith("<tg-emoji"):
            n += 1                     # 움직이는 이모지 하나 = 한 글자
        elif tok.startswith("</"):
            if stack:
                stack.pop()
            out.append(tok)
            continue
        elif tok.startswith("<"):
            m = re.match(r"<([a-z-]+)", tok)
            if m and not tok.endswith("/>"):
                stack.append(m.group(1))
            out.append(tok)
            continue
        else:
            n += 1
        if n > limit:
            out.append("…")
            break
        out.append(tok)
    out.extend(f"</{name}>" for name in reversed(stack))
    return "".join(out)


# 🎞 모션 배너(텔레모션): 큰 광고를 커스텀 이모지 조각으로 쪼개 격자로 이어 친 글. 전체폭 스페이서가 없으면
# 격자가 좁게 짜부라져 줄이 어긋나 계단으로 깨진다 (오픈소스 telegram-premium-emojis MIT·공식 custom-emoji 문서).
# 안 보이는 점자 공백(U+2800) 한 줄을 끝에 붙여 꽉 찬 폭으로 → 정렬 유지. 모션배너 재전송·예약공지 둘 다 이걸 쓴다.
BANNER_SPACER = "⠀" * 30
_CUSTOM_EMOJI_TAG = re.compile(r"<tg-emoji\b")
_CUSTOM_EMOJI_FULL = re.compile(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji>", re.S)


def strip_custom_emoji(s: str) -> str:
    """<tg-emoji emoji-id=…>😀</tg-emoji> → 😀 (안의 일반 이모지만). 봇 주인이 프리미엄이 아니라
    커스텀 이모지 발송이 거절될 때 글자 폴백용 (예약공지·인사의 글자 폴백과 같은 취지)."""
    return _CUSTOM_EMOJI_FULL.sub(r"\1", s or "")


def channel_html(s: str) -> str:
    """채널에 올릴 모양: 움직이는(커스텀) 이모지를 보통 이모지로, 네모(🔤 등) 글자 이모지는 통째로 뺌.
    텔레그램은 봇의 커스텀 이모지를 1:1·그룹방에서만 살리고 채널에선 거절 없이 조용히 뺌
    (Bot API 9.4 · 2027-01-01 소담 봇 공지채널 실측) → 미리보기도 이 모양이어야 '미리보기랑 다름'이 없음."""
    return strip_custom_emoji(_TOFU_EMOJI.sub("", s or ""))


def banner_spacer(html: str, min_tiles: int = 4) -> str:
    """커스텀 이모지 조각이 min_tiles 개 이상인 '배너' HTML 이면 전체폭 스페이서 한 줄을 끝에 붙인다.
    조각이 적은 보통 글(이모지 한두 개)은 그대로. 이미 붙어 있으면 그대로."""
    if not html or len(_CUSTOM_EMOJI_TAG.findall(html)) < min_tiles:
        return html
    if html.rstrip().endswith(BANNER_SPACER):
        return html
    return html.rstrip("\n") + "\n" + BANNER_SPACER


# 이름 꾸밈용 투명 글자 (실제 2026-10-05 베베방: 'ㅤㅤ춘식이'·'ㅤㅤㅤㅤ정실장' = 한글 채움 U+3164 — 멤버 4,553명 중 167명이 투명 글자·이모지)
_NAME_FILLERS = frozenset("ㅤᅟᅠﾠ⠀​‌‍⁠﻿")


def name_key(s: str | None) -> str:
    """이름 비교용 열쇠: 꾸밈 글꼴(𝕊𝔼ℂ𝕆ℕ𝔻·𝐍𝐞𝐰)은 보통 글자로(NFKC), 투명 글자·이모지·기호·띄어쓰기는 빼고, 소문자.
    'ㅤㅤ춘식이' → '춘식이', '💗지영💗' → '지영', '𝕊𝔼ℂ𝕆ℕ𝔻' → 'second'."""
    import unicodedata
    t = unicodedata.normalize("NFKC", s or "")
    out = "".join(ch for ch in t if ch.isalnum() and ch not in _NAME_FILLERS).lower()
    # 'ㅣ로이ㅣ' 처럼 낱자모를 꾸밈 막대로 쓴 이름 → 낱자모 뺌 (이름이 낱자모뿐이면 그대로: 'ㅇㅇ')
    bare = "".join(ch for ch in out if not ("ᄀ" <= ch <= "ᇿ" or "ㄱ" <= ch <= "ㆎ"))
    return bare or out


def display_name(first: str | None, last: str | None = None, username: str | None = None) -> str:
    name = " ".join(x for x in (first, last) if x).strip()
    return name or (f"@{username}" if username else "알 수 없음")


def user_name(user) -> str:
    """telegram.User 또는 DB Row 둘 다 받는다."""
    get = user.get if isinstance(user, dict) else (lambda k: user[k] if k in user.keys() else None) \
        if hasattr(user, "keys") else (lambda k: getattr(user, k, None))
    return display_name(get("first_name"), get("last_name"), get("username"))


_INT = re.compile(r"-?\d{1,18}")  # SQLite INTEGER(int64) 범위 안


STALE_SEC = 300


def sent_at(msg) -> int | None:
    """메시지를 보낸 시각(epoch). 받은 시각이 아니라서 재시작 뒤 밀린 메시지도 원래 시각 그대로. 모르면 None."""
    d = getattr(msg, "date", None)
    return int(d.timestamp()) if isinstance(d, datetime) else None


def is_stale(msg, sec: int = STALE_SEC) -> bool:
    """재시작 동안 쌓였다 늦게 받은 메시지인지 (AI 답·끼어들기는 건너뜀, 입장·관리는 그대로 처리)."""
    ts = sent_at(msg)
    return ts is not None and time.time() - ts > sec


def to_int(s: str) -> int | None:
    """'--5', '²', 19자리 이상 같은 값에서 int()·SQLite 가 터지지 않게. 정수 문자열이 아니면 None."""
    return int(s) if isinstance(s, str) and _INT.fullmatch(s) else None


def iyeyo(name: str) -> str:
    """'소담' → '소담이에요', '나비' → '나비예요' (받침 유무에 맞춰)."""
    last = name[-1:] or " "
    has_final = "가" <= last <= "힣" and (ord(last) - 0xAC00) % 28 != 0
    return name + ("이에요" if has_final else "예요")


def josa(word: str, pair: str = "을를") -> str:
    """받침에 맞는 조사: josa('스팸') → '스팸을', josa('도박사이트') → '도박사이트를'. pair 는 '을를','이가','은는','과와'.
    한글이 아니면 '을(를)' 식으로."""
    last = word[-1:] or " "
    if not "가" <= last <= "힣":
        return f"{word}{pair[0]}({pair[1]})"
    return word + (pair[0] if (ord(last) - 0xAC00) % 28 else pair[1])


def mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{esc(name)}</a>'


_DURATION = re.compile(r"^(\d+)\s*(m|min|분|h|시간|d|일|w|주)?$", re.I)
_UNIT_MIN = {"m": 1, "min": 1, "분": 1, "h": 60, "시간": 60, "d": 1440, "일": 1440, "w": 10080, "주": 10080}


def clip_mid(text: str, limit: int) -> str:
    """limit 자를 넘으면 앞 65%·뒤 30% 를 남기고 가운데를 '…(중간 N자 생략)…' 으로 (Codex TruncationPolicy).
    도구 결과 끝의 합계·마지막 줄이 조용히 잘려 나가지 않게."""
    if len(text) <= limit:
        return text
    head, tail = limit * 13 // 20, limit * 3 // 10
    return f"{text[:head]}\n…(중간 {len(text) - head - tail}자 생략)…\n{text[len(text) - tail:]}"


MAX_DURATION_MIN = 366 * 1440  # 이보다 길면 None (timedelta OverflowError·텔레그램 한도 방지)


def parse_duration(text: str) -> int | None:
    """'30m', '2시간', '1d', '45' → 분. 형식이 아니거나 366일을 넘으면 None."""
    m = _DURATION.match(text.strip())
    if not m:
        return None
    minutes = int(m.group(1)) * _UNIT_MIN[(m.group(2) or "m").lower()]
    return minutes if minutes <= MAX_DURATION_MIN else None


def human_minutes(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440}일"
    if minutes % 60 == 0:
        return f"{minutes // 60}시간"
    return f"{minutes}분"


def fmt_time(ts: int, tz: ZoneInfo, fmt: str = "%m/%d %H:%M") -> str:
    return datetime.fromtimestamp(ts, tz).strftime(fmt)


def day_start(tz: ZoneInfo, days_ago: int = 0) -> int:
    now = datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp()) - days_ago * 86400


PERIODS = {
    "오늘": 0, "today": 0,
    "어제": 1, "yesterday": 1,
    "주간": 6, "이번주": 6, "week": 6, "7일": 6,
    "월간": 29, "이번달": 29, "month": 29, "30일": 29,
    "전체": -1, "all": -1,
}


def period_since(word: str, tz: ZoneInfo) -> tuple[int, str]:
    """기간 단어 → (시작 타임스탬프, 표시 이름). 끝이 없음 ('어제' = 어제 0시부터 지금까지) — 집계는 period_range."""
    days = PERIODS.get(word.strip().lower(), 0) if word else 0
    if days < 0:
        return 0, "전체"
    label = {0: "오늘", 1: "어제부터", 6: "최근 7일", 29: "최근 30일"}.get(days, "오늘")
    return day_start(tz, days), label


def period_range(word: str, tz: ZoneInfo) -> tuple[int, int | None, str]:
    """기간 단어 → (시작, 끝(없으면 지금까지), 표시 이름). '어제' = [어제 0시, 오늘 0시) 한국 시각
    (실제 버그: '어제 몇 개 말했어?' 에 오늘 것까지 더한 숫자 — period_since 는 끝이 없었음)."""
    days = PERIODS.get(word.strip().lower(), 0) if word else 0
    if days == 1:
        return day_start(tz, 1), day_start(tz, 0), "어제"
    since, label = period_since(word, tz)
    return since, None, label


class RateLimiter:
    """키별 최근 60초 호출 수 제한."""
    def __init__(self):
        self._hits: dict[tuple, deque[float]] = {}
        self._calls = 0

    def allow(self, key: tuple, per_minute: int) -> bool:
        now = time.monotonic()
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_minute:
            return False
        q.append(now)
        self._calls += 1
        if self._calls % 1000 == 0:  # 가끔 빈 키 정리 (사람 수만큼 계속 쌓이지 않게)
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] > 60]:
                del self._hits[k]
        return True


_BG: set = set()


def post_temp(bot, chat_id: int, text: str, seconds: int = 120) -> None:
    """방에 안내를 올리고 seconds 뒤 지운다 (백그라운드, 실패는 무시).
    지울 글은 DB 에도 적어 그 사이 재시작돼도 지운다 (sodam/persist.py, 봇에 bind 된 DB)."""
    from . import persist   # 늦게 import (persist → db → util)

    async def run():
        try:
            sent = await bot.send_message(chat_id, text, parse_mode="HTML")
        except TelegramError:
            return
        db = persist.db_of(bot)
        if db is not None:
            try:
                await persist.remember_delete(db, bot, chat_id, sent.message_id, seconds)
            except Exception:
                pass
        await asyncio.sleep(seconds)
        await persist.delete_now(db, bot, chat_id, sent.message_id)
    task = asyncio.create_task(run())
    _BG.add(task)
    task.add_done_callback(_BG.discard)


RETRY_DELAY = 3.0


def surely_unsent(e: BaseException) -> bool:
    """연결 자체가 안 된 네트워크 오류 = 텔레그램이 요청을 못 받음 → 다시 보내도 중복 없음.
    응답만 끊긴 경우(서버가 응답 없이 끊음·읽기 시간 초과)는 이미 보내졌을 수 있어서 False."""
    return isinstance(e, NetworkError) and isinstance(e.__cause__, (httpx.ConnectError, httpx.ConnectTimeout,
                                                                    httpx.PoolTimeout))


async def send_retry(make, *, dup_ok: bool = False, tries: int = 2):
    """make() = 보내기 코루틴을 새로 만드는 함수. 네트워크 오류면 RETRY_DELAY 뒤 다시 보낸다.
    dup_ok=False(방에 보이는 글): 확실히 안 보내진 경우만 다시 → 같은 글이 두 번 올라가지 않게."""
    for i in range(tries):
        try:
            return await make()
        except NetworkError as e:
            if i == tries - 1 or not (dup_ok or surely_unsent(e)):
                raise
            await asyncio.sleep(RETRY_DELAY)
