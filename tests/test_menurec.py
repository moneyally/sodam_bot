"""🍽 메뉴 추천 (sodam/menurec.py). 2026-12-13 오너. python tests/run_all.py test_menurec"""
import random
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeBot, fake_user, make_db, make_svc, runner  # noqa: E402

from sodam import menurec  # noqa: E402
from sodam.permissions import Role  # noqa: E402
from sodam.tools import ToolCtx  # noqa: E402

test, run_all = runner()
U = fake_user(5, "손님", "guest")


def _slot_tagged(name):
    for n, slots, tags in menurec.MENUS:
        if n == name:
            return slots, tags
    return (), ()


@test
async def pick_returns_distinct_from_slot_pool():
    r = random.Random(1)
    got = menurec.pick("야식", n=3, rng=r)
    assert len(got) == 3 and len(set(got)) == 3, got
    for name in got:
        slots, _ = _slot_tagged(name)
        assert "야식" in slots, f"{name} 은 야식용 아님 {slots}"


@test
async def slot_none_can_pick_any():
    r = random.Random(2)
    got = menurec.pick(None, n=5, rng=r)
    assert len(got) == 5 and len(set(got)) == 5


@test
async def mood_biases_toward_matching_tags():
    # '해장' 기분이면 해장 태그 메뉴가 더 자주 나와야 (가중 1+3*hits)
    def share(moods):
        hit = 0
        for s in range(400):
            name = menurec.pick("점심", moods=moods, n=1, rng=random.Random(s))[0]
            _, tags = _slot_tagged(name)
            if "해장" in tags:
                hit += 1
        return hit
    assert share(["해장"]) > share([]) + 30, (share(["해장"]), share([]))


@test
async def slot_now_follows_korea_hour():
    def at(h):   # 그 한국 시각(h시)이 되게 now 맞춤
        return 86400 * 10 + h * 3600 - menurec.KST_OFFSET
    assert menurec.slot_now(at(2)) == "야식"
    assert menurec.slot_now(at(8)) == "아침"
    assert menurec.slot_now(at(12)) == "점심"
    assert menurec.slot_now(at(18)) == "저녁"
    assert menurec.slot_now(at(23)) == "야식"


def _ctx(bot, chat_id=-100):
    async def reply(t, **k):
        bot.calls.append(("reply", t))
        return SimpleNamespace(message_id=1)
    return SimpleNamespace(chat_id=chat_id, user=U, role=Role.MEMBER, svc=None, bot=bot,
                           reply=reply, msg=SimpleNamespace(reply_to_message=None))


@test
async def command_replies_then_cooldown_blocks():
    menurec._last.clear()
    bot = FakeBot()
    await menurec.c_lunch(_ctx(bot))
    rep = [c for c in bot.calls if c[0] == "reply"]
    assert rep and "점심 추천" in rep[0][1], rep
    # 바로 또 치면 쿨다운으로 안 나감
    await menurec.c_lunch(_ctx(bot))
    assert len([c for c in bot.calls if c[0] == "reply"]) == 1, "쿨다운 동작"


@test
async def any_command_uses_current_time_slot():
    menurec._last.clear()
    bot = FakeBot()
    await menurec.c_any(_ctx(bot))
    rep = [c for c in bot.calls if c[0] == "reply"]
    assert rep, "뭐먹지는 지금 시각 시간대로 추천"
    assert any(s in rep[0][1] for s in menurec.SLOTS), rep[0][1]


@test
async def ai_tool_food_pick_slot_mood_count():
    db = await make_db()
    svc = await make_svc(db, admins=())
    ctx = ToolCtx(svc, FakeBot(), -100, U, Role.MEMBER, {})
    out = await menurec.t_food_pick(ctx, {"slot": "밤", "mood": ["매움"], "count": 2})   # 밤→야식 별칭
    assert "야식" in out and out.count(",") == 1, out   # 2개 = 쉼표 1
    out2 = await menurec.t_food_pick(ctx, {"slot": "점심", "count": 99})   # 5개로 깎임
    assert out2.count(",") == 4, out2


@test
async def new_menu_added_by_one_line_is_framework():
    # 하드코딩 프리셋이 아니라 (이름, 시간대, 태그) 한 줄 = 자동 포함
    before = len(menurec.MENUS)
    menurec.MENUS.append(("테스트메뉴", ("야식",), ("분식", "매움")))
    try:
        got = menurec.pick("야식", n=len(menurec.MENUS), rng=random.Random(0))
        assert "테스트메뉴" in got, "새 메뉴가 풀에 들어가야"
    finally:
        menurec.MENUS[:] = menurec.MENUS[:before]


if __name__ == "__main__":
    run_all()
