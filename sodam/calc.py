"""🧮 .계산 — AI 없이 서버에서 바로 푸는 계산기 (2026-12-19 오너 'AI 비용 최소화하면서 빠르게').

- 사칙연산·거듭제곱·괄호·%·한국식 단위(천·만·억·조)·쉼표 숫자 → 파이썬 ast 로 안전하게 (eval 안 씀)
- 방정식(=)·연립(; 또는 , 로 여러 식)·미분·적분(정적분 범위)·인수분해·전개·극한 → SymPy (무료, 로컬)
- 입력은 글자 화이트리스트 + 함수 이름 화이트리스트를 통과해야만 SymPy 에 들어감 (parse_expr 는 속에서 eval 을 써서
  아무 글이나 넣으면 위험 — 밑줄·따옴표·점 이름(.__class__)·대괄호를 아예 못 들어오게).
- 거듭제곱 지수·팩토리얼 크기 제한 + 2초 제한 → 큰 계산으로 서버가 멈추지 않게.
"""
from __future__ import annotations

import ast
import asyncio
import math
import operator
import re
from decimal import Decimal

import logging

from .permissions import Role
from .util import esc

TIMEOUT = 2.0          # 초 — 넘으면 '너무 복잡해요'
MAX_LEN = 200          # 식 길이
MAX_POW = 10_000       # 지수 상한 (2^100000 같은 건 숫자만 수십만 자리)
MAX_FACT = 1_000       # 팩토리얼 상한
MAX_DIGITS = 400       # 결과 글자 수 상한 (넘으면 과학 표기)

log = logging.getLogger(__name__)
UNITS = {"천": 10**3, "만": 10**4, "억": 10**8, "조": 10**12}
FUNCS = {"sin", "cos", "tan", "asin", "acos", "atan", "log", "ln", "sqrt", "exp", "abs", "pi", "e", "oo"}
_OK_CHARS = re.compile(r"^[0-9a-zA-Z+\-*/^().,=;!%<>\s]*$")
_WORD = re.compile(r"[a-zA-Z]+")

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}


class CalcError(Exception):
    """사용자에게 그대로 보일 이유."""


# ── 입력 정리 ───────────────────────────────────────────
def normalize(text: str) -> str:
    """사람 표기 → 계산 표기. '1억 2천만' → '120000000' · '×÷' → '*/' · '12%' → '(12/100)' · 쉼표 숫자 '1,000' → '1000'."""
    t = (text or "").strip()
    t = t.replace("×", "*").replace("÷", "/").replace("−", "-").replace("–", "-").replace("**", "^")
    t = t.replace("（", "(").replace("）", ")").replace("＝", "=")
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)            # 1,000,000 → 1000000 (연립 구분 쉼표는 뒤에 3자리가 아님)
    t = _korean_numbers(t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", t)   # 12% → (12/100)
    t = re.sub(r"(?<=[0-9)])\s*[xX]\s*(?=[0-9(])", "*", t)   # '3 x 4' 곱하기 (변수 x 와 구분: 양쪽이 숫자·괄호일 때만)
    return re.sub(r"\s+", " ", t).strip()


_KO_CHUNK = re.compile(r"\d+(?:\.\d+)?\s*(?:조|억|만|천)(?:\s*(?:\d+(?:\.\d+)?)?\s*(?:조|억|만|천))*(?:\s*\d+(?:\.\d+)?)?")
_KO_TOK = re.compile(r"(\d+(?:\.\d+)?)?\s*(조|억|만|천)|(\d+(?:\.\d+)?)")


def ko_number(chunk: str) -> Decimal:
    """'1억 2천만 3500' → 120003500 · '2천만' → 20000000 · '1.5억' → 150000000."""
    total, cur = Decimal(0), Decimal(0)
    for num, unit, plain in _KO_TOK.findall(chunk):
        if plain:
            cur += Decimal(plain)
        elif unit == "천":
            cur += Decimal(num or 1) * 1000
        else:
            if num:
                cur += Decimal(num)
            total += (cur or 1) * UNITS[unit]
            cur = Decimal(0)
    return total + cur


def _korean_numbers(t: str) -> str:
    """이어 쓴 한국식 숫자 덩어리를 숫자 하나로."""
    return _KO_CHUNK.sub(lambda m: format(ko_number(m.group(0)).normalize(), "f"), t)


# ── 사칙연산 (ast) ──────────────────────────────────────
def _arith(node):
    if isinstance(node, ast.Expression):
        return _arith(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _arith(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp):
        a, b = _arith(node.left), _arith(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(b) > MAX_POW or (abs(a) > 1 and abs(b) * math.log10(abs(a) + 1) > 5000):
                raise CalcError("숫자가 너무 커요 (거듭제곱이 너무 큼).")
            return a ** b
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
            raise CalcError("0으로 나눌 수 없어요.")
        op = OPS.get(type(node.op))
        if op:
            return op(a, b)
    raise ValueError("not arithmetic")


def arith(expr: str):
    """숫자·+-*/^()% 만 있는 식 → 값. 아니면 ValueError (SymPy 로 넘김)."""
    e = expr.replace("^", "**")
    if not re.fullmatch(r"[0-9+\-*/().\s]+", e):
        raise ValueError("not arithmetic")
    tree = ast.parse(e, mode="eval")
    v = _arith(tree)
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        v = int(v)
    return v


def fmt_num(v) -> str:
    if isinstance(v, int):
        s = f"{v:,}"
        return s if len(s) <= MAX_DIGITS else f"{v:.6e}"
    if isinstance(v, float):
        if math.isinf(v) or math.isnan(v):
            raise CalcError("결과가 너무 커서 못 셈.")
        s = f"{v:,.10f}".rstrip("0").rstrip(".")
        return s
    return str(v)


# ── SymPy (방정식·미분·적분 …) ───────────────────────────
_CMD = re.compile(r"^(미분|적분|인수분해|전개|극한|풀어|방정식|solve|diff|int|factor|expand|limit)\s*", re.I)


def _check_symbols(t: str) -> None:
    if not _OK_CHARS.match(t):
        raise CalcError("계산식에 못 쓰는 글자가 있어요. 숫자·+-*/^()·x y z·sin cos log sqrt 정도만 돼요.")
    for w in _WORD.findall(t):
        if len(w) == 1 and w.lower() in "abcxyzmnt":
            continue
        if w.lower() not in FUNCS:
            raise CalcError(f"'{esc(w)}' 는 모르는 이름이에요. 변수는 x·y·z 같은 한 글자, 함수는 sin·cos·log·sqrt 등.")
    if re.search(r"(\d{5,})\s*!", t) or any(int(n) > MAX_FACT for n in re.findall(r"(\d+)\s*!", t)):
        raise CalcError(f"팩토리얼은 {MAX_FACT}! 까지만.")
    for n in re.findall(r"\^\s*\(?\s*(\d+)", t):
        if int(n) > MAX_POW:
            raise CalcError("숫자가 너무 커요 (거듭제곱이 너무 큼).")


def _sympy(cmd: str, body: str) -> str:
    import sympy as sp
    from sympy.parsing.sympy_parser import (convert_xor, factorial_notation, implicit_multiplication_application,
                                            parse_expr, standard_transformations)
    tr = standard_transformations + (implicit_multiplication_application, convert_xor, factorial_notation)
    syms = {s: sp.Symbol(s) for s in "abcxyzmnt"}
    names = {"sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "asin": sp.asin, "acos": sp.acos, "atan": sp.atan,
             "log": sp.log, "ln": sp.log, "sqrt": sp.sqrt, "exp": sp.exp, "abs": sp.Abs, "pi": sp.pi, "e": sp.E, "oo": sp.oo}
    gd = {"__builtins__": {}, **{k: getattr(sp, k) for k in ("Integer", "Float", "Rational", "Symbol", "Function",
                                                              "factorial", "Mul", "Add", "Pow")}}

    def P(s: str):
        s = s.strip()
        if not s:
            raise CalcError("식이 비었어요.")
        return parse_expr(s, local_dict={**syms, **names}, global_dict=gd, transformations=tr, evaluate=True)

    def show(v) -> str:
        v = sp.nsimplify(v) if isinstance(v, sp.Float) and v == int(v) else v
        out = sp.sstr(v)
        out = out.replace("**", "^").replace("sqrt", "√").replace("pi", "π")
        try:   # 소수 근삿값 (정확한 값이 분수·무리수면 같이)
            if v.is_number and not v.is_Integer:
                approx = sp.N(v, 12)
                if approx.is_real:
                    out += f"  (≈ {float(approx):,.10g})"
        except (TypeError, ValueError, AttributeError):
            pass
        return out

    c = (cmd or "").lower()
    if c in ("미분", "diff"):
        expr = P(body)
        x = next(iter(sorted(expr.free_symbols, key=str)), syms["x"])
        return f"d/d{x} = {show(sp.simplify(sp.diff(expr, x)))}"
    if c in ("적분", "int"):
        parts = body.split()
        bounds = None
        if len(parts) >= 3:     # '적분 x^2 0 3' → 정적분
            try:
                bounds = (P(parts[-2]), P(parts[-1]))
                body = " ".join(parts[:-2])
            except Exception:
                bounds = None
        expr = P(body)
        x = next(iter(sorted(expr.free_symbols, key=str)), syms["x"])
        if bounds:
            return f"∫ = {show(sp.simplify(sp.integrate(expr, (x, *bounds))))}"
        return f"∫ d{x} = {show(sp.simplify(sp.integrate(expr, x)))} + C"
    if c in ("인수분해", "factor"):
        return show(sp.factor(P(body)))
    if c in ("전개", "expand"):
        return show(sp.expand(P(body)))
    if c in ("극한", "limit"):     # '극한 sin(x)/x 0'
        parts = body.rsplit(maxsplit=1)
        if len(parts) != 2:
            raise CalcError("극한은 '극한 식 값' 처럼 (예: 극한 sin(x)/x 0).")
        expr = P(parts[0])
        x = next(iter(sorted(expr.free_symbols, key=str)), syms["x"])
        return f"lim = {show(sp.limit(expr, x, P(parts[1])))}"
    # 방정식 (= 가 있거나 ; 로 여러 식)
    eqs_txt = [s for s in re.split(r"[;\n]", body) if s.strip()]
    if len(eqs_txt) == 1 and "=" not in body and "," in body and body.count("=") == 0:
        eqs_txt = [body]
    if any("=" in s for s in eqs_txt) or c in ("풀어", "방정식", "solve"):
        eqs = []
        for s in eqs_txt:
            if "=" in s:
                lhs, rhs = s.split("=", 1)
                eqs.append(sp.Eq(P(lhs), P(rhs)))
            else:
                eqs.append(sp.Eq(P(s), 0))
        free = sorted(set().union(*(e.free_symbols for e in eqs)), key=str)
        if not free:
            return "참" if all(bool(e) for e in eqs) else "거짓"
        sol = sp.solve(eqs, free, dict=True)
        if not sol:
            return "해가 없어요 (실수·복소수 범위에서 못 찾음)."
        lines = []
        for s in sol[:6]:
            lines.append(", ".join(f"{k} = {show(v)}" for k, v in s.items()))
        return "\n".join(lines)
    # 그 밖 = 그냥 식 계산 (분수·루트·삼각함수 등 정확한 값)
    v = sp.simplify(P(body))
    return show(v)


def solve_text(text: str) -> str:
    """'.계산' 뒤 글 → 결과 글 (HTML 아님, 나중에 esc). 못 풀면 CalcError."""
    raw = (text or "").strip()
    if not raw:
        raise CalcError("계산할 식을 같이 써 주세요. 예: <code>.계산 12000*1.15</code>")
    if len(raw) > MAX_LEN:
        raise CalcError(f"식이 너무 길어요 ({MAX_LEN}자까지).")
    m = _CMD.match(raw)
    cmd, body = (m.group(1), raw[m.end():]) if m else ("", raw)
    body = normalize(body)
    if not cmd:
        try:
            return fmt_num(arith(body))
        except (ValueError, SyntaxError):
            pass
        except (OverflowError, ZeroDivisionError):
            raise CalcError("숫자가 너무 크거나 0으로 나눴어요.")
    _check_symbols(body)
    try:
        out = _sympy(cmd, body)
    except CalcError:
        raise
    except Exception:
        raise CalcError("식을 이해 못 했어요. 예: <code>.계산 x^2-5x+6=0</code> · <code>.계산 미분 x^3</code>")
    if len(out) > 1500:
        out = out[:1500] + " …"
    return out


async def solve(text: str) -> str:
    """시간 제한 걸고 (SymPy 는 스레드에서). 넘으면 CalcError."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(solve_text, text), TIMEOUT)
    except asyncio.TimeoutError:
        raise CalcError(f"계산이 너무 복잡해요 ({TIMEOUT:g}초 넘음).")


# ── '소담아 123*456' 바로 답 (AI 안 거침) ──────────────────
_ASK_TAIL = re.compile(r"\s*(?:은|는|이|가)?\s*(?:얼마(?:야|에요|예요|임|냐|지)?|몇이야|뭐야|계산(?:해줘|해|좀)?|해줘|=)?\s*[?？!.~ㅋㅎ]*\s*$")
_NOT_MATH = re.compile(r"^\d+(?:-\d+){2,}$")   # 날짜·전화번호 (2026-12-19 · 010-1234-5678) 는 뺄셈 아님
_ASK_HEAD = re.compile(r"^\s*(?:계산(?:해줘|해|좀)?|calc)\s*[:：]?\s*")


def fast_expr(request: str) -> str | None:
    """'123*456' · '1억*12% 얼마야' · '계산 x^2-5x+6=0' → 계산할 식, 아니면 None.
    맨 식은 사칙연산이 될 때만(엉뚱한 말이 걸리지 않게), '계산'으로 시작하면 방정식·미분도."""
    t = (request or "").strip()
    if not t or len(t) > MAX_LEN:
        return None
    head = _ASK_HEAD.match(t)
    body = _ASK_TAIL.sub("", t[head.end():] if head else t).strip()
    if not body or not re.search(r"\d", body):
        return None
    if head:
        return body
    if not re.search(r"[+\-*/^×÷%]", body) or _NOT_MATH.match(body.replace(" ", "")):
        return None
    try:
        arith(normalize(body))
    except (ValueError, SyntaxError, CalcError, OverflowError, ZeroDivisionError):
        return None
    return body


async def fast_request(svc, bot, msg, request: str) -> bool:
    """그룹·1:1 에서 소담을 부르며 식만 던지면 코드가 바로 답. True 면 AI 안 부름."""
    expr = fast_expr(request)
    if expr is None:
        return False
    try:
        out = await solve(expr)
        text = f"🧮 <code>{esc(expr[:120])}</code>\n= <b>{esc(out)}</b>"
    except CalcError as e:
        text = f"🧮 {e}"
    try:
        await msg.reply_text(text, parse_mode="HTML")
    except Exception as e:   # noqa: BLE001
        log.warning("계산 즉답 못 보냄 %s: %s", msg.chat_id, e)
    return True


# ── AI 도구: 말로 한 계산 ('1억 빌려서 연 5%면 1년 이자 얼마야') ──────────
async def t_calculate(ctx, a: dict) -> str:
    """AI 가 식으로 바꿔 부름 → 결과를 방에 바로 올리고 끝 (agent.TERMINAL — 다시 AI 를 안 부름 = 비용 최소)."""
    expr = str(a.get("expr") or "").strip()
    try:
        out = await solve(expr)
    except CalcError as e:
        return f"계산 못 함: {re.sub(r'<[^>]+>', '', str(e))} — 식을 고쳐 다시 부르거나 그대로 안내."
    label = str(a.get("label") or "").strip()[:80]
    text = (f"🧮 {esc(label)}\n" if label else "") + f"<code>{esc(expr[:120])}</code> = <b>{esc(out)}</b>"
    msg = getattr(ctx, "request_msg", None)
    try:
        if msg is not None:
            await msg.reply_text(text, parse_mode="HTML")
        else:
            await ctx.bot.send_message(ctx.chat_id, text, parse_mode="HTML")
        ctx.quiet = True
    except Exception:   # noqa: BLE001 — 못 올렸으면 AI 가 결과로 답하게
        pass
    return f"{expr} = {out}" + (" (방에 올렸음 — 따로 답하지 않음)" if ctx.quiet else "")


def _register_tool() -> None:
    from . import tools
    if "calculate" in tools._BY_NAME:
        return
    tools.register_tool(tools.Tool(
        "calculate",
        "정확한 계산 (AI 머리로 계산하지 말고 이것). 말로 한 계산을 식으로 바꿔 expr 에: 사칙연산·%·거듭제곱·천/만/억/조 "
        "('1억*12%', '(300000-12000)*1.1'), 방정식 'x^2-5x+6=0'·연립 'x+y=10; x-y=2', '미분 x^3', '적분 x^2 0 3', "
        "'인수분해 x^2-1', '극한 sin(x)/x 0'. 변수는 x y z 한 글자. 결과는 방에 바로 올라가니 다시 답하지 않음. "
        "label = 무엇의 계산인지 짧게 ('1년 이자').",
        {"expr": {"type": "string", "description": "계산식 (위 형식)"},
         "label": {"type": "string", "description": "무슨 계산인지 짧게 (선택)"}},
        ["expr"], t_calculate), read_only=True)


_register_tool()


# ── 명령 ───────────────────────────────────────────────
async def c_calc(ctx) -> None:
    try:
        out = await solve(ctx.argstr)
    except CalcError as e:
        await ctx.reply(f"🧮 {e}")
        return
    await ctx.reply(f"🧮 <code>{esc(ctx.argstr.strip()[:120])}</code>\n= <b>{esc(out)}</b>")


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu→panels 순환 피함)."""
    from . import commands
    if any(c.fn is c_calc for c in commands.COMMANDS):
        return
    import threading   # SymPy 첫 import 가 1~2초 → 첫 .계산 이 시간 제한에 걸리지 않게 미리 (뒤에서)
    threading.Thread(target=lambda: __import__("sympy.parsing.sympy_parser"), daemon=True).start()
    cmd = commands.Cmd(("계산", "calc", "계산기", "수학"), c_calc, Role.MEMBER,
                       usage="12000*1.15 | x^2-5x+6=0 | 미분 x^3 | 적분 x^2 0 3",
                       help="계산기 (사칙연산·방정식·미분·적분, AI 안 씀)", group="일반", dm_ok=True)
    commands.COMMANDS.append(cmd)
    for name in cmd.names:
        commands._INDEX.setdefault(name.lower(), cmd)
