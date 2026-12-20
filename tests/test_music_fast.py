"""🎵 '소담아 ○○ 틀어' 바로 신청 + 실수 보고 오탐 줄이기: python tests/run_all.py music_fast

실제 사례 2026-12-15 '🧠 어제 소담 실수 23건': 15건이 '○○ 틀어'. 실제 신청은 대기열에 잘 들어갔는데
① AI 를 거쳐 25초 상한·빈 답·'«' 한 글자 ② 'A 틀어 + B 틀어' 두 번째 곡이 4초 간격에 막힘
③ 노래방처럼 연달아 신청한 걸 '다시 요청'·'불만'(곡 제목 속 '거짓말')으로 셈
④ #27187 '삭제하지 못했습니다' 를 '했다'로 셈 + 답장한 글 지우는 AI 동작이 없었음.
"""
import asyncio
from types import SimpleNamespace

from fake_llm import Room
from fakes import FakeMsg, fake_user, runner
from test_music import CHAT, MEMBER, ready, world

from sodam import tools, whyfail
from sodam.panels import admintools
from sodam.panels import music as M
from sodam.permissions import Role

test, run_all = runner()


@test
def fast_songs_takes_plain_song_requests_only():
    f = M.fast_songs
    assert f("아이유 밤편지 틀어줘") == ["아이유 밤편지"]
    assert f("희재 틀어") == ["희재"] and f("아스터 클럽노래 틀어라") == ["아스터 클럽노래"]
    assert f("한사람을위한노래 틀어줘 + 심장이없어틀어 + 잘가요내사랑틀어") == ["한사람을위한노래", "심장이없어", "잘가요내사랑"]
    assert f("헤어져줘서고마워 + 벗 필헌 틀어") == ["헤어져줘서고마워", "벗 필헌"], "앞 조각은 제목만 써도 됨"
    assert f("나를 사랑했다는 네 거짓말 틀어~") == ["나를 사랑했다는 네 거짓말"]
    # 판단이 필요한 말은 AI 로 (resume·video·볼륨·되묻기·다른 뜻)
    for t in ("노래 틀어", "다시 틀어", "이거 틀어줘", "아까 그거 틀어", "뮤비로 밤편지 틀어", "에어컨 틀어", "노래소리 10",
              "노래소리 10 + 박상민 한 사람을 위한 노래 틀어줘", "밤편지 틀어줄래?", "다음 곡 틀어", "아무거나 틀어",
              "밤편지 + 좋니", "a 틀어 + b 틀어 + c 틀어 + d 틀어 + e 틀어 + f 틀어"):
        assert f(t) is None, t


@test
async def plus_request_queues_every_song_without_the_gap_block():
    db, svc, bot = await world()
    await ready(db)
    msg = FakeMsg(CHAT, MEMBER, "소담아 첫곡 틀어 + 둘째곡 틀어 + 셋째곡 틀어")
    assert await M.fast_request(svc, bot, msg, Role.MEMBER, "첫곡 틀어 + 둘째곡 틀어 + 셋째곡 틀어")
    assert [r for r in msg.replies if "찾는 중" in r] == [r for r in msg.replies], msg.replies
    assert len(msg.replies) == 3 and not any("초에 한 번" in r for r in msg.replies), "두 번째 곡부터 4초 간격에 막히면 안 됨"
    # 그 뒤 바로 또 = 예전처럼 간격 검사 (연타 막기는 그대로)
    m2 = FakeMsg(CHAT, MEMBER, "소담아 넷째곡 틀어")
    assert await M.fast_request(svc, bot, m2, Role.MEMBER, "넷째곡 틀어")
    assert m2.replies and "초에 한 번" in m2.replies[0]
    # 뮤직봇 끈 방은 AI 로 넘김
    await db.set_setting(CHAT, "music_enabled", False)
    assert not await M.fast_request(svc, bot, FakeMsg(CHAT, MEMBER, "x"), Role.MEMBER, "밤편지 틀어")
    assert not await M.fast_request(svc, bot, FakeMsg(8, MEMBER, "x"), Role.MEMBER, "밤편지 틀어"), "1:1 은 아님"


@test
async def ai_tool_second_play_in_one_answer_is_not_blocked():
    db, svc, bot = await world()
    await ready(db)
    c = tools.ToolCtx(svc, bot, CHAT, MEMBER, Role.MEMBER, {})
    assert "접수" in await M.t_music(c, {"action": "play", "query": "첫곡"})
    assert "접수" in await M.t_music(c, {"action": "play", "query": "둘째곡"}), "한 답변의 두 번째 곡도 신청"
    assert sum("찾는 중" in x[2] for x in bot.named("send_message")) == 2


@test
async def group_message_goes_straight_to_music_without_ai():
    r = await Room().open()
    await ready(r.db)
    m = await r.say(fake_user(5, "멤버"), "소담아 아이유 밤편지 틀어줘")
    assert not r.llm.calls, "AI 를 안 불러야 함"
    assert m.replies and "찾는 중" in m.replies[0], m.replies


def _row(trigger, answer="", steps="[]", ts=1000, rid=1):
    return {"id": rid, "trigger": trigger, "answer": answer, "steps": steps, "events": "[]", "status": "answered", "ts": ts}


@test
def mistake_report_ignores_back_to_back_song_requests():
    ok = '[{"tool": "music", "w": 1, "gate": "ok"}]'
    row = _row("이런 널 어떻게잊어 틀어", steps=ok)
    later = [_row("마음이 돌아선 너에게 틀어", ts=1060, rid=2)]
    assert not whyfail.analyze(row, later, ["소담아 나를 사랑했다는 네 거짓말 틀어"]), "다른 곡 신청·제목 속 '거짓말'은 실수 아님"
    # 소리 7 → 5 처럼 잘 된 노래 조작 뒤 또 조절 = 다시 요청 아님 (#27024)
    vol = _row("노래소리 7", steps='[{"tool": "music", "w": 1, "gate": "ok"}]')
    assert not whyfail.analyze(vol, [_row("노래소리 5", ts=1030, rid=2)])
    # 진짜 불만은 그대로
    assert [f.code for f in whyfail.analyze(row, [], ["왜 안 틀어 거짓말이네"])] == ["complaint"]
    assert [f.code for f in whyfail.analyze(row, [], ["아니 왜 안 틀어"])] == ["complaint"], "'틀어'로 끝나도 불만은 불만"
    # 신청이 실패(도구 안 됨)하고 같은 곡을 또 신청 = 다시 요청 그대로
    bad = _row("밤편지 틀어", steps='[{"tool": "music", "w": 1, "gate": "error"}]')
    assert "redo" in [f.code for f in whyfail.analyze(bad, [_row("밤편지 틀어", ts=1060, rid=2)])]


@test
def claim_regex_skips_negated_did():
    assert not whyfail.CLAIM.search("내리는 기능이 없어 삭제하지 못했습니다.")
    assert not whyfail.CLAIM.search("뮤트 안 했어요")
    assert whyfail.CLAIM.search("뮤트했어요") and whyfail.CLAIM.search("알림 안내 완료")


@test
async def room_control_delete_removes_the_replied_message():
    r = await Room().open(admins={1})
    boss = fake_user(1, "대표")
    target = SimpleNamespace(message_id=55, from_user=fake_user(9, "광고"))
    req = FakeMsg(Room.CHAT, boss, "브라더벳 제휴내려줘", reply_to=target)
    ctx = tools.ToolCtx(r.svc, r.bot, Room.CHAT, boss, Role.ADMIN, await r.db.get_settings(Room.CHAT))
    ctx.request_msg = req
    out = await admintools.t_room_control(ctx, {"action": "delete"})
    assert "지웠" in out, out
    assert any(c[0] in ("delete_message", "delete") and 55 in [x for x in c if isinstance(x, int)] or
               (c[0] == "delete_message" and c[2] == 55) for c in r.bot.calls), r.bot.calls
    ctx.request_msg = FakeMsg(Room.CHAT, boss, "이거 지워")             # 답장 없음 → 안내
    assert "답장" in await admintools.t_room_control(ctx, {"action": "delete"})


@test
def reply_this_song_is_played_without_ai():
    """2026-12-20 오너 '소담아 이거 틀어줘 했을 때 빨리 틀어져야 해' — 답장한 글로 바로 신청."""
    from types import SimpleNamespace as N
    user, bot = N(is_bot=False), N(is_bot=True)
    rq = M.reply_query
    m = lambda src: N(reply_to_message=src)       # noqa: E731
    assert rq("이거 틀어줘", m(N(audio=object(), text=None, caption=None, from_user=user))) == ""
    assert rq("이거 틀어", m(N(audio=None, voice=None, document=None, text="https://youtu.be/abc 이거 좋음", from_user=user))) \
        == "https://youtu.be/abc"
    assert rq("틀어줘", m(N(audio=None, voice=None, document=None, text="아이유 밤편지", from_user=user))) == "아이유 밤편지"
    assert rq("이 노래 틀어줘", m(N(audio=None, voice=None, document=None, text="아이유 밤편지 틀어줘", from_user=user))) \
        == "아이유 밤편지", "남이 친 '○○ 틀어줘' 에 답장 → 끝의 '틀어줘'는 뗌"
    assert rq("이거 틀어줘", m(N(audio=None, voice=None, document=None, text="🎵 지금 곡: 밤편지", from_user=bot))) is None, \
        "봇 카드에 '이거 틀어' = 다시 틀기일 수 있음 → AI"
    assert rq("이거 뭐야", m(N(audio=None, voice=None, document=None, text="아이유 밤편지", from_user=user))) is None
    assert rq("이거 틀어줘", N(reply_to_message=None)) is None


@test
async def reply_this_goes_straight_to_play():
    db, svc, bot = await world()
    await ready(db)
    from types import SimpleNamespace as N
    src = N(audio=None, voice=None, document=None, text="아이유 밤편지", caption=None, from_user=fake_user(9, "남"))
    msg = FakeMsg(CHAT, MEMBER, "소담아 이거 틀어줘", reply_to=src)
    assert await M.fast_request(svc, bot, msg, Role.MEMBER, "이거 틀어줘")
    assert msg.replies and "아이유 밤편지" in msg.replies[0] and "찾는 중" in msg.replies[0], msg.replies


@test
def last_working_way_is_tried_first_and_gone_videos_stop_early():
    from sodam.voice import music
    order = music.Source._try_order(["ck"], ["p1", "p2"])
    pref = music.Source._prefer(order, "ckway")
    assert pref[0] == ("ck", "p1") and sorted(pref, key=str) == sorted(order, key=str), "지난번에 된 쿠키+WARP 를 맨 앞으로 (순서만 바뀜)"
    assert music.Source._prefer(order, None) == order
    assert music.Source._prefer(order, "ck") == order, "쿠키만 된 건 순서 안 바꿈 (WARP 먼저가 맞음)"
    import os, sys, tempfile
    from pathlib import Path
    from types import SimpleNamespace as N

    class DownloadError(Exception):
        pass
    calls = []

    class YDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    old = sys.modules.get("yt_dlp")
    sys.modules["yt_dlp"] = N(YoutubeDL=YDL, utils=N(DownloadError=DownloadError))
    os.environ["MUSIC_PROXY"] = "socks5://127.0.0.1:40000,socks5://127.0.0.1:40001"
    try:
        d = tempfile.mkdtemp()
        y = music.Source(Path(d))
        (Path(d) / "music_auth").mkdir()
        (Path(d) / "music_auth" / "a.txt").write_text("x")
        music.WAY_GAP, gap = 0, music.WAY_GAP

        def only_combo(ydl):        # 쿠키+WARP 만 통함 (2026-12 실측)
            calls.append((bool(ydl.opts.get("cookiefile")), bool(ydl.opts.get("proxy"))))
            if ydl.opts.get("cookiefile") and ydl.opts.get("proxy"):
                return "ok"
            raise DownloadError("ERROR: [youtube] x: Sign in to confirm you're not a bot")
        assert y._run(only_combo) == "ok"
        first = len(calls)
        calls.clear()
        assert y._run(only_combo) == "ok" and calls == [(True, True)], ("둘째 곡부턴 된 방식 바로", first, calls)

        def gone(ydl):
            calls.append(1)
            raise DownloadError("ERROR: [youtube] x: Video unavailable. This video is not available")
        calls.clear()
        try:
            y._run(gone)
        except music.MusicError:
            pass
        assert len(calls) == music.GONE_MAX, ("없는 영상은 몇 번만", len(calls))
    finally:
        music.WAY_GAP = gap
        os.environ.pop("MUSIC_PROXY", None)
        if old is None:
            sys.modules.pop("yt_dlp", None)
        else:
            sys.modules["yt_dlp"] = old


if __name__ == "__main__":
    asyncio.run(run_all())
