"""💱 실시간 시세 화면 (방 관리자 1:1). 동작은 sodam/rates.py.

m:rt:<방ID>   켜기/끄기 (방에서 숫자+단위 치면 자동 변환). 명령 .시세·AI 도구는 설정과 무관하게 항상 됨.
"""
from __future__ import annotations

from .. import menu, rates, tools
from ..menu import ADMIN, B, HubItem, PanelCtx, Screen
from ..permissions import Role
from ..subscription import chat_title
from ..util import esc

menu.register_toggle("rate_enabled", "rt")


async def s_rt(c: PanelCtx) -> Screen:
    s = await c.svc.db.get_settings(c.cid)
    on = bool(s.get("rate_enabled"))
    lines = [f"💱 <b>{esc(await chat_title(c.svc, c.cid))}</b> 실시간 시세",
             f"상태: {'✅ 켜짐' if on else '❌ 꺼짐'}",
             "",
             "켜면 방에서 <code>50테더</code>·<code>100만원</code>·<code>249 usdt</code> 처럼 치면 "
             "소담이 USDT↔원 시세를 바로 알려줘요.",
             "<code>.시세</code>(현재가) · <code>.시세 50테더</code>(변환) 명령과 "
             "“소담아 500테더 얼마야”는 <b>이 설정과 무관하게 항상</b> 돼요.",
             "",
             "빗썸·업비트·구글가(국제시장가)와 김프를 참고용으로 보여줘요."]
    rows = menu._toggle_rows(s, c.cid, ["rate_enabled"])
    rows.append(menu._back(c.cid))
    return Screen("\n".join(lines), menu._kb(rows))


menu.register_screen("rt", s_rt)
menu.register_hub(HubItem(61, "rt", lambda s: f"💱 시세 조회 {'✅' if s.get('rate_enabled') else '❌'}"))


# ── AI 도구 ───────────────────────────────────────────────
async def t_rate(ctx: tools.ToolCtx, a: dict) -> str:
    import re as _re
    raw = str(a.get("amount", "")).replace(",", "").strip()
    try:
        amount = float(raw)
    except ValueError:
        return "amount(숫자)가 필요함."
    unit = str(a.get("unit", "usdt")).lower()
    direction = "k2u" if unit in ("krw", "원", "won") else "u2k"
    coin = str(a.get("coin", "usdt")).lower()
    if coin == "trx":   # 트론 — USDT 와 같은 틀, 코인만 다름
        head = _re.sub(r"</?[^>]+>", "", await rates.coin_line("trx"))
        block = _re.sub(r"</?[^>]+>", "", await rates.coin_convert(amount, direction, "trx", note=False) or "")
        if not block:
            return rates.FAIL
        return (f"{head}\n{block}\n숫자는 반올림 없이 소수점 그대로. 빗썸가·구글가(국제) 두 기준. 실시간 변동.")
    rows = await rates.all_rates()
    if not any(v is not None for v in rows.values()):
        return rates.FAIL
    g = rows.get("코인게코")
    cur = []
    for name, label in (("빗썸", "빗썸"), ("업비트", "업비트"), ("코인게코", "구글(국제시장가)")):
        v = rows.get(name)
        if v is None:
            continue
        kimp = f" (김프 {(v - g) / g * 100:+.1f}%)" if (name != "코인게코" and g) else ""
        cur.append(f"{label} {rates._won(v)}원{kimp}")
    import re as _re
    block = _re.sub(r"</?[^>]+>", "", await rates.convert_block(amount, direction, note=False) or "")
    return (f"현재가(참고용): {' · '.join(cur)}\n{block}\n"
            "숫자는 반올림 없이 소수점 그대로임. 변환은 빗썸가·구글가(국제) 두 기준 다 보여줄 것. "
            "거래소·조회 시점에 따라 실시간 변동 (1초 단위로도 달라질 수 있음).")


tools.register_tool(
    tools.Tool("rate_convert",
               "USDT(테더)·TRX(트론) 실시간 시세·변환. 빗썸·업비트·구글(국제시장가) 현재가와 김프를 소수점 그대로(반올림 X) 주고, "
               "amount 를 변환해 줌. amount=금액, unit='usdt'(코인→원) 또는 'krw'(원→코인), coin='usdt'(기본) 또는 'trx'(트론). "
               "'500테더 얼마' '트론 100개 얼마' '트론 시세' 같은 질문에. 결과의 숫자를 그대로 전해 ('확인 불가'라 하지 말 것).",
               {"amount": {"type": "number", "description": "금액"},
                "unit": {"type": "string", "enum": ["usdt", "krw"], "description": "usdt=코인 기준, krw=원 기준"},
                "coin": {"type": "string", "enum": ["usdt", "trx"], "description": "usdt=테더(기본), trx=트론"}},
               ["amount"], t_rate, Role.MEMBER, where="any"),
    read_only=True)
