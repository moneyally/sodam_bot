"""전송 제한기 '우선(priority)' 경로 — python tests/run_all.py rate_priority

2026-12 오너: 자동답글 '.reply 질문 대답 답변' 3개 치면 질문·대답은 바로, **답변(3번째)부터 10초+**.
원인: 게임 도배 막으려 만든 그룹 버스트 제한(한 방 3개/15초, GROUP_BURST)이 **키워드 자동답글까지** 묶어서,
방이 조금만 바빠도(최근 봇 글 1~2개) 3번째 답글이 burst 소진 뒤 5~10초씩 밀렸음 (aiolimiter 실측 재현).
고침: 자동답글·노트처럼 사람이 부른 '정해진 답'은 rate_limit_args=PRIORITY → _run_request(group=False) 로
그룹 버스트를 건너뜀(전체 25/초만). 단 429 받은 방은 priority 여도 _chat_until 로 쉰다(또 걸리면 안 되니까)."""
import time

from fakes import runner

from sodam import ratelimit

test, run_all = runner()
CHAT = -100500


async def _rec_group(rl):
    """_run_request 가 받은 group 인자만 기록(실제 전송·제한기 획득은 건너뜀)."""
    seen = []

    async def rec(**kw):
        seen.append(kw["group"])
        return True
    rl._run_request = rec
    return seen


async def _cb():
    return True


@test
async def priority_skips_group_burst_but_normal_posts_do_not():
    rl = ratelimit.ChatRateLimiter()
    seen = await _rec_group(rl)
    data = {"chat_id": CHAT}
    await rl.process_request(_cb, (), {}, "sendMessage", data, None)                 # 보통 글
    await rl.process_request(_cb, (), {}, "sendMessage", data, ratelimit.PRIORITY)   # 우선(자동답글)
    await rl.process_request(_cb, (), {}, "copyMessage", data, ratelimit.PRIORITY)   # 우선(원본 복사)
    await rl.process_request(_cb, (), {}, "sendChatAction", data, None)              # 입력중(글 아님)
    assert seen[0] == CHAT, f"보통 글은 그 방 버스트 제한기를 타야(group=방): {seen[0]}"
    assert seen[1] is False, f"우선 글은 버스트 건너뜀(group=False): {seen[1]}"
    assert seen[2] is False, f"우선 복사도 버스트 건너뜀: {seen[2]}"
    assert seen[3] is False, "입력중 표시는 원래 group=False"


@test
async def priority_retries_arg_is_stripped_not_used_as_count():
    """PRIORITY 는 dict 라, 이게 그대로 max_retries(=range)로 쓰이면 터진다 → retries 로 분리돼야."""
    rl = ratelimit.ChatRateLimiter()
    await _rec_group(rl)
    # 터지지 않고 한 번에 보내짐 (dict 를 int 처럼 range(dict+1) 하면 TypeError)
    await rl.process_request(_cb, (), {}, "sendMessage", {"chat_id": CHAT}, ratelimit.PRIORITY)


@test
async def priority_still_waits_for_a_throttled_room():
    """우선이어도 그 방이 429 로 쉬는 중(_chat_until)이면 그만큼 기다렸다 보낸다 — 또 429 안 맞게."""
    rl = ratelimit.ChatRateLimiter()
    await _rec_group(rl)
    rl._chat_until[CHAT] = time.monotonic() + 0.25     # 이 방만 0.25초 쉼
    t0 = time.monotonic()
    await rl.process_request(_cb, (), {}, "sendMessage", {"chat_id": CHAT}, ratelimit.PRIORITY)
    waited = time.monotonic() - t0
    assert waited >= 0.2, f"우선이어도 429 받은 방은 _chat_until 만큼 기다려야: {waited:.2f}s"


@test
async def non_group_chat_does_not_crash_on_priority_dict():
    """1:1(양수 chat_id)은 PTB 기본 경로로 가는데, PRIORITY dict 를 retries 로 넘기면 안 됨(int 만)."""
    rl = ratelimit.ChatRateLimiter()
    hits = []

    async def base(self, callback, args, kwargs, endpoint, data, rate_limit_args):
        hits.append(rate_limit_args)        # 여기엔 dict 가 아니라 int/None 이어야
        return True
    # super().process_request 를 흉내: 부모 클래스 메서드를 가로채 인자만 확인
    import telegram.ext
    orig = telegram.ext.AIORateLimiter.process_request
    telegram.ext.AIORateLimiter.process_request = base
    try:
        await rl.process_request(_cb, (), {}, "sendMessage", {"chat_id": 777}, ratelimit.PRIORITY)
    finally:
        telegram.ext.AIORateLimiter.process_request = orig
    assert hits and not isinstance(hits[0], dict), f"1:1 경로엔 dict 가 가면 안 됨: {hits[0]!r}"


if __name__ == "__main__":
    import asyncio
    asyncio.run(run_all())
