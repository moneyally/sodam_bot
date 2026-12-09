"""🧩 이모지 역질문 카드 (프레임워크): python tests/run_all.py emojiwizard
종류 → 디자인(페이지) → 움직임 → 확인 카드. 사진은 디자인 건너뜀. 상태는 토큰 arg 에 담겨 재시작에 삶.
뮤테이션:
 1) _step_of 가 사진인데 design 요구 → photo_skips_design FAIL
 2) start 가 reply_markup 없이 보냄 → start_posts_a_button_card FAIL
 3) design 페이지네이션 '다음' 안 만듦 → design_step_paginates FAIL
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeBot, fake_user, make_db, make_svc, runner  # noqa: E402

from sodam.panels import emojiwizard as W  # noqa: E402

test, run_all = runner()
ROOM = -100777
MEM = fake_user(30, "멤버", "mem")


async def _world():
    db = await make_db()
    svc = await make_svc(db, admins=())
    await db.ensure_chat(ROOM, "방")
    return db, svc, FakeBot()


@test
async def step_order_and_photo_skips_design():
    assert W._step_of({}) == "type"
    assert W._step_of({"type": "text"}) == "design"
    assert W._step_of({"type": "text", "design": 2}) == "motion"
    assert W._step_of({"type": "text", "design": 2, "motion": "flip"}) == "confirm"
    # 사진은 재질 디자인이 없어 바로 움직임으로
    assert W._step_of({"type": "photo"}) == "motion"


@test
async def start_posts_a_button_card():
    db, svc, bot = await _world()
    await W.start(svc, bot, ROOM, MEM, SimpleNamespace(message_id=5), text="청담")
    sends = [x for x in bot.calls if x[0] == "send_message"]
    assert sends and sends[-1][3].get("reply_markup"), "버튼 카드가 떠야"
    assert "어떤 이모지로" in sends[-1][2], sends[-1][2]
    assert "답장" in sends[-1][2], "자유 답장 안내(footer)가 있어야"


@test
async def design_step_paginates_and_motion_shows():
    db, svc, bot = await _world()
    txt, kb = await W._render(svc, ROOM, {"u": MEM.id, "type": "text"})
    assert "디자인" in txt
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("다음" in x for x in labels), "디자인 많으면 '다음' 페이지 버튼"
    # 움직임 단계
    txt2, kb2 = await W._render(svc, ROOM, {"u": MEM.id, "type": "text", "design": 2})
    labels2 = [b.text for row in kb2.inline_keyboard for b in row]
    assert any("뒤집기" in x for x in labels2) and any("정지" in x for x in labels2)


@test
async def confirm_then_only_requester_can_press():
    from sodam.menu import PanelCtx
    db, svc, bot = await _world()
    # 확인 단계 렌더
    d = {"u": MEM.id, "type": "text", "design": 2, "motion": "flip"}
    txt, kb = await W._render(svc, ROOM, d)
    assert "이대로 만들까" in txt and any("만들기" in b.text for row in kb.inline_keyboard for b in row)
    # 다른 사람이 누르면 거절
    other = PanelCtx(svc, bot, 999, ROOM, [])
    scr = await W._wz(other, {**d, "go": 1})
    assert scr is W.menu.EXPIRED, "요청자만 눌러야"


if __name__ == "__main__":
    run_all()
