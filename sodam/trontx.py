"""🔎 트론(TRC20) 거래 추적 — 트젝 해시 → 일시(초까지)·사기테더 여부·전체 정보 (표느낌 리치 HTML).

- 명령 `.트젝 <해시>`(별칭 추적·트젝추적·트랜잭션·tx) / 해시 메시지에 답장 / AI 도구 `track_tx`
  ("소담아 이거 트젝추적해줘", "이거 정보추적해줘").
- 소스: 트론스캔 API(디코딩된 전송정보) → 실패 시 트론그리드(raw 디코딩, base58 자체 변환, TRONGRID_API_KEY 있으면 헤더).
- 사기 판정: USDT 인데 공식 컨트랙트(TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t) 아니면 🚨 가짜, 실패/미확정 거래도 🚨.
- read_only·누구나·방/1:1. 지어내지 않음(못 찾으면 '못 찾음' + 트론스캔 링크).
"""
from __future__ import annotations

import hashlib
import logging
import re
import time

import httpx

from .permissions import Role
from .util import esc

log = logging.getLogger(__name__)

USDT_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"   # 공식 테더(USDT-TRC20)
TRONSCAN = "https://apilist.tronscanapi.com/api/transaction-info?hash={}"
GRID_TX = "https://api.trongrid.io/wallet/gettransactionbyid"
GRID_INFO = "https://api.trongrid.io/wallet/gettransactioninfobyid"
KST = 9 * 3600
TIMEOUT = 12.0
_TXID = re.compile(r"[0-9a-fA-F]{64}")
USER_GAP = 3.0
_last: dict[tuple, float] = {}
_client: httpx.AsyncClient | None = None


async def _c() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": "Mozilla/5.0"})
    return _client


# ── base58 (트론 주소: hex 41… → T…) ─────────────────────────
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58(raw: bytes) -> str:
    chk = hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    data = raw + chk
    n = int.from_bytes(data, "big")
    out = ""
    while n > 0:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    pad = len(data) - len(data.lstrip(b"\x00"))
    return "1" * pad + out


def hex_to_addr(h: str) -> str:
    """41…(21바이트) / 20바이트 / 32바이트 패딩(TRC20 data) hex → T 주소. 실패하면 ''."""
    h = (h or "").lower().replace("0x", "")
    if len(h) == 64:          # 32바이트 워드 (뒤 20바이트가 주소)
        h = "41" + h[24:]
    elif len(h) == 40:        # 20바이트만
        h = "41" + h
    if len(h) != 42 or not h.startswith("41"):
        return ""
    try:
        return _b58(bytes.fromhex(h))
    except ValueError:
        return ""


def _num(v) -> str:
    try:
        return f"{float(v):,.6f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(v)


# ── 조회 ─────────────────────────────────────────────────────
async def _tronscan(txid: str) -> dict | None:
    r = await (await _c()).get(TRONSCAN.format(txid))
    r.raise_for_status()
    d = r.json()
    if not d or not (d.get("hash") or d.get("contractRet") or d.get("tokenTransferInfo")):
        return None
    cost = d.get("cost") or {}
    info = {
        "txid": txid,
        "ret": d.get("contractRet") or ("SUCCESS" if d.get("confirmed") else ""),
        "ok": d.get("contractRet") == "SUCCESS" or (d.get("contractRet") is None and bool(d.get("confirmed"))),
        "confirmed": bool(d.get("confirmed")),
        "ts": d.get("timestamp"),
        "block": d.get("block"),
        "confirmations": d.get("confirmations"),
        "fee_trx": (int(cost.get("net_fee") or 0) + int(cost.get("energy_fee") or 0)) / 1e6,
    }
    tt = d.get("tokenTransferInfo") or {}
    if tt:
        dec = int(tt.get("decimals") or 6)
        info.update(kind="trc20", symbol=tt.get("symbol") or "", name=tt.get("name") or "",
                    contract=tt.get("contract_address") or "",
                    amount=int(tt.get("amount_str") or 0) / (10 ** dec),
                    frm=tt.get("from_address") or "", to=tt.get("to_address") or "")
    else:
        cd = d.get("contractData") or {}
        amt = cd.get("amount")
        info.update(kind="trx", symbol="TRX", name="", contract="",
                    amount=(amt / 1e6 if isinstance(amt, (int, float)) else None),
                    frm=cd.get("owner_address") or d.get("ownerAddress") or "",
                    to=cd.get("to_address") or d.get("toAddress") or "")
    return info


async def _trongrid(txid: str, cfg) -> dict | None:
    h = {"Content-Type": "application/json"}
    key = getattr(cfg, "trongrid_api_key", "") if cfg else ""
    if key:
        h["TRON-PRO-API-KEY"] = key
    c = await _c()
    tx = (await c.post(GRID_TX, json={"value": txid}, headers=h)).json()
    if not tx or not tx.get("raw_data"):
        return None
    inf = (await c.post(GRID_INFO, json={"value": txid}, headers=h)).json() or {}
    con = tx["raw_data"]["contract"][0]
    val = con["parameter"]["value"]
    ret = (tx.get("ret") or [{}])[0].get("contractRet", "")
    out = {"txid": txid, "ret": ret, "ok": ret == "SUCCESS", "confirmed": bool(inf.get("blockNumber")),
           "ts": inf.get("blockTimeStamp"), "block": inf.get("blockNumber"), "confirmations": None,
           "fee_trx": int(inf.get("fee") or 0) / 1e6, "frm": hex_to_addr(val.get("owner_address", "")),
           "to": "", "symbol": "TRX", "name": "", "kind": "trx", "contract": "", "amount": None}
    if con["type"] == "TriggerSmartContract":
        data = val.get("data", "") or ""
        out["contract"] = hex_to_addr(val.get("contract_address", ""))
        if data[:8].lower() == "a9059cbb" and len(data) >= 136:   # transfer(address,uint256)
            out["kind"] = "trc20"
            out["to"] = hex_to_addr(data[8:72])
            out["amount"] = int(data[72:136], 16) / 1e6
            out["symbol"] = "USDT" if out["contract"] == USDT_CONTRACT else "?"
    elif con["type"] == "TransferContract":
        out["to"] = hex_to_addr(val.get("to_address", ""))
        out["amount"] = (val.get("amount") or 0) / 1e6
    return out


async def track(txid: str, cfg=None) -> dict | None:
    try:
        info = await _tronscan(txid)
        if info:
            return info
    except Exception as e:   # noqa: BLE001
        log.warning("트론스캔 조회 실패 %s: %s", txid[:12], e)
    try:
        return await _trongrid(txid, cfg)
    except Exception as e:   # noqa: BLE001
        log.warning("트론그리드 조회 실패 %s: %s", txid[:12], e)
    return None


# ── 판정·표 ──────────────────────────────────────────────────
def verdict(info: dict) -> tuple[str, str]:
    if not info.get("ok"):
        return "🚨", f"<b>실패/미확정 거래</b> (결과 {esc(info.get('ret') or '미확정')}) — '보냈다'며 속이는 수법 주의"
    if info.get("kind") == "trc20":
        if info.get("contract") == USDT_CONTRACT:
            return "✅", "<b>진짜 테더(USDT)</b> · 정상 전송"
        sym, name = (info.get("symbol") or "").upper(), (info.get("name") or "").lower()
        if "USDT" in sym or "tether" in name or "usdt" in name:
            return "🚨", "<b>가짜 USDT (공식 컨트랙트 아님 — 사기 주의!)</b>"
        return "⚠️", f"USDT 아님: {esc(info.get('symbol') or '토큰')} (컨트랙트 꼭 확인)"
    return "✅", "TRX 전송 · 정상"


def card(info: dict) -> str:
    icon, verd = verdict(info)
    L = ["🔎 <b>트론 거래 추적</b>", "━━━━━━━━━━━━━━",
         f"🛡 <b>판정</b> : {icon} {verd}",
         f"🟢 <b>상태</b> : {'성공 ✅' if info.get('ok') else '실패/미확정 ⚠️'}"
         + (" · 확정" if info.get("confirmed") else " · 미확정")]
    if info.get("amount") is not None:
        L.append(f"💰 <b>금액</b> : <b>{_num(info['amount'])} {esc(info.get('symbol') or '')}</b>")
    if info.get("kind") == "trc20" and info.get("contract"):
        L.append(f"🪙 <b>토큰</b> : {esc(info.get('symbol') or '')} (TRC20)")
        L.append(f"📜 <b>컨트랙트</b> : <code>{esc(info['contract'])}</code>")
    if info.get("frm"):
        L.append(f"📤 <b>보낸 주소</b> : <code>{esc(info['frm'])}</code>")
    if info.get("to"):
        L.append(f"📥 <b>받는 주소</b> : <code>{esc(info['to'])}</code>")
    if info.get("fee_trx"):
        L.append(f"⛽ <b>수수료</b> : {_num(info['fee_trx'])} TRX")
    if info.get("block"):
        conf = f" (확인 {info['confirmations']:,}개)" if info.get("confirmations") else ""
        L.append(f"🧱 <b>블록</b> : {int(info['block']):,}{conf}")
    if info.get("ts"):
        t = time.gmtime(int(info["ts"]) / 1000 + KST)
        L.append(f"🕐 <b>일시</b> : {time.strftime('%Y-%m-%d %H:%M:%S', t)} (한국시간)")
    L.append(f"🔗 <b>TXID</b> : <code>{esc(info['txid'])}</code>")
    L.append("━━━━━━━━━━━━━━")
    L.append(f'<a href="https://tronscan.org/#/transaction/{esc(info["txid"])}">트론스캔에서 보기</a>')
    return "\n".join(L)


async def lookup(cfg, text: str) -> str:
    m = _TXID.search(text or "")
    if not m:
        return ("트젝 해시(64자리)를 같이 줘. 예: <code>.트젝 6dfc7cd8…</code> 또는 해시가 적힌 메시지에 답장해서 <code>.트젝</code>.")
    txid = m.group(0).lower()
    info = await track(txid, cfg)
    if info is None:
        return ("그 트젝을 못 찾았어 (아직 전파 전이거나 잘못된 해시). "
                f'<a href="https://tronscan.org/#/transaction/{txid}">트론스캔에서 확인</a>')
    return card(info)


# ── AI 도구 ──────────────────────────────────────────────────
async def t_track(ctx, a: dict) -> str:
    txid = str(a.get("txid") or "").strip()
    text = txid
    if not _TXID.search(text):
        rm = ctx.request_msg
        reply = getattr(rm, "reply_to_message", None)
        text = " ".join(filter(None, [
            txid,
            getattr(rm, "text", "") or "", getattr(rm, "caption", "") or "",
            getattr(reply, "text", "") or "", getattr(reply, "caption", "") or ""]))
    return await lookup(getattr(ctx.svc, "cfg", None), text)


def _register_tool() -> None:
    from . import tools
    tools.register_tool(
        tools.Tool("track_tx",
                   "트론(TRC20) 거래 추적. 트젝 해시(64자리)를 넣으면 일시(초까지)·사기테더 여부·금액·보낸/받는 주소·"
                   "컨트랙트·블록·수수료를 표로 돌려줌. '이거 트젝추적해줘' '정보추적해줘' '이 해시 사기야?' 에. "
                   "해시는 요청·답장 메시지에서 자동으로 찾음. 결과를 그대로 전할 것(지어내지 말 것).",
                   {"txid": {"type": "string", "description": "트론 거래 해시(64자리 16진수). 없으면 요청/답장에서 찾음"}},
                   [], t_track, Role.MEMBER, where="any"),
        read_only=True)


_register_tool()


# ── 명령 ─────────────────────────────────────────────────────
async def c_track(ctx) -> None:
    text = ctx.argstr or ""
    r = getattr(ctx.msg, "reply_to_message", None)
    if r:
        text = f"{text} {getattr(r, 'text', '') or ''} {getattr(r, 'caption', '') or ''}"
    now = time.time()
    key = (ctx.chat_id, ctx.user.id)
    if now - _last.get(key, 0.0) < USER_GAP:
        return
    _last[key] = now
    await ctx.reply(await lookup(ctx.svc.cfg, text), disable_web_page_preview=True)


def register_commands() -> None:
    """handlers 가 import 뒤 부름 (commands→menu 순환 피함)."""
    from . import commands
    if any(c.fn is c_track for c in commands.COMMANDS):
        return
    cmd = commands.Cmd(("트젝", "추적", "트젝추적", "트랜잭션", "tx"), c_track, Role.MEMBER,
                       usage="<트론 거래해시> (또는 해시 메시지에 답장)",
                       help="트론 USDT 거래 추적 (일시·사기여부·전체정보)", group="일반", dm_ok=True)
    commands.COMMANDS.append(cmd)
    for name in cmd.names:
        commands._INDEX.setdefault(name.lower(), cmd)
