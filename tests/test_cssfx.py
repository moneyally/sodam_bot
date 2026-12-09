"""🎨 이모지 v3 썰기 엔진: python tests/run_all.py cssfx

Chromium 없이 되는 슬라이싱(billboard_fit·grid_fit·slice_grid·slice_image)만 테스트.
핵심: 타일을 다시 붙이면 원본과 같아야(이음새 0) · 전광판은 폭을 100배수로 맞춤 · 각 타일 정확히 100×100.
뮤테이션:
 1) billboard_fit 가 th 아닌 다른 높이로 축소 → reassembled_billboard_matches FAIL
 2) slice_grid 가 왼→오·위→아래 순서 아님 → tiles_reassemble_seamless FAIL
 3) to_webp 가 100×100 로 안 맞춤 → tile_is_exactly_100 FAIL
"""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import runner  # noqa: E402
from PIL import Image  # noqa: E402

from sodam import cssfx  # noqa: E402

test, run_all = runner()


def _grad_img(w, h):
    """가로 그라데이션 이미지 (타일 재조립 검증용 — 각 x 가 고유색)."""
    im = Image.new("RGBA", (w, h))
    px = im.load()
    for x in range(w):
        for y in range(h):
            px[x, y] = (x % 256, (x // 256) % 256, y % 256, 255)
    return im


@test
async def tile_is_exactly_100():
    im = Image.new("RGBA", (37, 211), (10, 20, 30, 255))
    b = cssfx.to_webp(im)
    out = Image.open(io.BytesIO(b))
    assert out.size == (100, 100), out.size
    assert out.format == "WEBP"


@test
async def billboard_fit_makes_exact_grid():
    # 넓은 배너(가로 긺) → 가로 5타일 1줄
    im = Image.new("RGBA", (1800, 300), (200, 30, 30, 255))
    fit = cssfx.billboard_fit(im, cols=5, rows=1)
    assert fit.size == (500, 100), fit.size
    # 두 줄도
    fit2 = cssfx.billboard_fit(im, cols=6, rows=2)
    assert fit2.size == (600, 200), fit2.size


@test
async def narrow_banner_gets_transparent_sides():
    # 좁은 그림 → 폭 모자라면 양옆 투명
    im = Image.new("RGBA", (120, 300), (0, 100, 200, 255))
    fit = cssfx.billboard_fit(im, cols=6, rows=1)      # 목표 600폭, 그림은 ~40폭
    assert fit.size == (600, 100)
    assert fit.getpixel((2, 50))[3] == 0, "왼쪽 끝은 투명 여백이어야"
    assert fit.getpixel((300, 50))[3] == 255, "가운데는 그림"


@test
async def tiles_reassemble_seamless():
    # 통째로 맞춘 그림을 썰었다 다시 붙이면 원본과 완전히 같아야 (이음새 0)
    fit = cssfx.grid_fit(_grad_img(640, 220), cols=3, rows=2)   # 300×200
    assert fit.size == (300, 200)
    tiles = cssfx.slice_grid(fit)
    assert len(tiles) == 6, len(tiles)
    assert all(t.size == (100, 100) for t in tiles)
    canvas = Image.new("RGBA", (300, 200))
    for i, t in enumerate(tiles):
        r, c = divmod(i, 3)
        canvas.paste(t, (c * 100, r * 100))
    assert list(canvas.getdata()) == list(fit.getdata()), "재조립 = 원본 (이음새 0)"


@test
async def slice_image_counts_and_sizes():
    tiles = cssfx.slice_image(_grad_img(2000, 250), cols=8, rows=1, mode="billboard")
    assert len(tiles) == 8
    for b in tiles:
        im = Image.open(io.BytesIO(b))
        assert im.size == (100, 100) and im.format == "WEBP"
    # grid 모드 (이미지 조각 — cover)
    g = cssfx.slice_image(_grad_img(500, 900), cols=3, rows=4, mode="grid")
    assert len(g) == 12


@test
async def cols_rows_clamped():
    fit = cssfx.billboard_fit(Image.new("RGBA", (999, 999)), cols=99, rows=99)
    assert fit.size == (cssfx.MAX_COLS * 100, cssfx.MAX_ROWS * 100), fit.size


@test
async def have_cssfx_is_bool():
    assert isinstance(cssfx.have_cssfx(), bool)


@test
async def webm_encode_produces_valid_tile():
    """타일 프레임 → VP9 WebM (≤64KB). ffmpeg 없으면 skip (환경에 따라)."""
    import shutil
    if not shutil.which("ffmpeg"):
        return
    frames = [Image.new("RGBA", (100, 100), ((i * 28) % 255, 20, 40, 255)) for i in range(8)]
    data = cssfx._frames_to_webm(frames, fps=8)
    assert data is not None and len(data) <= 64 * 1024, len(data or b"")
    assert data[:4] == b"\x1aE\xdf\xa3", "WebM(Matroska) 헤더"


def _gif_bytes(n=6):
    frames = [Image.new("RGBA", (200, 200), ((i * 40) % 255, 30, 60, 255)) for i in range(n)]
    b = io.BytesIO(); frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    return b.getvalue()


@test
async def animated_source_extracts_frames_static_does_not():
    """움직이는 GIF → 프레임 목록, 정지 PNG → None (움직이는 걸 줘야 움직이는 이모지). 크로미움 없이."""
    fr = cssfx.frames_from_bytes(_gif_bytes(6))
    assert fr is not None and len(fr) >= 2, "GIF 는 프레임 여러 개"
    b = io.BytesIO(); Image.new("RGBA", (100, 100), (0, 0, 0, 255)).save(b, "PNG")
    assert cssfx.frames_from_bytes(b.getvalue()) is None, "정지 이미지는 None (움짤 아님)"


@test
async def tiles_from_frames_makes_video_tiles():
    """프레임 목록 → 타일별 WebM (움직이는 소스를 썰어 움직이는 타일). 각 타일 valid WebM."""
    fr = cssfx.frames_from_bytes(_gif_bytes(6))
    webms = cssfx.tiles_from_frames(fr, 2, 2, mode="grid")
    assert webms and len(webms) == 4, webms
    assert all(w[:4] == b"\x1aE\xdf\xa3" and len(w) <= 64 * 1024 for w in webms)


@test
async def seq_motions_assemble_in_order():
    """🌧 떨어지기·⌨️ 스트리밍: 뒤 타일은 처음엔 비어있고(아직 안 나옴), 끝엔 꽉 참(다 등장). 앞 타일이 먼저. (크로미움 없이)"""
    tile = Image.new("RGBA", (100, 100), (240, 200, 40, 255))
    for motion in ("drop", "stream"):
        f0 = cssfx._seq_frames(tile, 0, motion, n=24, col_step=2, dur=7)   # 첫 타일(바로 등장 시작)
        f3 = cssfx._seq_frames(tile, 3, motion, n=24, col_step=2, dur=7)   # 뒤 타일(늦게)
        assert f3[0].getchannel("A").getbbox() is None, (motion, "뒤 타일 처음엔 비어있어야")
        assert f0[-1].getchannel("A").getbbox() == (0, 0, 100, 100), (motion, "다 등장하면 꽉 참")


@test
async def flip_frames_are_100x100_and_sequenced():
    """순차 뒤집기: 한 타일의 flip 프레임은 전부 100×100, 열(col)마다 시작이 밀려야(순차). (크로미움 없이 PIL만)"""
    tile = Image.new("RGBA", (100, 100), (240, 200, 40, 255))
    f0 = cssfx._flip_frames(tile, 0, n=18, flip_len=7, col_step=2)
    f3 = cssfx._flip_frames(tile, 3, n=18, flip_len=7, col_step=2)
    assert len(f0) == 18 and all(fr.size == (100, 100) for fr in f0)
    # 0열은 프레임3에서 뒤집힘 한가운데(가로가 확 줄어듦), 3열은 같은 프레임에서 아직 안 뒤집힘(꽉 참) → 순차
    bb = f0[3].getchannel("A").getbbox()
    assert bb is not None and (bb[2] - bb[0]) < 100, ("0열 프레임3은 뒤집힘 중(가로 축소)", bb)
    assert f3[3].getchannel("A").getbbox() == (0, 0, 100, 100), "3열 프레임3은 아직 안 뒤집힘(꽉 참)"


if __name__ == "__main__":
    run_all()
