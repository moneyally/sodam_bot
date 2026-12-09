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
_ANIM_SCRIPT = os.path.join(_HERE, "data_files", "cssfx", "anim.js")
_FONTS_DIR = os.path.join(_HERE, "data_files", "fonts")
_PW_BROWSERS = os.path.join(os.path.dirname(_HERE), ".pw-browsers")   # update.sh chromium_setup 가 여기 설치
_ANIM_FPS = 16


def _node_env() -> dict:
    """node 서브프로세스 환경 — 공유 chromium 경로를 지정 (VPS: /opt/sodam/.pw-browsers). 이미 설정돼 있으면 그대로."""
    env = os.environ.copy()
    if "PLAYWRIGHT_BROWSERS_PATH" not in env and os.path.isdir(_PW_BROWSERS):
        env["PLAYWRIGHT_BROWSERS_PATH"] = _PW_BROWSERS
    return env


def have_cssfx() -> bool:
    """이 환경에서 Chromium 렌더가 가능한가 (node + 렌더 스크립트 존재). 실제 playwright/chromium 유무는 첫 렌더에서 드러난다."""
    return bool(shutil.which("node")) and os.path.exists(_NODE_SCRIPT)


def content_box(img: Image.Image, pad: int = 6) -> tuple[int, int, int, int]:
    """내용(불투명) 바운딩 박스 + 여백. 알파 없으면 전체. (애니 프레임은 이 박스를 공유해 흔들림 방지)"""
    img = img.convert("RGBA")
    bbox = img.getchannel("A").getbbox()
    if not bbox:
        return (0, 0, img.width, img.height)
    l, t, r, b = bbox
    return (max(0, l - pad), max(0, t - pad), min(img.width, r + pad), min(img.height, b + pad))


def _autocrop(img: Image.Image, box=None) -> Image.Image:
    """투명 여백 제거 (box 주면 그걸로 — 프레임끼리 공유). 글자가 타일에 꽉 차게."""
    return img.convert("RGBA").crop(box or content_box(img))


# ── 맞춤 크롭 (전광판 = 가로 N타일, 폭을 100배수로) ─────────────────────────
def billboard_fit(img: Image.Image, cols: int, rows: int = 1, box=None) -> Image.Image:
    """그림을 'rows×TILE' 높이에 맞춰 축소 → 폭이 'cols×TILE' 가 되도록 가운데에서 crop (일부 잘라 맞춤).
    폭이 모자라면 양옆에 투명 여백. 결과는 정확히 (cols×TILE, rows×TILE) RGBA. box=공통크롭(애니)."""
    cols = max(1, min(MAX_COLS, int(cols)))
    rows = max(1, min(MAX_ROWS, int(rows)))
    tw, th = cols * TILE, rows * TILE
    img = _autocrop(img, box)    # 빈 여백 제거 → 글자가 타일에 꽉 차게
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


def grid_fit(img: Image.Image, cols: int, rows: int, box=None) -> Image.Image:
    """그림을 정확히 (cols×TILE, rows×TILE) 로 — 가로세로비를 맞춰 cover(채우고 넘치는 건 crop). 이미지 조각(캐릭터)용."""
    cols = max(1, min(MAX_COLS, int(cols)))
    rows = max(1, min(MAX_ROWS, int(rows)))
    tw, th = cols * TILE, rows * TILE
    img = img.convert("RGBA").crop(box) if box else img.convert("RGBA")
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
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, env=_node_env())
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


# ── 효과 애니메이션 (프레임 렌더 → 타일별 WebM) ───────────────────────────────
async def render_anim(spec: dict) -> list[Image.Image] | None:
    """spec(effect·frames) → 배너 애니 프레임 목록(PIL). node+chromium 없거나 실패면 None."""
    if not have_cssfx() or not os.path.exists(_ANIM_SCRIPT):
        return None
    async with _LOCK:
        tmp = tempfile.mkdtemp(prefix="cssfx_anim_")
        try:
            spec_path = os.path.join(tmp, "spec.json")
            with open(spec_path, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False)
            proc = await asyncio.create_subprocess_exec(
                "node", _ANIM_SCRIPT, spec_path, _FONTS_DIR, tmp,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, env=_node_env())
            try:
                _, err = await asyncio.wait_for(proc.communicate(), _RENDER_TIMEOUT * 2)
            except asyncio.TimeoutError:
                proc.kill()
                return None
            if proc.returncode != 0:
                log.warning("cssfx anim failed: %s", (err or b"")[:200])
                return None
            paths = sorted(p for p in os.listdir(tmp) if p.startswith("a_") and p.endswith(".png"))
            frames = [Image.open(os.path.join(tmp, p)).convert("RGBA").copy() for p in paths]
            return frames or None
        except Exception as e:                       # noqa: BLE001
            log.warning("cssfx anim error: %r", e)
            return None
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _frames_to_webm(tiles: list[Image.Image], fps: int = _ANIM_FPS) -> bytes | None:
    """한 타일의 프레임 목록(100×100) → 투명 VP9 WebM bytes (커스텀 이모지용, ≤64KB·≤3s)."""
    if not shutil.which("ffmpeg"):
        return None
    tmp = tempfile.mkdtemp(prefix="webm_")
    try:
        for i, t in enumerate(tiles):
            (t if t.size == (TILE, TILE) else t.resize((TILE, TILE), Image.LANCZOS)) \
                .convert("RGBA").save(os.path.join(tmp, f"f_{i:03d}.png"))
        out = os.path.join(tmp, "o.webm")
        import subprocess
        r = subprocess.run(["ffmpeg", "-y", "-framerate", str(fps), "-i", os.path.join(tmp, "f_%03d.png"),
                            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "34",
                            "-an", "-t", "3", out], capture_output=True, timeout=60)
        if r.returncode != 0 or not os.path.exists(out):
            return None
        with open(out, "rb") as f:
            data = f.read()
        return data if len(data) <= 64 * 1024 else None
    except Exception as e:                           # noqa: BLE001
        log.warning("webm encode error: %r", e)
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ── 애니 소스(GIF·영상) 프레임 뽑기 — 움직이는 걸 주면 움직이는 이모지로 ──────────
def frames_from_bytes(data: bytes, max_frames: int = 16) -> list[Image.Image] | None:
    """움직이는 소스면 프레임 목록(PIL), 정지 이미지면 None. GIF·APNG·애니WebP=PIL · mp4·webm 영상=ffmpeg."""
    try:
        im = Image.open(io.BytesIO(data))
        n = int(getattr(im, "n_frames", 1) or 1)
    except Exception:
        return _ffmpeg_frames(data, max_frames)      # PIL 이 못 여는 영상(mp4 등)
    if n <= 1:
        return None                                  # 정지 이미지
    take = min(max_frames, n)
    idx = [round(i * (n - 1) / max(1, take - 1)) for i in range(take)]
    out: list[Image.Image] = []
    for i in idx:
        try:
            im.seek(i)
            out.append(im.convert("RGBA").copy())
        except Exception:                            # noqa: BLE001
            break
    return out or None


def _ffmpeg_frames(data: bytes, n: int = 16) -> list[Image.Image] | None:
    """영상 bytes → 고르게 뽑은 프레임(PIL). ffmpeg 없거나 1프레임 이하면 None(정지 취급)."""
    try:
        from .avatar import ffmpeg_path
        ff = ffmpeg_path()
    except Exception:                                # noqa: BLE001
        ff = shutil.which("ffmpeg")
    if not ff:
        return None
    tmp = tempfile.mkdtemp(prefix="srcfr_")
    try:
        inp = os.path.join(tmp, "in")
        with open(inp, "wb") as f:
            f.write(data)
        import subprocess
        subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-i", inp,
                        "-vf", "fps=12,scale=400:-1:flags=lanczos", "-frames:v", str(n),
                        os.path.join(tmp, "f_%03d.png")], capture_output=True, timeout=30)
        paths = sorted(p for p in os.listdir(tmp) if p.startswith("f_") and p.endswith(".png"))
        frames = [Image.open(os.path.join(tmp, p)).convert("RGBA").copy() for p in paths]
        return frames if len(frames) > 1 else None   # 1프레임 = 정지
    except Exception as e:                            # noqa: BLE001
        log.warning("ffmpeg frames error: %r", e)
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def tiles_from_frames(frames: list[Image.Image], cols: int, rows: int = 1, *, mode: str = "billboard") -> list[bytes] | None:
    """프레임 목록(애니 렌더결과 또는 GIF/영상 프레임) → 타일별 WebM 목록. 모든 프레임을 같은 틀로 맞춰 썰어 타일마다 영상."""
    if not frames:
        return None
    box = content_box(frames[0]) if mode == "billboard" else None
    fit = (lambda f: billboard_fit(f, cols, rows, box=box)) if mode == "billboard" else (lambda f: grid_fit(f, cols, rows))
    fitted = [fit(f) for f in frames]
    n = (fitted[0].width // TILE) * (fitted[0].height // TILE)
    out: list[bytes] = []
    for i in range(n):
        webm = _frames_to_webm([slice_grid(f)[i] for f in fitted])
        if webm is None:
            return None
        out.append(webm)
    return out


async def make_anim_tiles(spec: dict, cols: int, rows: int = 1, *, mode: str = "billboard") -> list[bytes] | None:
    """효과 배너 → 타일별 애니 WebM 목록 (이모지 칸에서 이어 치면 움직이는 전광판). 실패면 None.
    배너 전체를 효과(shine·flow·pulse…)로 애니 렌더 → 썰기 → 효과가 타일에 걸쳐 '순차로' 지나감."""
    frames = await render_anim(spec)
    return tiles_from_frames(frames, cols, rows, mode=mode) if frames else None


# ── 순차 뒤집기 (타일마다 가로 flip, 열마다 타이밍 밀어서 왼→오 순차) ──────────────
def _flip_frames(tile: Image.Image, col: int, *, n: int = 18, flip_len: int = 7, col_step: int = 2) -> list[Image.Image]:
    """한 타일의 뒤집기 프레임 (가로 1→0→1 squeeze). 열(col)마다 시작을 밀어 전체가 순차로 뒤집히게."""
    import math
    start = (col * col_step) % n
    frames: list[Image.Image] = []
    for f in range(n):
        d = (f - start) % n
        if d < flip_len:
            s = abs(math.cos((d / flip_len) * math.pi))     # 1→0→1
            w = max(1, int(TILE * s))
            cell = Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0))
            cell.alpha_composite(tile.resize((w, TILE), Image.LANCZOS), ((TILE - w) // 2, 0))
            frames.append(cell)
        else:
            frames.append(tile)
    return frames


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 2


# 타일 단위 순차 등장 모션 (타일마다 타이밍을 밀어 왼→오 순서대로). 전부 PIL — Chromium 정지 렌더 1번뿐.
SEQ_MOTIONS = ("flip", "drop", "stream", "rise", "wave")


def _seq_frames(tile: Image.Image, idx: int, motion: str, *, n: int, col_step: int, dur: int) -> list[Image.Image]:
    """한 타일의 순차 모션 프레임. idx(순서)만큼 시작을 밀어 배너 전체가 순서대로 움직이게. 루프."""
    import math
    start = idx * col_step
    frames: list[Image.Image] = []
    for f in range(n):
        cell = Image.new("RGBA", (TILE, TILE), (0, 0, 0, 0))
        if motion == "wave":                         # 연속 출렁 (위아래), 타일마다 위상차
            y = int(math.sin(2 * math.pi * f / n + idx * 0.6) * 8)
            cell.alpha_composite(tile, (0, y))
        elif motion == "flip":                       # 가로 뒤집기 (루프마다 한 번)
            d = (f - start) % n
            if d < dur:
                s = abs(math.cos((d / dur) * math.pi))
                w = max(1, int(TILE * s))
                cell.alpha_composite(tile.resize((w, TILE), Image.LANCZOS), ((TILE - w) // 2, 0))
            else:
                cell = tile
        else:                                        # drop·rise·stream = 순서대로 '등장' (한 번 모이고 루프에서 다시)
            d = f - start
            if d < 0:
                pass                                 # 아직 안 나옴 (빈 칸)
            elif d < dur:
                p = _ease_out(d / dur)
                if motion == "drop":
                    cell.alpha_composite(tile, (0, int(-TILE * (1 - p))))
                elif motion == "rise":
                    cell.alpha_composite(tile, (0, int(TILE * (1 - p))))
                else:                                # stream: 작게→크게 + 서서히 진하게 (타자기식 등장)
                    sc = 0.4 + 0.6 * p
                    w = h = max(1, int(TILE * sc))
                    t2 = tile.resize((w, h), Image.LANCZOS)
                    t2.putalpha(t2.getchannel("A").point(lambda x: int(x * p)))
                    cell.alpha_composite(t2, ((TILE - w) // 2, (TILE - h) // 2))
            else:
                cell = tile                          # 다 나온 뒤 유지
        frames.append(cell)
    return frames


async def make_motion_tiles(spec: dict, cols: int, rows: int = 1, *, mode: str = "billboard",
                            motion: str = "flip", col_step: int = 2, dur: int = 7) -> list[bytes] | None:
    """정적 배너 렌더 → 썰기 → 타일마다 순차 모션 WebM (뒤집기·떨어지기·스트리밍·물결). Chromium 정지 렌더 1번뿐이라 가볍다."""
    png = await render_spec({**spec, "effect": "none"})
    if not png:
        return None
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    fit = billboard_fit(img, cols, rows) if mode == "billboard" else grid_fit(img, cols, rows)
    cols_n = fit.width // TILE
    tiles = slice_grid(fit)
    # '등장' 모션은 다 나올 때까지 길이 필요 (마지막 타일 시작 + dur + 잠깐 유지). 뒤집기·물결은 고정 길이.
    seq = motion in ("drop", "rise", "stream")
    n = min(48, (len(tiles) - 1) * col_step + dur + 6) if seq else 18
    out: list[bytes] = []
    for i, t in enumerate(tiles):
        idx = i if seq else (i % cols_n)
        webm = _frames_to_webm(_seq_frames(t, idx, motion, n=n, col_step=col_step, dur=dur))
        if webm is None:
            return None
        out.append(webm)
    return out


async def make_flip_tiles(spec: dict, cols: int, rows: int = 1, *, mode: str = "billboard") -> list[bytes] | None:
    """뒤집기 (make_motion_tiles 호환 래퍼)."""
    return await make_motion_tiles(spec, cols, rows, mode=mode, motion="flip")
