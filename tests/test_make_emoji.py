"""🧩 커스텀 이모지 만들기 (make_emoji, sodam/panels/tileemoji.py · emojipack.py · stickerforge/emoji.py).
채팅 글자 옆에 붙여 쓰는 100×100 프리미엄 커스텀 이모지 — 멤버도·방/1:1·글자 또는 사진. (2026-10-28 오너 요청)
python tests/run_all.py make_emoji

뮤테이션:
 1) emojipack.add_emojis 의 'count>=PER_SET → 다음 권' 제거 → full_pack_rolls_to_next_vol FAIL
 2) tileemoji 하루 한도 검사(counter>=cap) 제거 → daily_cap_blocks FAIL
 3) emoji.image_to_emoji 의 keying(배경 빼기)을 원본 그대로로 → photo_emoji_is_transparent FAIL
 4) emojipack 이 Forbidden/peer_invalid 에 NeedsDM 안 던짐 → needs_dm FAIL
 5) tileemoji 가 db.bump(emo:) 안 함 → two_calls_count_toward_cap FAIL
"""
import io
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakes import FakeBot, fake_user, make_db, make_svc, runner  # noqa: E402
from telegram.error import BadRequest  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from sodam import emojipack as EP  # noqa: E402
from sodam.panels import tileemoji as TE  # noqa: E402
from sodam.permissions import Role  # noqa: E402
from sodam.stickerforge import emoji as EM  # noqa: E402
from sodam.tools import ToolCtx  # noqa: E402
from sodam.vision import Attached  # noqa: E402

test, run_all = runner()
ROOM = -100555
MEM = fake_user(20, "멤버", "mem")
import datetime as _dt  # noqa: E402


def make_webps(n: int = 1) -> list:
    out = []
    for _ in range(n):
        im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([10, 10, 90, 90], fill=(200, 30, 30, 255))
        b = io.BytesIO()
        im.save(b, "WEBP", lossless=True)
        out.append(b.getvalue())
    return out


def photo_png() -> bytes:
    im = Image.new("RGB", (300, 300), (255, 255, 255))      # 흰 배경 + 빨간 원
    ImageDraw.Draw(im).ellipse([60, 60, 240, 240], fill=(200, 30, 30))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


class EmojiBot:
    """FakeBot 에 커스텀 이모지 팩 API 를 붙임 (텔레그램처럼 상태 기억·거절)."""
    def __init__(self, bot, no_dm=()):
        self.bot, self.sets, self.no_dm = bot, {}, set(no_dm)
        bot.create_new_sticker_set = self.create
        bot.add_sticker_to_set = self.add
        bot.get_sticker_set = self.get

    async def create(self, user_id, name, title, stickers, sticker_type=None, **kw):
        if user_id in self.no_dm:
            raise BadRequest("Peer_id_invalid")
        assert sticker_type == "custom_emoji", sticker_type
        assert name.endswith("_by_" + self.bot.username) and name[0].isalpha() and "__" not in name, name
        if name in self.sets:
            raise BadRequest("Sticker set name is already occupied")
        self.sets[name] = list(stickers)
        self.bot.calls.append(("create_emoji_set", user_id, name, len(stickers)))

    async def add(self, user_id, name, sticker, **kw):
        if user_id in self.no_dm:
            raise BadRequest("Peer_id_invalid")
        if name not in self.sets:
            raise BadRequest("Stickerset_invalid")
        if len(self.sets[name]) >= EP.PER_SET:
            raise BadRequest("Stickers_too_much")
        self.sets[name].append(sticker)

    async def get(self, name):
        n = len(self.sets.get(name, []))
        return SimpleNamespace(stickers=[SimpleNamespace(custom_emoji_id=f"{name}:{i}") for i in range(n)])


async def world(no_dm=()):
    db = await make_db()
    svc = await make_svc(db, admins=())
    await db.ensure_chat(ROOM, "이모지방")
    await db.upsert_user(MEM)
    bot = FakeBot()
    EmojiBot(bot, no_dm=no_dm)
    return db, svc, bot


def ctx(svc, bot, chat=ROOM, uid=MEM.id, role=Role.MEMBER, settings=None):
    return ToolCtx(svc, bot, chat, fake_user(uid, "멤버", "mem"), role, settings or {"emoji_daily": 5})


# ── emojipack (팩 기계장치) ──────────────────────────────────────
@test
async def add_emojis_creates_pack():
    db, svc, bot = await world()
    name, count, ids = await EP.add_emojis(bot, db, MEM.id, "제휴업체", make_webps(3))
    assert name == f"sodamemoji{MEM.id}_by_sodambot", name
    assert count == 3 and len(ids) == 3, (count, ids)
    # 다시 넣으면 같은 팩에 쌓임
    name2, count2, _ = await EP.add_emojis(bot, db, MEM.id, "x", make_webps(2))
    assert name2 == name and count2 == 5, (name2, count2)


@test
async def full_pack_rolls_to_next_vol():
    """텔레그램 1권 팩이 꽉 차면(too_much) 다음 권으로 (DB 가 아직 자리 있다고 해도 — in-loop 처리)."""
    db, svc, bot = await world()
    name1 = EP.pack_name(MEM.id, 1, "sodambot")
    await EP.add_emojis(bot, db, MEM.id, "x", make_webps(1))   # 1권 생성
    ebw = bot.add_sticker_to_set.__self__                      # EmojiBot 래퍼
    ebw.sets[name1] = [object()] * EP.PER_SET                  # 텔레그램 쪽은 꽉 참
    await db._write("UPDATE emoji_packs SET count=10 WHERE user_id=? AND vol=1", (MEM.id,))  # DB 는 자리 있다고 (stale)
    name, count, _ = await EP.add_emojis(bot, db, MEM.id, "x", make_webps(1))
    assert "v2" in name and count == 1, (name, count)         # 꽉 찼으니 2권으로


@test
async def needs_dm():
    db, svc, bot = await world(no_dm={MEM.id})
    try:
        await EP.add_emojis(bot, db, MEM.id, "x", make_webps(1))
        assert False, "NeedsDM 를 던져야 함"
    except EP.NeedsDM:
        pass


# ── 사진 → 이모지 (배경 빼기) ──────────────────────────────────
@test
async def photo_emoji_is_transparent():
    """흰 배경 빨간 원 → 배경이 빠져 투명 비율이 높아야 함 (여백만이 아니라 원 밖 흰 배경까지)."""
    import numpy as np
    img = EM.image_to_emoji(photo_png())
    assert img.size == (100, 100), img.size
    a = np.asarray(img.getchannel("A"))
    assert (a < 16).mean() > 0.4, f"배경이 안 빠짐(투명 비율 낮음): {(a<16).mean():.2f}"   # keying 없으면 ~0.22 (여백뿐)
    assert a[50, 50] > 200, f"가운데 피사체는 남아야 함: {a[50,50]}"
    w = EM.to_webp(img)
    assert Image.open(io.BytesIO(w)).size == (100, 100)


# ── 도구 make_emoji ────────────────────────────────────────────
@test
async def tool_text_mode_makes_pack():
    db, svc, bot = await world()
    c = ctx(svc, bot)
    out = await TE.t_make_emoji(c, {"text": "A", "style": "gold"})
    assert "addemoji" in out and c.quiet, out
    assert bot.named("create_emoji_set"), "팩이 만들어져야 함"
    # 링크를 방에 보냄
    assert any("addemoji" in str(cc) for cc in bot.calls), bot.calls
    # 하루 한도 카운터가 올라감
    day = _dt.datetime.now(svc.cfg.tz).strftime("%Y-%m-%d")
    assert await db.counter(day, 0, f"emo:{MEM.id}") == 1


@test
async def tool_photo_mode():
    db, svc, bot = await world()
    c = ctx(svc, bot)
    c.image = Attached(photo_png(), "image/png", MEM.id)     # 붙은·답장한 사진 경로
    out = await TE.t_make_emoji(c, {"source": "photo"})
    assert "addemoji" in out and c.quiet, out
    assert bot.named("create_emoji_set"), out


@test
async def photo_tiles_request_slices_into_many():
    """🧩 사진 + '조각/타일' → 한 장이 아니라 여러 타일로 썰어 팩 (이어 치면 큰 그림 복원).
    (2026-12-10 오너: ATM 배너 던지고 '조각 타일 만들어' 했는데 100 하나로만 나왔음.)"""
    db, svc, bot = await world()
    c = ctx(svc, bot)
    c.image = Attached(photo_png(), "image/png", MEM.id)
    out = await TE.t_make_emoji(c, {"source": "photo", "tiles": "3x2"})   # 6조각
    assert "addemoji" in out, out
    p = await EP.packs(db, MEM.id, "static")
    assert p and p[0]["count"] == 6, ("한 장이 아니라 6조각이어야", p, out)
    # tiles 안 주면 예전처럼 한 장 (프사 이모지)
    c2 = ctx(svc, bot, uid=MEM.id + 1)
    c2.image = Attached(photo_png(), "image/png", MEM.id + 1)
    await TE.t_make_emoji(c2, {"source": "photo"})
    p2 = await EP.packs(db, MEM.id + 1, "static")
    assert p2 and p2[0]["count"] == 1, ("tiles 없으면 한 장", p2)


def gif_png(n=6):
    import io as _io
    frames = [Image.new("RGBA", (200, 200), ((i * 40) % 255, 30, 60, 255)) for i in range(n)]
    b = _io.BytesIO(); frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], duration=80, loop=0)
    return b.getvalue()


@test
async def animated_source_makes_a_moving_emoji():
    """🎬 움직이는 GIF 를 주면 멈춘(정지) 이모지가 아니라 '움직이는' 이모지(동영상 팩)로.
    (2026-12-10 오너: GIF 는 움직이는데 이모지는 멈춰있음.)"""
    db, svc, bot = await world()
    c = ctx(svc, bot)
    c.image = Attached(gif_png(6), "image/gif", MEM.id)      # 원본 애니 바이트
    out = await TE.t_make_emoji(c, {"source": "photo"})
    assert "addemoji" in out, out
    assert len(await EP.packs(db, MEM.id, "video")) == 1, ("움직이는 소스 = 동영상 팩", out)
    assert len(await EP.packs(db, MEM.id, "static")) == 0


@test
async def text_tile_request_slices_banner_into_grid():
    """글자도 '조각·전광판' → 글자당 타일이 아니라 배너를 격자로 썰어 여러 타일 (오도야 홍보 스타일, 스타일 연속).
    (2026-12-10 오너: 글자도 타일로 하면 그리드로 쪼개 여러개.)"""
    db, svc, bot = await world()
    from sodam import cssfx
    oh, orr = cssfx.have_cssfx, cssfx.render_spec

    async def fake_render(spec):
        b = io.BytesIO(); Image.new("RGBA", (800, 200), (240, 200, 40, 255)).save(b, "PNG"); return b.getvalue()
    cssfx.have_cssfx = lambda: True
    cssfx.render_spec = fake_render
    try:
        c = ctx(svc, bot)
        c.request_msg = SimpleNamespace(text="박오도 전광판 조각으로 만들어", caption=None)
        out = await TE.t_make_emoji(c, {"text": "박오도", "style": "gold", "design": 2})   # design 지정 = 카드 건너뜀
    finally:
        cssfx.have_cssfx, cssfx.render_spec = oh, orr
    assert "addemoji" in out, out
    p = await EP.packs(db, MEM.id, "static")
    assert p and p[0]["count"] >= 4, ("배너를 여러 조각으로 썰어야", p, out)


@test
async def daily_cap_blocks():
    db, svc, bot = await world()
    day = _dt.datetime.now(svc.cfg.tz).strftime("%Y-%m-%d")
    for _ in range(5):
        await db.bump(day, 0, f"emo:{MEM.id}")               # 이미 5개 썼음
    out = await TE.t_make_emoji(ctx(svc, bot, settings={"emoji_daily": 5}), {"text": "A"})
    assert "하루" in out and "5개" in out, out
    assert not bot.named("create_emoji_set"), "한도 넘으면 안 만들어야 함"


@test
async def owner_bypasses_cap():
    db, svc, bot = await world()
    day = _dt.datetime.now(svc.cfg.tz).strftime("%Y-%m-%d")
    for _ in range(5):
        await db.bump(day, 0, f"emo:{MEM.id}")
    out = await TE.t_make_emoji(ctx(svc, bot, role=Role.OWNER, settings={"emoji_daily": 5}), {"text": "A"})
    assert "addemoji" in out, out                            # 오너는 한도 면제


@test
async def two_calls_count_toward_cap():
    db, svc, bot = await world()
    await TE.t_make_emoji(ctx(svc, bot, settings={"emoji_daily": 2}), {"text": "A"})
    await TE.t_make_emoji(ctx(svc, bot, settings={"emoji_daily": 2}), {"text": "B"})
    out = await TE.t_make_emoji(ctx(svc, bot, settings={"emoji_daily": 2}), {"text": "C"})
    assert "하루" in out, out                                # 세 번째는 막힘 (bump 가 쌓여야)


@test
async def tool_needs_dm_shows_open_button():
    db, svc, bot = await world(no_dm={MEM.id})
    c = ctx(svc, bot)
    out = await TE.t_make_emoji(c, {"text": "A"})
    assert "1:1" in out and c.quiet, out
    assert any("1:1" in str(cc) for cc in bot.named("send_message")), bot.calls


@test
async def vague_request_shows_style_card_then_builds():
    """손님이 재질·움직임을 안 말하면(요청 글에 금색·움직 등 없음) 바로 안 만들고 역질문 카드를 띄운다.
    버튼을 누르면(_picked/design) 그대로 제작. 낱말이 있으면 바로 만든다 (2026-12-10 오너 '역질문 카드')."""
    db, svc, bot = await world()
    # ① 재질·움직임 낱말 없는 요청 → 역질문 카드만, 팩 안 만듦
    c = ctx(svc, bot)
    c.request_msg = SimpleNamespace(text="청담 이모지 만들어", message_id=7)
    out = await TE.t_make_emoji(c, {"text": "청담", "style": "gold"})   # 모델이 gold 를 넣어도 요청에 낱말 없으면 물어봄
    assert c.quiet and "카드" in out, out
    sends = [x for x in bot.calls if x[0] == "send_message"]
    carded = [x for x in sends if x[3].get("reply_markup")]
    assert carded and any("어떤 이모지로" in x[2] for x in carded), "역질문 카드가 떠야"
    assert not any("addemoji" in x[2] for x in sends), "아직 팩 안 만듦"

    # ② 요청에 '금색' 있으면 바로 만듦 (카드 X)
    db2, svc2, bot2 = await world()
    c2 = ctx(svc2, bot2)
    c2.request_msg = SimpleNamespace(text="청담 금색으로 이모지", message_id=8)
    out2 = await TE.t_make_emoji(c2, {"text": "청담", "style": "gold"})
    assert "addemoji" in out2, out2

    # ③ 버튼 누른 요청(_picked)은 스타일 낱말 없어도 바로 만듦
    db3, svc3, bot3 = await world()
    c3 = ctx(svc3, bot3)
    out3 = await TE.t_make_emoji(c3, {"text": "청담", "style": "fire", "_picked": True})
    assert "addemoji" in out3, out3

    # ④ 버튼 콜백 경로(_emo_rerun)가 저장된 토큰으로 ToolCtx 를 재구성해 실제로 팩을 만든다
    db4, svc4, bot4 = await world()
    await svc4.db.ensure_chat(ROOM, "이모지방")
    spec = {"c": ROOM, "u": MEM.id, "n": "멤버", "un": "mem", "r": int(Role.MEMBER),
            "t": "청담", "fr": "gold", "fo": None, "em": "⭐", "ti": None, "st": "neon"}
    await TE._emo_rerun(svc4, bot4, spec)
    assert any(x[0] == "send_message" and "addemoji" in x[2] for x in bot4.calls), "콜백이 팩을 만들어 링크를 보내야"


@test
async def stickers_are_attached_for_upload():
    """InputSticker 안의 새 WEBP 는 attach=True 로 만들어야 PTB 가 멀티파트 attach:// 로 올린다.
    누락하면 텔레그램이 'field sticker must be of type string' 로 거절 → 모든 이모지 등록이 깨졌었다 (2026-12-09)."""
    from sodam import emojipack
    sts = emojipack._stickers([b"RIFFxxxxWEBP", b"RIFFyyyyWEBP"], "⭐")
    assert len(sts) == 2
    for s in sts:
        assert getattr(s.sticker, "attach_uri", None), "InputFile 이 attach:// 로 안 감 (attach=True 누락 → 등록 거절)"


@test
async def video_emojis_go_to_a_separate_pack():
    """동영상(WebM) 이모지는 static 과 포맷 혼합 불가라 별도 팩(이름·fmt 분리). vol 오프셋으로 PK 안 겹침 (v3)."""
    db, svc, bot = await world()
    ns, _, _ = await EP.add_emojis(bot, db, MEM.id, "t", [b"webpA"], "⭐", fmt="static")
    nv, _, _ = await EP.add_emojis(bot, db, MEM.id, "t", [b"webmA"], "⭐", fmt="video")
    assert ns != nv, (ns, nv)
    assert "sodamemojiv" in nv, nv
    assert len(await EP.packs(db, MEM.id, "static")) == 1
    assert len(await EP.packs(db, MEM.id, "video")) == 1


@test
async def emoji_off_blocks_members():
    db, svc, bot = await world()
    out = await TE.t_make_emoji(ctx(svc, bot, settings={"emoji_daily": 0}), {"text": "A"})
    assert "꺼져" in out, out
    # 오너는 0 이어도 됨
    out2 = await TE.t_make_emoji(ctx(svc, bot, role=Role.OWNER, settings={"emoji_daily": 0}), {"text": "A"})
    assert "addemoji" in out2, out2


@test
async def animated_request_without_chromium_degrades_gracefully():
    """🎬 움직이는 요청인데 서버에 크로미움이 아직 없으면 → 정지로 때우지 말고 '곧 됩니다' 안내 (팩 안 만듦).
    (서버 테스트는 node/크로미움 설치 전에 도니까 이 경로가 깨지면 배포가 막힘.)"""
    db, svc, bot = await world()
    from sodam import cssfx
    orig = cssfx.have_cssfx
    cssfx.have_cssfx = lambda: False
    try:
        out = await TE.t_make_emoji(ctx(svc, bot), {"text": "일루왕", "motion": "flip"})
    finally:
        cssfx.have_cssfx = orig
    assert "크로미움" in out, out
    assert "addemoji" not in out, out                      # 팩 안 만들어짐
    assert await db.counter(_dt.datetime.now(svc.cfg.tz).strftime("%Y-%m-%d"), 0, f"emo:{MEM.id}") == 0


@test
async def animated_request_makes_a_video_pack():
    """🎬 motion 이 있으면 cssfx 움짤 타일 → 동영상(video) 팩으로 (정지 WEBP 아님). 라우팅만 검증 (렌더는 가짜)."""
    db, svc, bot = await world()
    from sodam import cssfx
    oh, of = cssfx.have_cssfx, cssfx.make_motion_tiles      # _make_animated 는 flip 이면 make_motion_tiles 호출

    async def fake_motion(spec, cols, rows=1, **kw):
        return [b"webmA", b"webmB", b"webmC"]
    cssfx.have_cssfx = lambda: True
    cssfx.make_motion_tiles = fake_motion
    try:
        out = await TE.t_make_emoji(ctx(svc, bot), {"text": "일루왕", "style": "gold", "motion": "flip"})
    finally:
        cssfx.have_cssfx, cssfx.make_motion_tiles = oh, of
    assert "addemoji" in out and "움직이는" in out, out
    assert len(await EP.packs(db, MEM.id, "video")) == 1    # 동영상 팩에 들어감
    assert len(await EP.packs(db, MEM.id, "static")) == 0


@test
async def row_tiles_force_single_row():
    """오너 '가로 1줄 조각타일': tiles='row' 면 세로비율 상관없이 한 줄 (cols,1)."""
    ctx = SimpleNamespace(request_msg=None)
    wide = Image.new("RGBA", (600, 100))
    g = TE._tile_grid(ctx, {"tiles": "row"}, wide)
    assert g and g[1] == 1 and g[0] >= 2, g
    tall = Image.new("RGBA", (200, 200))       # 정사각이어도 row 면 한 줄
    g2 = TE._tile_grid(ctx, {"tiles": "row"}, tall)
    assert g2 and g2[1] == 1, g2
    # '가로' 한글도 됨
    assert TE._tile_grid(ctx, {"tiles": "가로"}, wide)[1] == 1


@test
async def blur_is_an_animated_effect():
    """오너 '효과·블러도': blur 가 움직임 효과로 매핑되고 애니 대상이어야."""
    assert TE._MOTION_MAP.get("blur") == "blur" and TE._MOTION_MAP.get("흐림") == "blur"
    assert "blur" in TE._ANIM_MOTIONS, "blur 가 애니 모션 집합에 있어야 _make_animated 로 감"


if __name__ == "__main__":
    run_all()
