"""📘 소담 공식 안내서 + sodam_guide (실제 사례 2026-09-29 벳블리 '결제하면 얼마야?' → '가격 자료가 없어')."""
import re
from pathlib import Path
from types import SimpleNamespace

from fakes import FakeBot, fake_user, make_db, make_svc, runner

import sodam.panels  # noqa: F401
from sodam import prompt, tools
from sodam.panels import guidebook as G
from sodam.permissions import Role
from sodam.tools import ToolCtx

test, run_all = runner()
CHAT = -100555


def ctx(svc, bot, chat):
    return ToolCtx(svc, bot, chat, fake_user(5, "테드정"), Role.MEMBER, {})


CFG = SimpleNamespace(sub_price_usdt="30", sub_days=30, trial_days=3, free_ai_per_day=10, invoice_minutes=60)
PLACEHOLDERS = {"price", "days", "trial", "free_ai", "invoice_min", "voice_min", "call_min", "video_weekly", "video_sec", "maker"}


@test
async def guide_docs_follow_the_writing_rules():
    """조사 2026-09-29 (Diátaxis·llms.txt·토스/카카오): 한 질문 = 한 문서, 한 줄 답 맨 위, 버튼은 화면 글자 그대로, 숫자는 설정값."""
    docs = G.load()
    assert {"index", "pricing", "payment", "invite", "admin-menu", "features", "ai-chat", "modes", "memory", "voice",
            "lookup", "games", "schedule", "alerts", "security", "commands", "privacy", "faq", "news"} <= set(docs)
    src = "".join(p.read_text(encoding="utf-8") for p in Path(G.__file__).parents[1].rglob("*.py"))
    seen_tags = {}
    for k, d in docs.items():
        assert d["title"] and d["summary"] and d["tags"] and d["related"] and d["audience"], k
        assert all(r in docs for r in d["related"]), (k, d["related"])          # 그래프 끊긴 곳 없음
        body = G.render(G.for_ai(d["body"]), CFG)
        assert not re.search(r"\{\w+\}", body + G.render(d["summary"], CFG)), k
        assert set(re.findall(r"\{(\w+)\}", d["body"])) <= PLACEHOLDERS, k
        assert len(body) <= 1500, (k, len(body))
        assert k in ("index", "faq") or body.startswith("## 한 줄 답"), k
        assert "관련 문서" not in body and ".md)" not in body, k                # 사람용 링크는 AI 에 안 감
        raw = d["body"] + d["summary"]
        assert not re.search(r"\d+\s*USDT|\d+일 무료|하루 \d+번 무료", raw), f"{k}: 숫자는 {{price}} 같은 자리표시자로"
        assert not re.search(r"T[1-9A-HJ-NP-Za-km-z]{33}|https?://|t\.me/", raw), f"{k}: 주소·링크 금지"
        for label in re.findall(r"\[([^\]\n]+)\](?!\()", raw):            # 버튼 글자가 코드에 실제로 있어야
            for part in re.split(r"\{\w+\}", label):
                assert part.strip() in src, f"{k}: 코드에 없는 버튼 [{label}]"
        for t in d["tags"]:
            assert t not in seen_tags, f"태그 '{t}' 가 {seen_tags.get(t)}·{k} 둘에 (엉뚱한 문서가 뽑힘)"
            seen_tags[t] = k
    index = docs["index"]["body"]
    assert all(f"({k}.md)" in index for k in docs if k != "index"), "목차에서 모든 문서로 갈 수 있어야"
    body = G.render(docs["pricing"]["body"], CFG)
    assert "30일(1달) 30 USDT" in body and "구독하기" in body and "처음 넣은 방만 3일" in body


# 실제 질문 → 문서 평가표 (문서 고칠 때마다 이게 지켜져야 함)
EVAL = [("소담아 근데 너 결제하면 얼마야?", {"pricing", "payment"}), ("한달에 얼마임", {"pricing"}),
        ("구독 끝나면 어떻게 돼", {"pricing"}), ("무료체험 며칠이야", {"pricing"}), ("구독 어떻게 해", {"payment"}),
        ("입금했는데 확인이 안돼", {"payment"}), ("연장하려면", {"payment"}), ("우리방에도 데려가려면 어떻게 해", {"invite"}),
        ("다른방에 넣으려면", {"invite"}), ("권한 뭐 줘야돼", {"invite"}), ("설정 어디서 해", {"admin-menu"}),
        ("너 뭐할수있어", {"features"}), ("왜 답안해", {"ai-chat"}), ("어떻게 부르면 돼", {"ai-chat"}),
        ("욕 받아치기 모드 어떻게 켜", {"modes"}), ("여친 말투로 바꾸는법", {"modes"}), ("19금 드립 켜줘", {"modes"}),
        ("내 기억 지우는법", {"memory"}), ("학습자료 추가 어떻게", {"memory"}), ("음성방 들어올수있어?", {"voice"}),
        ("이 사람 예전이름 어떻게 봐", {"lookup"}), ("끝말잇기 어떻게 해", {"games"}), ("포인트 돈으로 바꿀수있어?", {"games"}),
        ("매일 9시에 공지 예약하는법", {"schedule"}), ("태그알림 끄는법", {"alerts"}), ("태그 알림 말로 끌 수 있어?", {"alerts"}), ("소담아 출석 말로 해도 돼?", {"games", "attendance"}), ("캡차 끄는법", {"security"}),
        ("뮤트 어떻게 해", {"security"}), ("명령어 목록", {"commands"}), ("잠수 멤버 정리 어떻게 해", {"commands"}), ("탈퇴계정 내보내고 싶어", {"commands"}), ("이 사람 프로필 소개글 보는 법", {"commands"}), ("대화 기록 며칠 저장해", {"privacy"}),
        ("소담아 오늘 EPL 경기 뭐 있어?", {"sports"}), ("스포츠 알림 어떻게 받아", {"sports"}), ("야구 순위 보는법", {"sports"}),
        ("너 사람이야?", {"faq"}), ("소담아 오늘 세계 뉴스 뭐 있어?", {"news"}),
        ("뉴스 알림 켜는법", {"news"}), ("속보 알림 끄고 싶어", {"news"}), ("코인 뉴스도 받을 수 있어?", {"news"}), ("누가 만들었어", {"faq"}), ("modes", {"modes"}), ("ai-chat", {"ai-chat"})]
# 관리자 말로 하는 관리 (tests/test_admin_nl.py, 2026-09-30)
EVAL += [("혜택 메뉴 어떻게 켜", {"brand-menu"}), ("1:1 메뉴판 버튼 색 바꾸는법", {"brand-menu"}),
         ("손으로 긁는 복권 미니앱 있어?", {"brand-menu", "attendance"}),
         ("채팅 순위 상품 넣고 꾸미는 법", {"chat-rank"}), ("자정 시상식 어떻게 켜", {"chat-rank"})]
EVAL += [("출석하면 복권 주는거 있어?", {"attendance"}), ("복권 당첨되면 경품 누가 줘", {"attendance"}), ("오늘 운세 봐주는거 있어?", {"attendance"}), ("오늘의 픽 어디서 봐", {"sports-picks"})]
EVAL += [("승부예측 랭킹 같은거 있어?", {"sports-picks"}), ("경기 분석 해주는 기능 있어", {"sports-picks"}),
         ("패드립하면 자동으로 채금돼?", {"security"}), ("성희롱 하면 추방되게 할수있어", {"security"}),
         ("밴해제 어떻게 해", {"security"}), ("경고 취소 어떻게 해", {"security"}), ("소담아 영희 밴 풀어줘", {"security"}),
         ("예약 끄는법", {"schedule"}), ("예약목록 보는법", {"schedule"})]
# 🎵 뮤직봇 (tests/test_music.py, 2026-10-08)
EVAL += [("소담아 노래 틀어줄 수 있어?", {"music"}), ("대기열 어떻게 봐", {"music"}), ("유튜브링크로도 돼?", {"music"}),
         ("다음곡 넘기는법", {"music"}), ("노래 자동재생 돼?", {"music"}), ("지금 노래 가사 볼 수 있어?", {"music"}),
         ("노래 인기곡 순위 보는 법", {"music"})]
# 🧹 그룹 메시지 청소 (tests/test_roomclean.py)
EVAL += [("매일 채팅방 비우는 기능 있어?", {"room-clean"}), ("방 메시지 자동삭제 어떻게 켜", {"room-clean"})]
# 🤖 로봇 인증 (tests/test_robotcheck.py, 2026-10-16 뉴월드 '입요 넣기 전에 로봇 인증')
EVAL += [("입요 넣기 전에 로봇이 아닙니다 인증 되나요", {"robot-check"}), ("가입 신청하면 숫자 인증하게 할수있어?", {"robot-check"})]
# 💬 자동 답글 (tests/test_autoreply.py, 2026-10-09 NASA 방)
EVAL += [(".reply 는 뭐로 하나요", {"autoreply"}), ("공지 치면 공지 나오게 할수있어?", {"autoreply"}),
         ("자동답글 지우는법", {"autoreply"})]
# AI 영상 만들기 (tests/test_videogen.py, 2026-09-30)
EVAL += [("소담아 영상 만들어줄 수 있어?", {"video"}), ("동영상 생성 한 주에 몇 개야", {"video"}), ("이 사진 움직이는 영상으로 돼?", {"video"}),
         ("영상 몇개까지 만들 수 있어", {"video"})]
# 스티커 (tests/test_stickerpack.py, 2026-10-07)
EVAL += [("스티커 팩에 어떻게 넣어", {"sticker"}), ("정지 스티커도 돼?", {"sticker"}), ("스티커에 말풍선 넣을 수 있어?", {"sticker"}),
         ("스티커 하루 몇개까지 만들어", {"sticker"})]


@test
async def questions_find_the_right_topic():
    wrong = [(q, G.find(q)) for q, want in EVAL if G.find(q) not in want]
    assert not wrong, wrong


@test
async def unknown_topic_lists_summaries_and_ties_show_the_other_topic():
    db = await make_db()
    svc = await make_svc(db, sub_price_usdt="30", sub_days=30, trial_days=3)
    bot = FakeBot()
    out = await G.t_sodam_guide(ctx(svc, bot, 5), {"topic": "ㅁㄴㅇㄹ"})
    assert "- pricing: 방 하나당 30일(1달) 30 USDT" in out and "- index" not in out, out
    assert (await G.t_sodam_guide(ctx(svc, bot, 5), {"topic": "index"})).startswith("공식 안내서 주제"), "목차 = 요약 목록"
    out = await G.t_sodam_guide(ctx(svc, bot, 5), {"topic": "결제하면 얼마야"})
    assert "비슷한 주제" in out and ("pricing:" in out or "payment:" in out), out
    out = await G.t_sodam_guide(ctx(svc, bot, 5), {"topic": "invite"})
    assert "(대상: 방 관리자)" in out and "pricing(요금·무료 체험)" in out and ".md" not in out, out
    assert G.for_ai("- [요금](pricing.md): 설명\n\n## 관련 문서\n- [x](faq.md)") == "- 요금(pricing): 설명"


@test
async def tool_answers_price_from_config_and_sends_buttons_once_in_room_only():
    db = await make_db()
    svc = await make_svc(db, sub_price_usdt="30", sub_days=30, trial_days=3)
    bot = FakeBot()
    G._card_sent.clear()
    out = await G.t_sodam_guide(ctx(svc, bot, CHAT), {"topic": "결제하면 얼마야"})
    assert "30 USDT" in out and "버튼 카드" in out, out
    [(_, cid, _text, kw)] = bot.named("send_message")
    urls = [b.url for row in kw["reply_markup"].inline_keyboard for b in row]
    assert cid == CHAT and any("startgroup" in u for u in urls) and any(f"start=sub_{CHAT}" in u for u in urls)
    await G.t_sodam_guide(ctx(svc, bot, CHAT), {"topic": "pricing"})
    assert len(bot.named("send_message")) == 1, "같은 방 10분 안엔 카드 1번"
    await G.t_sodam_guide(ctx(svc, bot, 5), {"topic": "pricing"})
    assert len(bot.named("send_message")) == 1, "1:1 엔 카드 안 보냄"
    assert "sodam_guide" in {t.name for t in tools.available(Role.MEMBER, {}, False)} and "sodam_guide" in tools.READ_ONLY
    assert "sodam_guide" in prompt.SYSTEM


@test
async def maker_line_is_per_bot_name_only_on_main():
    """🏷 '누가 만들었어?' = 본체만 .env BOT_MAKER_NAME 이름, 클론·기본은 '소담 운영자'(브랜드네임이 소담→클론명).
    자이 이름은 .env 에만 있어야(공개 저장소·공유 faq.md 엔 X) → 클론엔 안 샌다."""
    faq = G.load()["faq"]["body"]
    assert "{maker}" in faq and "자이" not in faq, "이름은 faq.md 에 박지 말고 {maker} 로 (공개·클론 안전)"

    # 본체: BOT_MAKER_NAME 있으면 그 이름 + 연락처
    main = SimpleNamespace(bot_maker="자이", support_contact="@ban_1599")
    out = G.render(faq, main)
    # 아이디를 이름에 붙여 한 덩어리 → '누가 만들었어'만 물어도 연락처가 안 떨어짐
    assert "자이(@ban_1599)가 만들고 운영해요" in out and "@ban_1599" in out and "소담 운영자가 만들" not in out

    # 클론·기본: 이름 없으면 '소담 운영자…' 그대로 (보낼 때 brandname 이 소담→클론명). 자이 이름 안 샘.
    clone = SimpleNamespace(bot_maker="", support_contact="@ban_1599")
    out2 = G.render(faq, clone)
    assert "소담 운영자가 만들고 운영해요" in out2 and "자이" not in out2
    assert not __import__("re").search(r"\{\w+\}", out2), "치환 안 된 자리표시자 남으면 안 됨"


if __name__ == "__main__":
    run_all()
