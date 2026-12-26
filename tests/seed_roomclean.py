"""하네스 데이터: 🧹 그룹 메시지 청소 — 직접 넣은 시간(눌러서 빼기)·켜짐·지난 결과가 보이게."""
import time

import harness

from sodam import roomclean


async def seed(svc):
    now = int(time.time())
    await roomclean.save(svc.db, harness.CHAT, enabled=1, created_by=harness.TG, floor=500,
                         whens=[["daily", "06:00", None, now], ["weekly", "월수 05:30", None, now]],
                         result={"ts": now - 3600, "deleted": 1234, "left": 0, "exact": 1, "why": "", "old": False})


harness.SEEDERS.append(seed)
