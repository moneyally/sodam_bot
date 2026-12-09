"""🎨 소담 이모지 v3 — CSS/Chromium 렌더 + 100×100 타일 썰기 (설계 docs/EMOJI_V3_DESIGN.md).

두 모드:
  ① 텍스트 배너: spec(JSON) → HTML/CSS → Chromium 스크린샷 → PNG  (render_spec)
  ② 이미지 조각: 큰 그림(캐릭터·사진·렌더결과) → 배경제거/글로우 → 격자 슬라이스  (slice_image)
공통: '전체를 한 번 그려 → 한 번만 맞춰 → 100×100 격자 crop' (이음새 0). 전광판 = 가로 N타일(폭을 100배수로 crop).

Chromium 렌더(render_spec)는 VPS 에 node+playwright+chromium 필요(update.sh chromium_setup). 없으면 None → 호출부가 stylefx 폴백.
썰기(slice_image/billboard_fit/grid_fit/to_webp)는 순수 PIL — Chromium 없이 되고 테스트도 그렇게 한다.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import shutil
import tempfile

from PIL import Image

log = logging.getLogger(__name__)

TILE = 100                      # 커스텀 이모지 한 타일 = 100×100
MAX_COLS = 10                   # 한 줄 최대 타일
MAX_ROWS = 4                    # 세로 최대 줄
_RENDER_TIMEOUT = 25            # 초 — Chromium 한 번 렌더 상한
_LOCK = asyncio.Lock()          # 렌더는 한 번에 하나 (메모리·CPU)

_HERE = os.path.dirname(__file__)
_NODE_SCRIPT = os.path.join(_HERE, "data_files", "cssfx", "render.js")
_FONTS_DIR = os.path.join(_HERE, "data_files", "fonts")


def have_cssfx() -> bool:
    """이 환경에서 Chromium 렌더가 가능한가 (node + 렌더 스크립트 존재). 실제 playwright/chromium 유무는 첫 렌더에서 드러난다."""
    return bool(shutil.which("node")) and os.path.exists(_NODE_SCRIPT)


def _autocrop(img: Image.Image, pad: int = 6) -> Image.Image:
    """투명 여백 제거 (렌더 PNG 의 빈 패딩을 잘라 글자가 타일에 꽉 차게). 알파가 없으면 그대로."""
    img = img.convert("RGBA")
    bbox = img.getchannel("A").getbbox()
    if not bbox:
        return img
    l, t, r, b = bbox
    l, t = max(0, l - pad), max(0, t - pad)
    r, b = min(img.width, r + pad), min(img.height, b + pad)
    return img.crop((l, t, r, b))


# ── 맞춤 크롭 (전광판 = 가로 N타일, 폭을 100배수로) ─────────────────────────
def billboard_fit(img: Image.Image, cols: int, rows: int = 1) -> Image.Image:
    """그림을 'rows×TILE' 높이에 맞춰 축소 → 폭이 'cols×TILE' 가 되도록 가운데에서 crop (일부 잘라 맞춤).
    폭이 모자라면 양옆에 투명 여백. 결과는 정확히 (cols×TILE, rows×TILE) RGBA."""
    cols = max(1, min(MAX_COLS, int(cols)))
    rows = max(1, min(MAX_ROWS, int(rows)))
    tw, th = cols * TILE, rows * TILE
    img = _autocrop(img)         # 빈 여백 제거 → 글자가 타일에 꽉 차게
    # 높이를 th 에 맞춰 축소(가로비 유지)
    scale = th / img.height
    rw = max(1, round(img.width * scale))
    img = img.resize((rw, th), Image.LANCZOS)
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    if rw >= tw:                         # 넓으면 가운데에서 폭만큼 crop
        left = (rw - tw) // 2
        out.paste(img.crop((left, 0, left + tw, th)), (0, 0))
    else:                                # 좁으면 가운데 정렬 + 양옆 투명
        out.paste(img, ((tw - rw) // 2, 0))
    return out


def grid_fit(img: Image.Image, cols: int, rows: int) -> Image.Image:
    """그림을 정확히 (cols×TILE, rows×TILE) 로 — 가로세로비를 맞춰 cover(채우고 넘치는 건 crop). 이미지 조각(캐릭터)용."""
    cols = max(1, min(MAX_COLS, int(cols)))
    rows = max(1, min(MAX_ROWS, int(rows)))
    tw, th = cols * TILE, rows * TILE
    img = img.convert("RGBA")
    scale = max(tw / img.width, th / img.height)       # cover
    rw, rh = max(1, round(img.width * scale)), max(1, round(img.height * scale))
    img = img.resize((rw, rh), Image.LANCZOS)
    left, top = (rw - tw) // 2, (rh - th) // 2
    return img.crop((left, top, left + tw, top + th))


def to_webp(tile: Image.Image) -> bytes:
    """한 타일 → 투명 WEBP bytes (커스텀 이모지용, 100×100)."""
    if tile.size != (TILE, TILE):
        tile = tile.resize((TILE, TILE), Image.LANCZOS)
    buf = io.BytesIO()
    tile.convert("RGBA").save(buf, "WEBP", quality=92, method=6)
    return buf.getvalue()


def slice_grid(img: Image.Image) -> list[Image.Image]:
    """이미 (cols×TILE, rows×TILE) 로 맞춰진 그림을 왼→오, 위→아래 순서로 100×100 타일 목록으로 (이음새 0 — 통째 썰기)."""
    w, h = img.size
    cols, rows = w // TILE, h // TILE
    tiles = []
    for r in range(rows):
        for c in range(cols):
            tiles.append(img.crop((c * TILE, r * TILE, (c + 1) * TILE, (r + 1) * TILE)))
    return tiles


def slice_image(img: Image.Image, cols: int, rows: int = 1, *, mode: str = "billboard") -> list[bytes]:
    """큰 그림 → 100×100 WEBP 타일 목록 (왼→오·위→아래, 이모지 칸에서 순서대로 치면 복원).
    mode='billboard' 가로배너(폭 맞춰 crop) · 'grid' 이미지조각(cover)."""
    fit = billboard_fit(img, cols, rows) if mode == "billboard" else grid_fit(img, cols, rows)
    return [to_webp(t) for t in slice_grid(fit)]


# ── Chromium 렌더 (텍스트 배너 — 없으면 None) ──────────────────────────────
async def render_spec(spec: dict) -> bytes | None:
    """spec(dict) → PNG bytes (투명). node+playwright+chromium 없거나 실패하면 None → 호출부가 폴백."""
    if not have_cssfx():
        return None
    async with _LOCK:
        tmp = tempfile.mkdtemp(prefix="cssfx_")
        try:
            spec_path = os.path.join(tmp, "spec.json")
            out_path = os.path.join(tmp, "out.png")
            with open(spec_path, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False)
            proc = await asyncio.create_subprocess_exec(
                "node", _NODE_SCRIPT, spec_path, _FONTS_DIR, out_path,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            try:
                _, err = await asyncio.wait_for(proc.communicate(), _RENDER_TIMEOUT)
            except asyncio.TimeoutError:
                proc.kill()
                log.warning("cssfx render timeout")
                return None
            if proc.returncode != 0 or not os.path.exists(out_path):
                log.warning("cssfx render failed: %s", (err or b"")[:200])
                return None
            with open(out_path, "rb") as f:
                return f.read()
        except Exception as e:                       # noqa: BLE001 — 렌더 실패는 폴백
            log.warning("cssfx render error: %r", e)
            return None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
