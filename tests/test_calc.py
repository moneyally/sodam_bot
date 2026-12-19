"""🧮 .계산 (sodam/calc.py) — AI 없이 사칙연산·방정식·미분·적분: python tests/run_all.py calc

2026-12-19 오너 '.계산 같은 명령어로 사칙연산과 어려운 수학 — AI 비용 최소화하면서 빠르게'.
"""
from fakes import FakeBot, FakeMsg, fake_user, make_db, make_svc, runner

from sodam import calc, commands
from sodam.commands import CmdCtx
from sodam.permissions import Role

test, run_all = runner()


def ok(text: str) -> str:
    return calc.solve_text(text)


def err(text: str) -> str:
    try:
        calc.solve_text(text)
    except calc.CalcError as e:
        return str(e)
    raise AssertionError(f"오류여야 함: {text}")


@test
def handlers_registers_the_command():
    from sodam import handlers  # noqa: F401  (import 때 .계산 등록)
    assert commands._INDEX.get("계산") and commands._INDEX["계산"].fn is calc.c_calc


@test
def arithmetic_and_korean_units():
    assert ok("12000*1.15+3500") == "17,300"
    assert ok("1억 * 12%") == "12,000,000"
    assert ok("1억 2천만 3500 + 1") == "120,003,501"
    assert ok("2천만/4") == "5,000,000"
    assert ok("3 x 4") == "12" and ok("10 ÷ 4") == "2.5"
    assert ok("1,000,000*2") == "2,000,000"
    assert ok("2^10") == "1,024"


@test
def algebra_and_calculus():
    assert ok("x^2-5x+6=0") == "x = 2\nx = 3"
    assert ok("x+y=10; x-y=2") == "x = 6, y = 4"
    assert ok("미분 x^3+2x") == "d/dx = 3*x^2 + 2"
    assert ok("적분 x^2 0 3") == "∫ = 9"
    assert "cos" in ok("적분 sin(x)")
    assert ok("인수분해 x^2-1") == "(x - 1)*(x + 1)"
    assert ok("극한 sin(x)/x 0") == "lim = 1"
    assert ok("sin(pi/6)").startswith("1/2")


@test
def unsafe_or_huge_inputs_are_refused():
    assert "못 쓰는 글자" in err("__import__('os')")
    assert "못 쓰는 글자" in err("x.__class__")
    assert "모르는 이름" in err("eval(1)")
    assert "너무 커요" in err("2^99999999")
    assert "너무 커요" in err("2^(9999*9999)"), "사칙연산 쪽 거듭제곱 상한 (계산 전에 막아야 서버가 안 멈춤)"
    assert "1000!" in err("100000!")
    assert "0으로" in err("1/0")
    assert "너무 길어요" in err("1+" * 200)
    assert "식을 같이" in err("")


@test
async def command_replies_without_ai():
    db = await make_db()
    svc = await make_svc(db)
    calc.register_commands()
    bot = FakeBot()
    user = fake_user(5, "멤버")
    cmd, args, argstr = commands.parse(".계산 1억 * 12%", "sodambot")
    msg = FakeMsg(-100, user, ".계산 1억 * 12%")
    await commands.dispatch(CmdCtx(svc, bot, msg, -100, user, Role.MEMBER, args, argstr), cmd)
    assert msg.replies and "12,000,000" in msg.replies[0], msg.replies
    msg2 = FakeMsg(-100, user, ".계산 __import__")
    cmd, args, argstr = commands.parse(".계산 __import__", "sodambot")
    await commands.dispatch(CmdCtx(svc, bot, msg2, -100, user, Role.MEMBER, args, argstr), cmd)
    assert msg2.replies and "🧮" in msg2.replies[0]


@test
def fast_expr_only_takes_real_math():
    f = calc.fast_expr
    assert f("123*456") == "123*456" and f("1억*12% 얼마야") == "1억*12%" and f("1+1은?") == "1+1"
    assert f("10/3 계산해줘") == "10/3" and f("계산 x^2-5x+6=0") == "x^2-5x+6=0"
    for t in ("오늘 뭐먹지", "3명 왔어?", "2-3시에 보자", "2026-12-19", "010-1234-5678", "100만원", "ㅋㅋ"):
        assert f(t) is None, t


@test
async def calling_with_a_bare_expression_answers_without_ai():
    from fake_llm import Room
    r = await Room().open()
    m = await r.say(fake_user(5, "멤버"), "소담아 1억*12% 얼마야")
    assert not r.llm.calls, "AI 를 안 불러야 함"
    assert m.replies and "12,000,000" in m.replies[0], m.replies


@test
async def ai_tool_posts_result_and_ends_the_run():
    from sodam import agent, tools
    assert "calculate" in tools.CORE_TOOLS and "calculate" in tools.READ_ONLY and "calculate" in agent.TERMINAL
    db = await make_db()
    svc = await make_svc(db)
    bot = FakeBot()
    req = FakeMsg(-100, fake_user(5, "멤버"), "소담아 1억 빌려서 연 5%면 1년 이자 얼마야")
    ctx = tools.ToolCtx(svc, bot, -100, fake_user(5, "멤버"), Role.MEMBER, {})
    ctx.request_msg = req
    out = await calc.t_calculate(ctx, {"expr": "1억*5%", "label": "1년 이자"})
    assert ctx.quiet and "5,000,000" in out and req.replies and "5,000,000" in req.replies[0], (out, req.replies)
    ctx2 = tools.ToolCtx(svc, bot, -100, fake_user(5, "멤버"), Role.MEMBER, {})
    assert "계산 못 함" in await calc.t_calculate(ctx2, {"expr": "__import__"}) and not ctx2.quiet


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_all())
