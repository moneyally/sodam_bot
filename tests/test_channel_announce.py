"""📢 채널 예약 = 그룹방 예약공지와 같은 화면·마법사 (2027-01-01 오너 '그룹방 쪽이 쉽던데 그대로, 미리보기부터 전부').

- 채널 허브 🗓️ → m:sc:<채널> (그룹방과 같은 화면·같은 버튼), 권한 = 그 채널의 텔레그램 관리자·오너
- 채널 ID 는 예약공지 화면에서만 열림 (방 설정 같은 다른 화면은 그대로 막힘)
- 마법사 끝까지 → schedules 에 채널로 저장 → run_due 가 채널에 올림, 연결된 방 이용이 끝나면 안 올림
- 채널엔 움직이는 이모지·버튼 앞 이모지가 안 나감 (Bot API 9.4 · 공지채널 실측) → 미리보기·발송 둘 다 보통 이모지, 안내 한 줄
- 🤖 AI 작업은 검색 소식·글쓰기만, 📤 다른 방에도 = 채널도 대상
python tests/test_channel_announce.py"""
import json
import sys
import time

from channel_world import BOSS, CH, ROOM, STRANGER, World
from fakes import FakeMsg, FakeQuery, fake_user, runner
from telegram import MessageEntity

from sodam import announce, handlers
from sodam.util import channel_html

test, run_all = runner()
EMO_ID = "5368324170671202286"
EMO = f'<tg-emoji emoji-id="{EMO_ID}">🔥</tg-emoji>'


def labels(q) -> list[str]:
    return [b.text for r in q.kb.inline_keyboard for b in r] if q.kb else []


def datas(q) -> list[str]:
    return [b.callback_data for r in q.kb.inline_keyboard for b in r] if q.kb else []


def icon(b):
    return getattr(b, "icon_custom_emoji_id", None) or (b.api_kwargs or {}).get("icon_custom_emoji_id")


def shown(q) -> str:
    return q.edits[-1] if q.edits else ""


async def rich_say(w, uid, text, html):
    """움직이는 이모지가 든 글 (텔레그램이 주는 것처럼 entities + text_html)."""
    w._mid += 1
    m = FakeMsg(uid, fake_user(uid), text, message_id=w._mid)
    m.entities = (MessageEntity("custom_emoji", text.index("🔥"), 2, custom_emoji_id=EMO_ID),)
    m.text_html = html
    m.forward_origin = None
    await handlers.on_private(handlers_update(m), w.ctx)
    return m


def handlers_update(m):
    from types import SimpleNamespace
    return SimpleNamespace(message=m)


async def wizard_to_confirm(w, *, body_rich=True, button="🔵 문의 - https://t.me/sodam_33"):
    q = await w.press(BOSS, f"m:scn:{CH}")
    assert "아래 안내대로" in q.answers[0][0], q.answers
    await w.say(BOSS, "새해 공지")
    if body_rich:
        await rich_say(w, BOSS, "불꽃 🔥 이벤트", f"불꽃 {EMO} 이벤트")
    else:
        await w.say(BOSS, "그냥 공지")
    await w.say(BOSS, "없음")
    await w.say(BOSS, "매일 09:00")
    draft = w.svc.announcer.drafts[(BOSS, BOSS)]
    cq = FakeQuery(BOSS, fake_user(BOSS))
    for a in ("pin0", "keep1", "nolimit"):
        await w.svc.announcer.on_callback(w.bot, cq, [draft.token, a])
    await w.say(BOSS, button)
    await w.svc.announcer.on_callback(w.bot, cq, [draft.token, "keepbtn"])
    assert draft.step == "confirm", draft.step
    return draft, cq


# ── 화면 ──────────────────────────────────────────────────
@test
async def channel_hub_opens_the_same_announce_screen():
    w = await World().open()
    q = await w.press(BOSS, f"m:ch:{CH}")
    assert f"m:sc:{CH}" in datas(q), datas(q)                     # 🗓️ 예약 글 = 그룹방 예약공지 화면 (뮤테이션: m:chs 로 두면 실패)
    q = await w.press(BOSS, f"m:sc:{CH}")
    assert "🗓️ <b>예약공지</b>" in shown(q) and "채널에 공지를" in shown(q), shown(q)
    chan_labels = labels(q)
    group = await w.press(BOSS, f"m:sc:{ROOM}")                    # 같은 사람이 관리하는 그룹방 화면과 버튼 글자가 같다
    assert chan_labels == labels(group), (chan_labels, labels(group))
    assert f"m:ch:{CH}" in datas(q) and f"m:g:{ROOM}" in datas(group)   # ⬅️ 뒤로만 다름: 채널 허브로
    await w.db.close()


@test
async def only_channel_admins_and_only_announce_screens():
    w = await World().open()
    q = await w.press(STRANGER, f"m:sc:{CH}")                      # 채널 관리자 아님 → 막힘
    assert q.answers[0][1] and "관리자만" in q.answers[0][0], q.answers
    q = await w.press(BOSS, f"m:g:{CH}")                           # 방 설정 허브는 채널 ID 로 안 열림 (뮤테이션: 모든 화면 허용하면 실패)
    assert q.answers[0][1] and "없는 그룹" in q.answers[0][0], q.answers
    q = await w.press(BOSS, "m:sc:-1009999999999")                 # 등록 안 된 채널
    assert q.answers[0][1] and "없는 그룹" in q.answers[0][0], q.answers
    q = await w.press(BOSS, f"m:in:{CH}:crsummary")                # 대화 요약 AI 작업은 채널에서 못 엶 (위조 버튼)
    assert q.answers[0][1] and "없는 그룹" in q.answers[0][0], q.answers
    q = await w.press(BOSS, f"m:scs:{CH}")
    assert labels(q) == ["🔎 웹 검색 소식", "✍️ 글쓰기", "⬅️ 뒤로"], labels(q)   # 채널엔 검색 소식·글쓰기만
    q = await w.press(BOSS, f"m:in:{CH}:crremind")                 # ⏰ 알람은 채널도
    assert "알람 문구" in shown(q), shown(q)
    await w.db.close()


# ── 마법사 → 저장 → 발송 ──────────────────────────────────
@test
async def wizard_saves_for_channel_and_preview_matches_channel():
    w = await World().open()
    draft, cq = await wizard_to_confirm(w)
    dm = [c[2] for c in w.sent_to(BOSS)]
    assert any("📢 올릴 채널" in t and "대표 &lt;공지&gt; 채널" in t for t in dm), dm   # 어디에 올리는지 채널 이름
    assert any("보통 이모지로 나가요" in t for t in dm), dm           # 움직이는 이모지 넣자마자 안내 (뮤테이션: 안내 빼면 실패)
    assert any("📢 채널에 나갈 모양 그대로" in t for t in dm), dm
    preview = [c for c in w.sent_to(BOSS) if "이벤트" in c[2]][-1]
    assert "<tg-emoji" not in preview[2] and "🔥" in preview[2], preview[2]   # 미리보기 = 채널 모양 (뮤테이션: 안 빼면 실패)
    await w.svc.announcer.on_callback(w.bot, cq, [draft.token, "save"])
    rows = await w.db.schedules(CH)
    assert len(rows) == 1 and rows[0]["fmt"] == "html" and EMO in rows[0]["text"]   # 저장은 원본 그대로 (그룹방으로 복사해도 살게)
    await w.svc.announcer.publish(w.bot, rows[0])
    posted = w.sent_to(CH)[-1]
    assert "<tg-emoji" not in posted[2] and "불꽃 🔥 이벤트" in posted[2], posted[2]
    btn = posted[3]["reply_markup"].inline_keyboard[0][0]
    assert btn.url == "https://t.me/sodam_33" and btn.style == "primary"   # 버튼·색은 채널에도 그대로
    fin = w.sent_to(BOSS)[-1]
    assert fin[3]["reply_markup"].inline_keyboard[0][0].callback_data == f"m:sc:{CH}"   # 끝나면 채널 예약공지 목록으로
    await w.db.close()


@test
async def group_preview_still_keeps_animated_emoji():
    w = await World().open()
    ann = w.svc.announcer
    m = await ann.send(w.bot, BOSS, title="", text=f"a {EMO}", media_type=None, media_id=None, rules_chat=ROOM, fmt="html")
    assert "<tg-emoji" in w.bot.calls[-1][2], w.bot.calls[-1]       # 그룹방은 그대로 움직이는 이모지
    await ann.send(w.bot, BOSS, title="", text=f"a {EMO}", media_type=None, media_id=None, rules_chat=CH, fmt="html")
    assert "<tg-emoji" not in w.bot.calls[-1][2], w.bot.calls[-1]
    assert m is not None
    # 버튼 앞 이모지: 채널이면 빼고(색은 남김), 그룹방이면 그대로
    btns = [["문의", "https://t.me/x", EMO_ID, "success"]]
    await ann.send_buttons(w.bot, BOSS, title="", text="b", media_type=None, media_id=None, buttons=btns, rules_chat=CH)
    b = w.bot.calls[-1][3]["reply_markup"].inline_keyboard[0][0]
    assert not icon(b) and b.style == "success", b
    await ann.send_buttons(w.bot, BOSS, title="", text="b", media_type=None, media_id=None, buttons=btns, rules_chat=ROOM)
    b = w.bot.calls[-1][3]["reply_markup"].inline_keyboard[0][0]
    assert icon(b) == EMO_ID, b
    assert channel_html('x <tg-emoji emoji-id="1">🔤</tg-emoji>y') == "x y"   # 네모 글자 이모지는 통째로 ('abc' 안 뜨게)
    await w.db.close()


@test
async def channel_posts_only_while_linked_room_is_active():
    w = await World().open(billing=True)
    sid = await w.db.add_schedule(CH, kind="interval", at_time=None, interval_min=60, title="", text="정기 공지",
                                  media_type=None, media_id=None, pin=False, created_by=BOSS)
    await w.db._write("UPDATE schedules SET last_sent=? WHERE id=?", (int(time.time()) - 7200, sid))
    ann = w.svc.announcer
    assert await ann.can_post(CH)                                  # 연결된 방이 체험 중 → 올림
    await ann.run_due(w.bot)
    assert any("정기 공지" in c[2] for c in w.sent_to(CH)), w.sent_to(CH)   # (뮤테이션: run_due 가 paid_features 만 보면 실패)
    await w.db._write("UPDATE subscriptions SET trial_until=?, paid_until=NULL WHERE chat_id=?", (int(time.time()) - 60, ROOM))
    assert not await ann.can_post(CH)
    assert not await w.db.get_subscription(CH)                     # 채널 ID 로 체험이 새로 생기지 않음 (뮤테이션: paid_features(CH) 먼저 물으면 실패)
    await w.db._write("UPDATE schedules SET last_sent=? WHERE id=?", (int(time.time()) - 7200, sid))
    n = len(w.sent_to(CH))
    await ann.run_due(w.bot)
    assert len(w.sent_to(CH)) == n                                 # 방 이용이 끝나면 채널 공지도 멈춤
    q = await w.press(BOSS, f"m:sc:{CH}")
    assert "연결돼 있지 않아서" in shown(q), shown(q)
    await w.db._write("UPDATE channels SET room_id=NULL WHERE chat_id=?", (CH,))
    announce._CHANNEL_CACHE.clear()
    assert not await ann.can_post(CH)                              # 연결된 방이 없으면 못 올림
    await w.db.close()


# ── 복사 · 옛 한 번 예약 ──────────────────────────────────
@test
async def copy_from_room_to_channel_and_back():
    w = await World().open()
    sid = await w.db.add_schedule(ROOM, kind="daily", at_time="10:00", interval_min=None, title="방 공지", text="본문",
                                  media_type=None, media_id=None, pin=False, created_by=BOSS,
                                  buttons=json.dumps([["문의", "https://t.me/x", None, "danger"]]))
    q = await w.press(BOSS, f"m:scx:{ROOM}:{sid}")
    assert f"m:scx:{ROOM}:{sid}:{CH}" in datas(q), datas(q)        # 대상에 내 채널도 (뮤테이션: 채널 안 넣으면 실패)
    await w.press(BOSS, f"m:scx:{ROOM}:{sid}:{CH}")
    rows = await w.db.schedules(CH)
    assert len(rows) == 1 and rows[0]["title"] == "방 공지" and json.loads(rows[0]["buttons"])[0][3] == "danger"
    q = await w.press(BOSS, f"m:scx:{CH}:{rows[0]['id']}")
    assert f"m:scx:{CH}:{rows[0]['id']}:{ROOM}" in datas(q)         # 채널 → 방도
    # 대화 요약 AI 작업은 채널로 복사 대상이 아님
    sid2 = await w.db.add_schedule(ROOM, kind="daily", at_time="10:00", interval_min=None, title="", text="핵심 3줄",
                                   media_type=None, media_id=None, pin=False, created_by=BOSS, action="ai", skill="summary")
    q = await w.press(BOSS, f"m:scx:{ROOM}:{sid2}")
    assert not any(d.endswith(f":{CH}") for d in datas(q)), datas(q)
    await w.db.close()


@test
async def old_one_time_channel_posts_still_listed():
    w = await World().open()
    did = await w.draft(BOSS)
    from sodam import composer
    await composer.update(w.db, did, body="<b>한 번</b>")
    await w.press(BOSS, f"m:cp:{did}:sc")
    await w.say(BOSS, "내일 09:00")
    q = await w.press(BOSS, f"m:sc:{CH}")
    assert f"m:chs:{CH}" in datas(q) and "한 번 예약 글 1개" in shown(q), (shown(q), datas(q))
    q = await w.press(BOSS, f"m:ch:{CH}")
    assert "🗓️ 예약 글 (1)" in labels(q), labels(q)                # 허브 숫자 = 새 예약공지 + 한 번 예약 글
    await w.db.close()


@test
async def channel_list_pages_through_every_channel():
    """내 채널 목록이 20개에서 잘려 다음 쪽이 없던 것 (2027-01-01 오너: 49개 중 '전총업 제휴'가 안 보임)."""
    w = await World().open()
    for i in range(40):
        await w.db._write("INSERT INTO channels(chat_id, title, active, can_post) VALUES(?,?,1,1)",
                          (-1007000000000 - i, f"채널{i:02d}"))
    await w.db._write("INSERT INTO channels(chat_id, title, active, can_post) VALUES(?,?,1,1)", (-1003938989188, "➜ 전총업 제휴"))
    seen, page, guard = [], 0, 0
    while guard < 10:
        q = await w.press(1, f"m:chl:{page}")                    # 1 = 오너 (모든 채널)
        seen += [b.text for r in q.kb.inline_keyboard for b in r if (b.callback_data or "").startswith("m:ch:")]
        nxt = [b.callback_data for r in q.kb.inline_keyboard for b in r if b.text == "다음 ▶️"]
        if not nxt:
            break
        page, guard = int(nxt[0].split(":")[2]), guard + 1
    assert len(seen) == 42 and any("전총업 제휴" in t for t in seen), (len(seen), seen[-3:])   # 전부 보임 (뮤테이션: 쪽 넘기기 없으면 실패)
    assert "(42개)" in shown(await w.press(1, "m:chl"))
    q = await w.press(1, "m:chl:99")                             # 없는 쪽 = 마지막 쪽
    assert "◀️ 이전" in labels(q) and "다음 ▶️" not in labels(q)
    await w.db.close()


if __name__ == "__main__":
    sys.exit(run_all())
