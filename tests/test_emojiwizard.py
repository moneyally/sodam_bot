"""🧩 이모지 역질문 카드 (프레임워크): python tests/run_all.py emojiwizard
종류 → 재질 → 색상 → 움직임·효과 → 타일배치 → 확인 (개별 카드). 사진은 재질·색상 건너뜀.
무지개는 색 하나뿐이라 색 단계 건너뜀. 전광판은 타일=가로1줄 고정이라 타일 단계 건너뜀.
상태는 토큰 arg 에 담겨 재시작에 삶.
뮤테이션:
 1) _step_of 가 재질/색상 단계를 건너뛰면 → step_order FAIL
 2) start 가 reply_markup 없이 보냄 → start_posts_a_button_card FAIL
 3) 색상 카드가 재질로 안 거름(유리에 빨강 보임) → color_filtered FAIL
 4) _build 가 design 안 넘기고 골드로 감 → build_passes_picked_color FAIL (오너 '노란색 하드코딩' 버그)
 5) 움직임 카드에 blur(흐림) 없음 / 타일 카드에 가로1줄 없음 → motion_and_tiles_cards FAIL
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
async def step_order_skips_right_axes():
    assert W._step_of({}) == "type"
    assert W._step_of({"type": "text"}) == "material"
    assert W._step_of({"type": "text", "material": "chrome"}) == "color"
    assert W._step_of({"type": "text", "material": "chrome", "design": 3}) == "motion"
    assert W._step_of({"type": "text", "material": "chrome", "design": 3, "motion": "flip"}) == "tiles"
    assert W._step_of({"type": "text", "material": "chrome", "design": 3, "motion": "flip", "tiles": "row"}) == "confirm"
    # 무지개는 색 하나뿐 → 재질 고를 때 design 자동 → 색 단계 건너뜀
    assert W._step_of({"type": "text", "material": "holo", "design": 8}) == "motion"
    # 전광판은 타일=가로1줄 고정이라 타일 단계 없음
    assert W._step_of({"type": "billboard", "material": "chrome", "design": 2, "motion": "none"}) == "confirm"
    # 사진은 재질·색상 건너뜀
    assert W._step_of({"type": "photo"}) == "motion"
    assert W._step_of({"type": "photo", "motion": "none"}) == "tiles"
    assert W._step_of({"type": "photo", "motion": "none", "tiles": "auto"}) == "confirm"


@test
async def start_posts_a_button_card():
    db, svc, bot = await _world()
    await W.start(svc, bot, ROOM, MEM, SimpleNamespace(message_id=5), text="청담")
    sends = [x for x in bot.calls if x[0] == "send_message"]
    assert sends and sends[-1][3].get("reply_markup"), "버튼 카드가 떠야"
    assert "어떤 이모지로" in sends[-1][2], sends[-1][2]
    assert "답장" in sends[-1][2], "자유 답장 안내(footer)가 있어야"


@test
async def color_filtered_by_material():
    db, svc, bot = await _world()
    # 재질 카드: 금속·유리·무지개
    txt, kb = await W._render(svc, ROOM, {"u": MEM.id, "type": "text"})
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any("금속" in x for x in labels) and any("유리" in x for x in labels) and any("무지개" in x for x in labels)
    # 유리 색상 카드: 유리에 있는 색(파랑·핑크·민트)만, 빨강·실버는 없음
    txt2, kb2 = await W._render(svc, ROOM, {"u": MEM.id, "type": "text", "material": "glass"})
    assert "색 골라" in txt2
    cl = [b.text for row in kb2.inline_keyboard for b in row]
    assert any("핑크" in x for x in cl) and any("파랑" in x for x in cl)
    assert not any("빨강" in x for x in cl) and not any("실버" in x for x in cl), "유리엔 빨강·실버 없음"


@test
async def materials_and_colors_are_plenty():
    db, svc, bot = await _world()
    # 재질 카드: 금속·유리·무지개·네온·불 5개 (오너 '재질 이거밖에없나')
    _, kb = await W._render(svc, ROOM, {"u": MEM.id, "type": "text"})
    mats = [b.text for row in kb.inline_keyboard for b in row]
    for want in ("금속", "유리", "무지개", "네온", "불"):
        assert any(want in x for x in mats), f"{want} 재질 있어야: {mats}"
    # 불은 색 하나뿐 → 색 단계 건너뜀 (재질 고르면 design 자동)
    assert len(W.COLORS["fire"]) == 1
    # 금속 색 9개(페이지 넘어감) · 유리 6개 (오너 '색도 이거밖에없나')
    assert len(W.COLORS["chrome"]) >= 9 and len(W.COLORS["glass"]) >= 6


@test
async def motion_paginates_with_next():
    db, svc, bot = await _world()
    base = {"u": MEM.id, "type": "text", "material": "chrome", "design": 3}
    # 1페이지: 정지·뒤집기 + '다음' 버튼 (오너 '다음버튼이없네')
    _, kb = await W._render(svc, ROOM, base)
    m = [b.text for row in kb.inline_keyboard for b in row]
    assert any("정지" in x for x in m) and any("뒤집기" in x for x in m)
    assert any("다음" in x for x in m), "움직임 많으면 '다음' 페이지 버튼이 있어야"
    # 2페이지: 흐림(블러)·네온 (오너 '효과·블러도')
    _, kb2 = await W._render(svc, ROOM, {**base, "pg": 1})
    m2 = [b.text for row in kb2.inline_keyboard for b in row]
    assert any("흐림" in x for x in m2) and any("이전" in x for x in m2)


@test
async def tiles_card_has_row_and_grid():
    db, svc, bot = await _world()
    _, kb = await W._render(svc, ROOM, {"u": MEM.id, "type": "text", "material": "chrome", "design": 3, "motion": "none"})
    t = [b.text for row in kb.inline_keyboard for b in row]
    assert any("가로 1줄" in x for x in t) and any("격자" in x for x in t)


@test
async def build_passes_picked_color_not_gold():
    """오너 버그: 색을 골라도 골드로 나옴 → _build 가 고른 design(색 템플릿)·타일·움직임을 그대로 넘겨야."""
    import sodam.panels.tileemoji as TE
    db, svc, bot = await _world()
    captured: dict = {}

    async def fake_make(ctx, a):
        captured.update(a)
        return "ok"
    orig = TE.t_make_emoji
    TE.t_make_emoji = fake_make
    try:
        # 유리 핑크(=템플릿 6) + 블러 + 가로1줄 고름 → 골드(2) 아니어야
        await W._build(svc, bot, ROOM, {"u": MEM.id, "type": "text", "material": "glass",
                                        "design": 6, "motion": "blur", "tiles": "row", "tx": "절루강"})
        assert captured.get("design") == 6, f"고른 색(6)이 넘어가야 (골드 아님): {captured.get('design')}"
        assert captured.get("motion") == "blur" and captured.get("tiles") == "row"
        assert captured.get("source") == "text" and captured.get("_picked") is True
        # 전광판은 타일 가로1줄 고정
        captured.clear()
        await W._build(svc, bot, ROOM, {"u": MEM.id, "type": "billboard", "material": "chrome",
                                        "design": 1, "motion": "none", "tx": "절루강"})
        assert captured.get("design") == 1 and captured.get("tiles") == "row"
        assert "motion" not in captured, "정지면 motion 안 넘김"
    finally:
        TE.t_make_emoji = orig


@test
async def build_shows_notice_instead_of_silence():
    """오너 '만들기 눌렀는데 8분째 아무 말 없음': 한도초과 등 안내 문자열을 버리지 말고 보내야.
    + 진짜 역할로 실행(오너는 한도 면제) — MEMBER 로 박으면 오너가 한도에 걸림."""
    import sodam.panels.tileemoji as TE
    db, svc, bot = await _world()
    seen: dict = {}

    async def fake_cap(ctx, a):
        seen["role"] = int(ctx.role)             # 진짜 역할이 넘어왔는지
        return "커스텀 이모지는 한 사람 하루 5개까지예요."   # quiet 안 켬 = 안내 문자열
    orig = TE.t_make_emoji
    TE.t_make_emoji = fake_cap
    svc.perms.owner_ids = {MEM.id}               # 이 사람을 오너로 → _build 가 OWNER 로 실행해야 (한도 면제)
    try:
        await W._build(svc, bot, ROOM, {"u": MEM.id, "type": "text", "material": "chrome",
                                        "design": 2, "motion": "none", "tiles": "row", "tx": "x"})
        msgs = [x[2] for x in bot.calls if x[0] == "send_message"]
        assert any("하루 5개" in (m or "") for m in msgs), "안내를 버리지 말고 사용자에게 보내야 (옛 버그: 침묵)"
        assert seen.get("role") == int(W.Role.OWNER), "오너는 OWNER 역할로 실행해야 (하드코딩 MEMBER 면 한도에 걸림)"
        # 성공(quiet=True)이면 내부용 문자열은 안 보냄
        bot.calls.clear()

        async def fake_ok(ctx, a):
            ctx.quiet = True
            return "성공 내부메시지(AI 용이라 사용자에 안 보냄)"
        TE.t_make_emoji = fake_ok
        await W._build(svc, bot, ROOM, {"u": MEM.id, "type": "text", "material": "chrome",
                                        "design": 2, "motion": "none", "tiles": "row", "tx": "x"})
        msgs2 = [x[2] for x in bot.calls if x[0] == "send_message"]
        assert not any("내부메시지" in (m or "") for m in msgs2), "성공 시 내부 문자열은 안 보내야"
    finally:
        TE.t_make_emoji = orig


@test
async def confirm_then_only_requester_can_press():
    from sodam.menu import PanelCtx
    db, svc, bot = await _world()
    d = {"u": MEM.id, "type": "text", "material": "chrome", "design": 3, "motion": "flip", "tiles": "row"}
    txt, kb = await W._render(svc, ROOM, d)
    assert "이대로 만들까" in txt and any("만들기" in b.text for row in kb.inline_keyboard for b in row)
    # 다른 사람이 누르면 거절
    other = PanelCtx(svc, bot, 999, ROOM, [])
    scr = await W._wz(other, {**d, "go": 1})
    assert scr is W.menu.EXPIRED, "요청자만 눌러야"


if __name__ == "__main__":
    run_all()
