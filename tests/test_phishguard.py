"""🚨 피싱 인식 + 네이티브 표 추적카드: python tests/test_phishguard.py"""
from types import SimpleNamespace

from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner

from sodam import phishguard, util

test, run_all = runner()

# 글자 사이 투명문자(U+2068)로 "텔레그램 보안센터" 사칭 — 실제 2026-12-01 피싱 계정
SCAM_NAME = "⁨텔⁨레⁨그⁨래⁨프 보안 센터"
SCAM_TEXT = ("계정이 장기간 인증되지 않아 플랫폼 보안 시스템에서 귀하의 계정을 고위험 사용자로 분류했습니다. "
             "12시간 이내에 신원 인증을 완료하지 않으면 계정을 영구적으로 삭제합니다.")


def _url_markup():
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
    return M([[B("인증 센터", url="https://evil.example/verify")]])


@test
def scan_flags_telegram_impersonation():
    v = phishguard.scan(SCAM_NAME, SCAM_TEXT, username=None, has_button=True)
    assert v.is_phish, (v.score, v.reasons)
    assert any("투명문자" in r for r in v.reasons)


@test
def scan_ignores_normal_message():
    v = phishguard.scan("홍길동", "안녕하세요 반갑습니다", username="hong")
    assert not v.is_phish, (v.score, v.reasons)


@test
def scan_authority_name_alone_not_enough():
    # 이름만 '운영팀'(협박·투명문자·버튼 없음)으론 피싱 아님 — 오탐 방지
    v = phishguard.scan("운영팀 공지", "오늘 점검 있습니다", username="notice_bot")
    assert not v.is_phish, (v.score, v.reasons)


@test
def scan_invisible_pushes_over_threshold():
    # 투명문자(40) + 공식사칭(25) = 65 ≥ 50. 투명문자 가중치가 0이면 25 < 50 → 안 걸림 (뮤테이션이 잡게)
    v = phishguard.scan("⁨보⁨안⁨센⁨터", "안녕하세요")
    assert v.is_phish, (v.score, v.reasons)


@test
def clean_strips_invisible():
    assert phishguard.clean(SCAM_NAME) == "텔레그래프 보안 센터"


@test
def table_blocks_builds_native_table():
    b = util.table_blocks([["항목", "내용"], ["ID", "123"]])
    t = b["blocks"][0]
    assert t["type"] == "table"
    assert t["cells"][0][0]["is_header"] is True
    assert t["cells"][1][0]["text"] == "ID" and "is_header" not in t["cells"][1][0]


@test
def table_blocks_url_cell():
    b = util.table_blocks([["열기"], [("url", "바로가기", "https://t.me/x")]])
    cell = b["blocks"][0]["cells"][1][0]["text"]
    assert cell == {"type": "url", "text": "바로가기", "url": "https://t.me/x"}


async def _setup():
    db = await make_db()
    svc = await make_svc(db)
    return db, svc, FakeBot()


def _fwd(chat, text, *, uid=6348870003, name=SCAM_NAME, username=None, is_bot=False, markup=None, hidden=False):
    m = FakeMsg(chat, fake_user(1, "오너"), text)
    if hidden:
        m.forward_origin = SimpleNamespace(sender_user=None, sender_user_name=name)
    else:
        su = SimpleNamespace(id=uid, first_name=name, last_name=None, username=username, is_bot=is_bot)
        m.forward_origin = SimpleNamespace(sender_user=su, sender_user_name=None)
    m.reply_markup = markup
    return m


@test
async def maybe_warn_sends_native_table_card_for_phishing():
    db, svc, bot = await _setup()
    bot.profile_photos = {6348870003: 1}
    m = _fwd(8839180977, SCAM_TEXT, markup=_url_markup())
    assert await phishguard.maybe_warn(svc, bot, m, fake_user(1, "오너")) is True
    rich = bot.named("sendRichMessage")
    assert rich, "네이티브 표가 안 나감"
    cells = rich[0][1]["rich_message"]["blocks"][0]["cells"]
    flat = str(cells)
    assert "6348870003" in flat and "피싱" in flat and "텔레그래프 보안 센터" in flat
    assert phishguard.WARN_TEXT in m.replies


@test
async def maybe_warn_ignores_non_phishing_forward():
    db, svc, bot = await _setup()
    m = _fwd(8839180977, "ㅋㅋ 이거 봐봐", name="친구", username="chingu")
    assert await phishguard.maybe_warn(svc, bot, m, fake_user(1, "오너")) is False
    assert not bot.named("sendRichMessage")
    assert phishguard.WARN_TEXT not in m.replies


@test
async def maybe_warn_skips_bot_sender():
    db, svc, bot = await _setup()
    m = _fwd(8839180977, SCAM_TEXT, is_bot=True, markup=_url_markup())
    assert await phishguard.maybe_warn(svc, bot, m, fake_user(1, "오너")) is False


@test
async def maybe_warn_falls_back_to_text_when_rich_rejected():
    db, svc, bot = await _setup()
    bot.post_fail = ("sendRichMessage",)
    m = _fwd(8839180977, SCAM_TEXT, markup=_url_markup())
    assert await phishguard.maybe_warn(svc, bot, m, fake_user(1, "오너")) is True
    assert any("계정 추적" in r for r in m.replies)        # 글자 카드 폴백
    assert phishguard.WARN_TEXT in m.replies


@test
async def maybe_warn_handles_hidden_sender():
    db, svc, bot = await _setup()
    m = _fwd(8839180977, SCAM_TEXT, hidden=True, markup=_url_markup())
    assert await phishguard.maybe_warn(svc, bot, m, fake_user(1, "오너")) is True


if __name__ == "__main__":
    run_all()
