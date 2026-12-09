"""🎨 이모지 v3 주문서 파서·템플릿: python tests/run_all.py emojiv3

사람이 쉽게 쓴 주문서(칸 채우기)를 관대하게 파싱하는지 — 순서 무관·일부만·빈줄/'-' 건너뜀·*강조*·16자·번호.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import runner  # noqa: E402

from sodam import emojiv3 as E  # noqa: E402

test, run_all = runner()


@test
async def full_order_parses_all_fields():
    o = E.parse_order(
        "3\n상호: 벳블리\n한줄: 당일 칼정산\n내용1: 가입 *즉시* 지급\n내용2: 페이백 *20%*\n"
        "내용3: -\n내용4: 사은품 증정\n문의: @bet_help\n코드: 5555")
    assert o["template"] == 3, o
    assert o["title"] == "벳블리"
    assert o["sub"] == "당일 칼정산"
    assert o["lines"] == ["가입 *즉시* 지급", "페이백 *20%*", "사은품 증정"], o["lines"]  # '내용3: -' 건너뜀
    assert o["contact"] == "@bet_help" and o["code"] == "5555"


@test
async def number_plus_text_quick_form():
    # 간단: 맨 앞 번호 + 제목만
    o = E.parse_order("2 벳블리")
    # '2 벳블리' 는 한 줄 — 번호만 줄이 아니라 제목으로 들어감? 번호+글자 한 줄 처리
    assert o["title"] in ("벳블리", "2 벳블리"), o
    o2 = E.parse_order("2\n벳블리")
    assert o2["template"] == 2 and o2["title"] == "벳블리", o2


@test
async def order_is_forgiving_partial_and_unordered():
    o = E.parse_order("문의: @a\n상호: 가게")   # 순서 바뀌고 일부만
    assert o["title"] == "가게" and o["contact"] == "@a"
    assert o["sub"] == "" and o["lines"] == []
    # 콜론 없는 첫 줄 = 제목
    o2 = E.parse_order("우리가게\n한줄: 소개글")
    assert o2["title"] == "우리가게" and o2["sub"] == "소개글"


@test
async def sixteen_char_limit_and_marks():
    o = E.parse_order("상호: 12345678901234567890")   # 20자
    assert len(o["title"]) == 16, o["title"]
    assert E.strip_marks("가입 *즉시* 지급") == "가입 즉시 지급"
    sp = E.spans("가입 *즉시* 지급")
    assert ("즉시", True) in sp and ("가입 ", False) in sp, sp


@test
async def template_lookup_safe():
    assert E.template(2)["name"] == "👑 로열 골드"
    assert E.template(999) is E.TEMPLATES[E.DEFAULT_TEMPLATE]   # 없는 번호 → 기본
    assert E.template("abc")["name"]                             # 숫자 아니어도 안전


@test
async def title_spec_uses_template_values():
    o = E.parse_order("3\n상호: 벳블리")
    spec = E.title_spec(o)
    assert spec and spec["text"] == "벳블리"
    assert spec["grad"] == E.TEMPLATES[3]["grad"], "블루 크롬 값이 들어가야"
    assert spec["effect"] == E.TEMPLATES[3]["effect"]
    # 제목 없으면 None
    assert E.title_spec(E.parse_order("문의: @a")) is None


@test
async def catalog_lists_all_templates():
    txt = E.catalog_text()
    for n, t in E.TEMPLATES.items():
        assert t["name"] in txt, t["name"]
    assert "주문서" in E.HOWTO and "16자" in E.HOWTO


@test
async def cinematic_themes_are_safe_presets():
    """🅱️ 시네마틱 테마: 10개, AI 배경 프롬프트는 글자 없음('no text') — 글자는 소담이 얹으니까. 안전 조회."""
    assert len(E.CINEMATIC) == 10
    for n, c in E.CINEMATIC.items():
        assert c["name"] and c["motion"]
        if c["prompt"]:                                  # 커스텀(빈 prompt) 빼고
            assert "no text" in c["prompt"], (n, c["prompt"])   # AI 배경에 글자 넣지 말 것
    assert E.cinematic(2)["name"] == E.CINEMATIC[2]["name"]
    assert E.cinematic("없는번호")["name"] == E.CINEMATIC[E.DEFAULT_CINEMATIC]["name"]   # 안전 폴백


@test
async def design_catalog_shows_both_tracks_and_flip():
    """선택형 카탈로그는 두 트랙(글자 타일 A·시네마틱 조각 B) + 움직임에 '순차 뒤집기' + 말 예시가 있어야."""
    txt = E.design_catalog_text()
    assert "글자 타일" in txt and "시네마틱 조각" in txt
    for n in E.TEMPLATES:
        assert f"A{n}." in txt
    for n in E.CINEMATIC:
        assert f"B{n}." in txt
    assert "순차 뒤집기" in txt                           # 오너 최애 효과가 안내에 떠야 함
    assert "이렇게 말하면" in txt and "<code>" in txt     # 선택 예시


if __name__ == "__main__":
    run_all()
