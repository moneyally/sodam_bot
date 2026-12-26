#!/usr/bin/env bash
# 서버 갱신 (root): git fetch → 새 코드를 임시 폴더에서 테스트 → 통과해야만 적용·재시작 →
# 로그에 '시작! (버전 <새 커밋>' 이 안 뜨면 이전 커밋으로 되돌리고 다시 켬.
# 사용: sodam-update [브랜치]      (= /opt/sodam/deploy/update.sh, install.sh 가 링크)
#       sodam-update --force      새 커밋이 없어도 테스트·재시작
#       sodam-update --quiet      새 커밋 없으면 조용히 끝 (sodam-autoupdate.timer 용)
set -euo pipefail
APP_DIR=${APP_DIR:-$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)}
PY=${PY:-$APP_DIR/.venv/bin/python}
RUN_AS=${RUN_AS-sodam}              # 테스트를 돌릴 사용자 (빈 값 = 지금 사용자, 테스트용)
SYSTEMCTL=${SYSTEMCTL:-systemctl}
JOURNALCTL=${JOURNALCTL:-journalctl}
START_WAIT=${START_WAIT:-90}
LOCK=${LOCK:-/run/lock/sodam-update.lock}
UNIT_DIR=${UNIT_DIR:-/etc/systemd/system}
FORCE=0; QUIET=0; BRANCH=""
for a in "$@"; do
    case $a in
        --force) FORCE=1 ;;
        --quiet) QUIET=1 ;;
        -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
        -*) echo "모르는 옵션: $a" >&2; exit 2 ;;
        *) BRANCH=$a ;;
    esac
done
[ -z "$RUN_AS" ] || [ "$(id -u)" -eq 0 ] || { echo "root 로 실행하세요 (sudo sodam-update)." >&2; exit 1; }

say() { [ "$QUIET" -eq 1 ] || echo "$@"; }
# 결과 한 줄 → data/*.status (봇이 5분마다 읽어 실패면 오너 1:1 로 — sodam/diag.py report_server_status)
report() {   # report 파일이름 내용…
    local f="$APP_DIR/data/$1"; shift
    mkdir -p "$APP_DIR/data" 2>/dev/null || return 0
    printf '%s %s\n' "$(date '+%F %T')" "$*" > "$f" 2>/dev/null || return 0
    [ -z "$RUN_AS" ] || chown "$RUN_AS:" "$f" 2>/dev/null || true
}
log() { echo "$(date '+%F %T') [update] $*"; }
g() { git -C "$APP_DIR" "$@"; }

exec 9>"$LOCK"
flock -n 9 || { say "다른 갱신이 진행 중"; exit 0; }

# 📞 진행 중 통화가 있나 (DB 읽기 전용). 20분 넘은 '안 끝난' 줄은 유령(통화 최대 15분)이라 무시.
VOICE_POSTPONE_MAX=${VOICE_POSTPONE_MAX:-3600}   # 통화 때문에 미루는 최대 시간(초) — 업데이트가 영영 막히지 않게
db_file() {
    local rel=""
    [ -f "$APP_DIR/.env" ] && rel=$(sed -n 's/^DB_PATH=//p' "$APP_DIR/.env" | tail -1 | tr -d "\"'\r ")
    rel=${rel:-data/sodam.db}
    case $rel in /*) echo "$rel" ;; *) echo "$APP_DIR/$rel" ;; esac
}
# voice_busy [music] — 통화 중이면 0. music 을 주면 노래 트는 중도 셈 (테스트 미루기용 — 테스트가 CPU 를 다 써서 노래가 멈춤).
# 음성 담당 재시작은 통화만 기다림: 노래는 재시작해도 하던 곡 위치부터 이어 트는데, 노래까지 기다리면 노래가 계속 나오는 방에선
# 새 버전이 영영 안 들어감 (2026-10-09 실제: 우회 길 고침이 1시간 넘게 안 들어가 '쿠키' 오류가 계속 뜸).
voice_busy() {
    local db n
    db=$(db_file)
    [ -f "$db" ] || return 1
    n=$("$PY" - "$db" "${1:-}" 2>/dev/null <<'PYEOF'
import sqlite3, sys, time
try:
    c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=5)
    n = c.execute("SELECT COUNT(*) FROM voice_calls WHERE end_ts IS NULL AND start_ts>?",
                  (int(time.time()) - 1200,)).fetchone()[0]
    try:   # 🎵 노래 트는 중 (music 일 때만). 지금 곡이 playing 인 방
        if sys.argv[2] == "music":   # 곡과 곡 사이 빈틈에도 (2026-10-09: 그 틈에 시험이 시작돼 노래가 0.01초씩 끊김) — 열린 노래 자리면 셈
            # 끝 기록이 안 남은 옛 자리도 있어서(재시작 등) 자리만으론 안 셈 — 그 방에 틀 곡(지금·대기)이 남아 있어야
            n += c.execute("SELECT COUNT(*) FROM music_sessions s WHERE s.end_ts IS NULL AND EXISTS "
                           "(SELECT 1 FROM music_queue q WHERE q.chat_id=s.chat_id AND q.state IN ('playing','queued'))"
                           ).fetchone()[0]
    except sqlite3.Error:
        pass
    print(n)
except sqlite3.Error:
    print(0)
PYEOF
) || return 1
    [ "${n:-0}" -gt 0 ] 2>/dev/null
}
# 통화 중이면 0 (= 미룸). 처음 미룬 시각을 data/update.postponed 에 두고 VOICE_POSTPONE_MAX 가 지나면 그냥 진행.
postpone_for_call() {
    local f="$APP_DIR/data/update.postponed" now first
    if [ "$FORCE" -eq 1 ] || ! voice_busy music; then rm -f "$f"; return 1; fi
    now=$(date +%s)
    mkdir -p "$APP_DIR/data" 2>/dev/null || true
    [ -f "$f" ] || echo "$now" > "$f"
    first=$(cat "$f" 2>/dev/null); first=${first:-$now}
    if [ $((now - first)) -ge "$VOICE_POSTPONE_MAX" ]; then
        log "voice: 통화 때문에 $(( (now - first) / 60 ))분 미뤘음 → 더 안 미루고 진행"
        rm -f "$f"; return 1
    fi
    return 0
}

units() {   # 켜 둔 봇들 (딜러는 .env.dealer 가 있고 켜 둔 경우만)
    echo sodam
    if [ -f "$APP_DIR/.env.dealer" ] && $SYSTEMCTL is-enabled -q sodam-dealer 2>/dev/null; then echo sodam-dealer; fi
}

# 📞 음성 담당(sodam-voice): 본체가 뜬 뒤 따로 — 패키지·서비스 파일 설치·재시작. 실패해도 본체는 그대로 (되돌리지 않음).
# VOICE_SETUP=auto(기본: root 설치일 때만 — RUN_AS 있음) / 1(항상, 테스트용) / 0(안 함)
VOICE_SETUP=${VOICE_SETUP:-auto}
RETRY_STAMP="$APP_DIR/data/update.retry"   # 새 커밋 없을 때 설치 재시도 간격 (10분)
REQ_STAMP="$APP_DIR/data/requirements.installed"   # 마지막으로 설치 성공한 requirements.txt 의 sha256 — 같으면 pip 건너뜀
VOICE_PENDING="$APP_DIR/data/voice.restart_pending"   # 통화 중이라 못 한 음성 재시작 → 다음 타이머(새 커밋 없어도)에서
# 🎧 음질 높인 ntgcalls (deploy/ntgcalls/patch_hq.py 를 GitHub Actions 'ntgcalls HQ wheel' 로 빌드, 서버 /opt/sodam-hq 에 둠).
# 해시가 맞을 때만, 설치된 게 원래 부품이면 덮어씀 (pip 가 같은 3.0.0 이라 그냥 두지만 venv 를 새로 만들면 원래 것으로 돌아가서).
HQ_DIR=${HQ_DIR:-/opt/sodam-hq}
HQ_SHA=5ef208e14f9485dbb6b0c19e8d389dc21a3354489324e154ee7913e0cac24bd0
hq_wheel() {
    local w so
    w=$(ls "$HQ_DIR"/ntgcalls-3.0.0-cp312-*.whl 2>/dev/null | head -n1 || true)
    [ -n "$w" ] || return 0
    [ "$(sha256sum "$w" | cut -d' ' -f1)" = "$HQ_SHA" ] || { log "voice: 음질 부품 해시가 다름 → 안 깖"; return 0; }
    so=$("$PY" -c 'import importlib.util as u; print(u.find_spec("ntgcalls").origin)' 2>/dev/null) || return 0
    grep -q NTG_OPUS_BITRATE "$so" 2>/dev/null && return 0
    "$PY" -m pip install -q --disable-pip-version-check --force-reinstall --no-deps "$w" \
        && log "voice: 음질 높인 ntgcalls 설치" || log "voice: 음질 부품 설치 실패 (원래 것으로 계속)"
}

voice_setup() {
    case $VOICE_SETUP in
        0) return 0 ;;
        1) ;;
        *) [ -n "$RUN_AS" ] || return 0 ;;
    esac
    [ -f "$APP_DIR/deploy/sodam-voice.service" ] || return 0
    # 음성 관련 파일이 안 바뀌었고 이미 돌고 있으면 그대로 (재시작 = 진행 중 통화가 끊김). 미뤄 둔 재시작이 있으면 비교 안 함.
    if [ ! -f "$VOICE_PENDING" ] && $SYSTEMCTL is-active -q sodam-voice 2>/dev/null && [ -n "${PREV:-}" ] \
        && g diff --quiet "$PREV" HEAD -- sodam/voice sodam/mtproto.py sodam/db.py sodam/config.py \
               requirements-voice.txt deploy/sodam-voice.service; then
        log "voice: 바뀐 것 없음 → 통화 유지"; return 0
    fi
    # 테스트(약 20분) 도중 통화가 시작됐을 수 있음 → 재시작 바로 전에 다시 확인, 통화 중이면 이번엔 건너뛰고 표시만
    if voice_busy; then
        mkdir -p "$APP_DIR/data" 2>/dev/null || true
        date +%s > "$VOICE_PENDING" 2>/dev/null || true
        log "voice: 통화 중 → 음성 담당 재시작은 통화 끝난 뒤 다음 타이머로 미룸"
        return 0
    fi
    rm -f "$VOICE_PENDING"
    "$PY" -m pip install -q --disable-pip-version-check -r "$APP_DIR/requirements-voice.txt" \
        || { log "voice: 패키지 설치 실패 (본체는 정상)"; return 0; }
    hq_wheel
    if ! cmp -s "$APP_DIR/deploy/sodam-voice.service" "$UNIT_DIR/sodam-voice.service"; then
        cp "$APP_DIR/deploy/sodam-voice.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload
    fi
    $SYSTEMCTL is-enabled -q sodam-voice 2>/dev/null || $SYSTEMCTL enable -q sodam-voice
    $SYSTEMCTL restart sodam-voice && log "voice: 음성 담당 재시작" || log "voice: 재시작 실패 (journalctl -u sodam-voice)"
}

# 🔌 원격 점검 창구(sodam-diag) + Caddy(https://<공인IP>.sslip.io, 인증서 자동) + 방화벽 80·443. 실패해도 본체는 그대로.
# 창구는 읽기 전용·토큰 필수 (sodam/diag.py). 토큰은 봇이 오너 1:1 로만 보냄.
DIAG_PORT=${DIAG_PORT:-8787}
MINIAPP_PORT=${MINIAPP_PORT:-8790}   # 🎁 미니앱 (봇 프로세스 안 웹 서버, sodam/miniapp.py) — Caddy /app*
SSHWS_PORT=${SSHWS_PORT:-8023}
SSHD_CONF=${SSHD_CONF:-/etc/ssh/sshd_config}
ROOT_KEYS=${ROOT_KEYS:-/root/.ssh/authorized_keys}
diag_setup() {
    [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-diag.service" ] || return 0
    local apt=(env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 -y -q)
    if ! command -v caddy >/dev/null 2>&1; then   # 자동 보안 업데이트가 잠금을 잡고 있으면 기다림 · 목록이 오래됐으면 update 뒤 한 번 더
        "${apt[@]}" install caddy >/dev/null 2>&1 || { "${apt[@]}" update >/dev/null 2>&1 && "${apt[@]}" install caddy >/dev/null 2>&1; } \
            || { log "diag: caddy 설치 실패 (본체는 정상)"; report diag_setup.status "diag_fail caddy 설치 실패"; return 0; }
    fi
    local ip host conf
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')
    [ -n "$ip" ] || { log "diag: 공인 IP 를 모름"; report diag_setup.status "diag_fail 공인 IP 모름"; return 0; }
    host="${ip//./-}.sslip.io"
    conf=$(mktemp)
    if [ -f "$APP_DIR/deploy/sodam-sshws.service" ]; then   # 🔐 /sshws = SSH 웹소켓 다리 (sodam/sshws.py), 나머지 = 점검 창구
        printf '%s {\n\thandle /sshws {\n\t\treverse_proxy 127.0.0.1:%s\n\t}\n\thandle /app* {\n\t\tencode gzip\n\t\treverse_proxy 127.0.0.1:%s\n\t}\n\thandle {\n\t\tencode gzip\n\t\treverse_proxy 127.0.0.1:%s\n\t}\n}\n' \
            "$host" "$SSHWS_PORT" "$MINIAPP_PORT" "$DIAG_PORT" > "$conf"
    else
        printf '%s {\n\thandle /app* {\n\t\tencode gzip\n\t\treverse_proxy 127.0.0.1:%s\n\t}\n\thandle {\n\t\tencode gzip\n\t\treverse_proxy 127.0.0.1:%s\n\t}\n}\n' \
            "$host" "$MINIAPP_PORT" "$DIAG_PORT" > "$conf"
    fi
    # 같은 서버의 다른 서비스 주소 (sites 폴더가 있을 때만). 이 줄이 없으면 배포할 때마다 그 주소가 지워진다.
    [ -d "${CADDY_SITES:-/etc/caddy/sites}" ] && printf '\nimport %s/*.caddy\n' "${CADDY_SITES:-/etc/caddy/sites}" >> "$conf"
    if ! cmp -s "$conf" /etc/caddy/Caddyfile; then
        cp "$conf" /etc/caddy/Caddyfile && $SYSTEMCTL reload-or-restart caddy && log "diag: Caddy → https://$host"
    fi
    rm -f "$conf"
    $SYSTEMCTL is-enabled -q caddy 2>/dev/null || $SYSTEMCTL enable -q caddy
    if command -v ufw >/dev/null 2>&1; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi
    if ! cmp -s "$APP_DIR/deploy/sodam-diag.service" "$UNIT_DIR/sodam-diag.service"; then
        cp "$APP_DIR/deploy/sodam-diag.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload
    fi
    $SYSTEMCTL is-enabled -q sodam-diag 2>/dev/null || $SYSTEMCTL enable -q sodam-diag
    if $SYSTEMCTL restart sodam-diag; then
        log "diag: 점검 창구 재시작"; report diag_setup.status "diag_ok https://$host"
    else
        log "diag: 재시작 실패 (journalctl -u sodam-diag)"; report diag_setup.status "diag_fail sodam-diag 시작 실패"
    fi
}

# 🔐 SSH 웹소켓 다리 (sodam/sshws.py, 오너 결정 2026-10-01): 클로드 작업 환경은 HTTPS 만 나가서 22번이 막힘 → Caddy /sshws → 127.0.0.1:22.
# 지키는 것: 다리 = 점검 토큰 필요 · sshd = 127.0.0.1 에서 온 접속은 비밀번호 로그인 금지(키만) · 클로드 키 = from="127.0.0.1,::1" 로만.
# 끄기: systemctl disable --now sodam-sshws (다음 배포 때 다시 켜지지 않게 하려면 deploy/sodam-sshws.service 를 지우고 배포)
# 🎵 노래 받기 우회 길 (Cloudflare WARP → wireproxy SOCKS5 127.0.0.1:40000). 프로그램은 고정 버전·해시 확인, WARP 무료 계정은 처음 한 번 등록.
WARP_DIR=${WARP_DIR:-/opt/sodam-warp}
# 버전을 올리면 해시도 같이 (서버에서 받아 sha256sum 으로 잰 값). 깔린 판이 다르면 warp_fetch 가 새로 받아 바꾼다.
# 2026-12-21: wgcf 2.2.29→2.3.1 (새 계정 등록·generate 서버 확인). wireproxy 는 1.0.9 에 묶어 둔다 — 1.1.3 은 와프 연결(warp=on)은
# 되는데 유튜브 소리가 '형식 없음'으로 안 받아짐 (같은 계정·쿠키·곡으로 옛판·새판 나란히 2곡씩 서버 실측: 옛판 2/2, 새판 0/2).
# 올리려면 먼저 그 비교를 다시 해 볼 것. 저장소는 whyvl → windtf 로 옮겼다 (옛 주소도 넘겨 줌).
WGCF_VER=2.3.1
WGCF_URL=https://github.com/ViRb3/wgcf/releases/download/v${WGCF_VER}/wgcf_${WGCF_VER}_linux_amd64
WGCF_SHA=4fb7a136aa470ece11d17949c7db07b040ec9c604742dc8680bcf1889f85d0c8
WIREPROXY_VER=1.0.9
WIREPROXY_URL=https://github.com/windtf/wireproxy/releases/download/v${WIREPROXY_VER}/wireproxy_linux_amd64.tar.gz
WIREPROXY_SHA=beea2016a34e24762d539d7ff727188ab6709e58072d7a69085c5d4f0ae665dc
# 길 두 개 (2026-10-09): WARP 계정 둘 = 따로 도는 터널 둘 → 한쪽 프로그램이 죽거나 막혀도 다른 길로 (코드가 지난번에 된 길부터).
# 나가는 IP 는 Cloudflare 가 정해서 같을 수도 있음 → 상태 파일에 두 길의 IP 를 남김.
# warp_fetch <폴더>: wireproxy·wgcf 가 정한 버전이 아니면 받아서 해시를 확인하고 바꾼다 (같은 폴더 안 임시 파일 →
# mv 로 한 번에 바꿔서 도는 중인 프로그램과 안 부딪힘). 바꿨으면 WARP_NEW=1. 받기·해시가 틀리면 예전 판을 그대로 쓰고,
# 예전 판도 없을 때만 실패. wgcf 는 버전 명령이 없어서 .wgcf_version 에 적어 둔다.
warp_fetch() {
    local dir=$1 tmp
    WARP_NEW=0
    if ! "$dir/wireproxy" --version 2>/dev/null | grep -qF "version $WIREPROXY_VER"; then
        tmp=$(mktemp -d "$dir/.dl.XXXXXX")
        if curl -fsSL --max-time 120 -o "$tmp/wp.tgz" "$WIREPROXY_URL" \
            && printf '%s  %s\n' "$WIREPROXY_SHA" "$tmp/wp.tgz" | sha256sum -c --quiet - >/dev/null 2>&1 \
            && tar xzf "$tmp/wp.tgz" -C "$tmp" wireproxy; then
            chmod 755 "$tmp/wireproxy" && mv -f "$tmp/wireproxy" "$dir/wireproxy" && WARP_NEW=1
            log "warp: $dir wireproxy $WIREPROXY_VER 로 바꿈"
        elif [ -x "$dir/wireproxy" ]; then
            log "warp: $dir wireproxy $WIREPROXY_VER 받기·해시 실패 → 깔린 판으로 계속"
        else
            rm -rf "$tmp"; return 1
        fi
        rm -rf "$tmp"
    fi
    if [ "$(cat "$dir/.wgcf_version" 2>/dev/null)" != "$WGCF_VER" ]; then
        tmp=$(mktemp -d "$dir/.dl.XXXXXX")
        if curl -fsSL --max-time 120 -o "$tmp/wgcf" "$WGCF_URL" \
            && printf '%s  %s\n' "$WGCF_SHA" "$tmp/wgcf" | sha256sum -c --quiet - >/dev/null 2>&1; then
            chmod 755 "$tmp/wgcf" && mv -f "$tmp/wgcf" "$dir/wgcf" && echo "$WGCF_VER" > "$dir/.wgcf_version"
            log "warp: $dir wgcf $WGCF_VER 로 바꿈"
        elif [ -x "$dir/wgcf" ]; then
            log "warp: $dir wgcf $WGCF_VER 받기·해시 실패 → 깔린 판으로 계속"
        else
            rm -rf "$tmp"; return 2
        fi
        rm -rf "$tmp"
    fi
    return 0
}

warp_one() {   # warp_one <유닛 이름> <폴더> <포트>
    local unit=$1 dir=$2 port=$3 rc=0
    [ -f "$APP_DIR/deploy/$unit.service" ] || return 1
    mkdir -p "$dir" && chmod 755 "$dir"
    warp_fetch "$dir" || rc=$?
    case $rc in
        1) log "warp: $unit wireproxy 받기 실패 (노래는 다른 길·예전 방식)"; WARP_ST="$WARP_ST $unit=fail_wireproxy"; return 1 ;;
        2) log "warp: $unit wgcf 받기 실패"; WARP_ST="$WARP_ST $unit=fail_wgcf"; return 1 ;;
    esac
    if [ ! -s "$dir/wgcf-profile.conf" ]; then
        (cd "$dir" && { [ -s wgcf-account.toml ] || ./wgcf register --accept-tos >/dev/null 2>&1; } && ./wgcf generate >/dev/null 2>&1) \
            || { log "warp: $unit WARP 등록 실패"; WARP_ST="$WARP_ST $unit=fail_register"; return 1; }
    fi
    printf 'WGConfig = %s/wgcf-profile.conf\n\n[Socks5]\nBindAddress = 127.0.0.1:%s\n' "$dir" "$port" > "$dir/wireproxy.conf"
    chown -R "$RUN_AS:" "$dir"; chmod 600 "$dir"/wgcf-*.* 2>/dev/null || true
    if ! cmp -s "$APP_DIR/deploy/$unit.service" "$UNIT_DIR/$unit.service"; then
        cp "$APP_DIR/deploy/$unit.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload
    fi
    $SYSTEMCTL is-enabled -q "$unit" 2>/dev/null || $SYSTEMCTL enable -q "$unit"
    # 새 판으로 바꿨으면 다시 켠다 (몇 초 끊김 — 배포는 노래 중엔 미뤄지고, 노래 받기는 다른 길로 다시 해 봄).
    if [ "$WARP_NEW" = 1 ]; then $SYSTEMCTL restart "$unit"
    else $SYSTEMCTL is-active -q "$unit" 2>/dev/null || $SYSTEMCTL restart "$unit"; fi
    sleep 3
    local trace
    trace=$(curl -s --max-time 15 -x "socks5h://127.0.0.1:$port" https://www.cloudflare.com/cdn-cgi/trace 2>/dev/null || true)
    if printf '%s' "$trace" | grep -q '^warp=on'; then
        WARP_ST="$WARP_ST $unit=ok($(printf '%s' "$trace" | sed -n 's/^ip=//p' | head -n1 || true))"
    else
        log "warp: $unit 길이 안 열림 (노래는 다른 길·예전 방식으로 계속)"; WARP_ST="$WARP_ST $unit=fail_연결"
        return 1
    fi
}
warp_setup() {
    [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-warp.service" ] || return 0
    WARP_ST=""
    local ok=0
    warp_one sodam-warp "$WARP_DIR" 40000 && ok=1
    warp_one sodam-warp2 "${WARP_DIR}2" 40001 && ok=1
    if [ "$ok" = 1 ]; then report warp_setup.status "warp_ok$WARP_ST"; else report warp_setup.status "warp_fail$WARP_ST"; fi
}

mediatools_setup() {
    # 🎬 뮤비(py-tgcalls)는 시스템 ffmpeg/ffprobe + PATH 의 yt-dlp 가 필요 (음악용 imageio-ffmpeg 와 별개 — 없으면 뮤비가
    # FFmpegError/'--proxy not installed' 로 실패했음, 2026-11-20). apt·심볼릭 둘 다 idempotent.
    [ -n "$RUN_AS" ] || return 0
    if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
        log "mediatools: ffmpeg 설치"; apt-get install -y ffmpeg >/dev/null 2>&1 || log "mediatools: ffmpeg 설치 실패 (set -e 중단 방지 — 다음 타이머 재시도)"
    fi
    [ -x "$APP_DIR/.venv/bin/yt-dlp" ] && ln -sf "$APP_DIR/.venv/bin/yt-dlp" /usr/local/bin/yt-dlp
    if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1 && command -v yt-dlp >/dev/null 2>&1; then
        report mediatools_setup.status "mediatools_ok"
    else
        report mediatools_setup.status "mediatools_fail ffmpeg·ffprobe·yt-dlp 중 없음"
    fi
}

chromium_setup() {
    # 🎨 이모지 v3 렌더 (sodam/cssfx.py) — node + playwright + chromium. 브라우저는 공유 경로(.pw-browsers)에 설치하고
    # sodam 이 읽게 chown. 없으면 cssfx 는 폴백(stylefx) → 품질만 저하, 본체 정상. 무거워(~400MB) 한 번만·idempotent.
    [ -n "$RUN_AS" ] || return 0
    PWDIR="$APP_DIR/.pw-browsers"
    # ⚠️ Playwright 는 Node 20+ 필요 (우분투 apt 기본은 v18 → 'requires Node.js 20' 로 브라우저 다운로드 거부, 2026-12-10 실측).
    NODE_MAJOR="$(node -v 2>/dev/null | sed 's/v\([0-9]*\).*/\1/')"
    if [ -z "$NODE_MAJOR" ] || [ "$NODE_MAJOR" -lt 20 ]; then
        log "chromium: Node 20 설치 (NodeSource, 현재 '${NODE_MAJOR:-없음}')"
        curl -fsSL https://deb.nodesource.com/setup_20.x | bash - >/dev/null 2>&1 || log "chromium: nodesource 저장소 실패 (다음 타이머 재시도)"
        apt-get install -y nodejs >/dev/null 2>&1 || log "chromium: node20 설치 실패 (다음 타이머 재시도)"
    fi
    if command -v node >/dev/null 2>&1 && [ ! -d "$APP_DIR/node_modules/playwright" ]; then
        log "chromium: playwright(npm) 설치"; (cd "$APP_DIR" && npm install playwright >/dev/null 2>&1) || log "chromium: playwright npm 실패 (다음 타이머 재시도)"
        chown -R "$RUN_AS:" "$APP_DIR/node_modules" "$APP_DIR/package.json" "$APP_DIR/package-lock.json" 2>/dev/null || true
    fi
    if [ -d "$APP_DIR/node_modules/playwright" ] && [ ! -d "$PWDIR" ]; then
        log "chromium: 브라우저 내려받기 (한 번, ~400MB)"
        # 에러를 로그 파일로 남겨 진단 가능하게 (예전엔 /dev/null 로 숨겨 'Node 20 필요' 를 못 봤음)
        (cd "$APP_DIR" && PLAYWRIGHT_BROWSERS_PATH="$PWDIR" npx --yes playwright install --with-deps chromium) \
            > "$APP_DIR/data/chromium_install.log" 2>&1 || log "chromium: 브라우저 설치 실패 (data/chromium_install.log 확인·다음 타이머 재시도)"
        chown -R "$RUN_AS:" "$PWDIR" 2>/dev/null || true
    fi
    if command -v node >/dev/null 2>&1 && [ -d "$APP_DIR/node_modules/playwright" ] && [ -d "$PWDIR" ]; then
        report chromium_setup.status "chromium_ok"
    else
        report chromium_setup.status "chromium_fail node·playwright·브라우저 중 없음"
    fi
}

redis_setup() {
    # 🔴 레디스 (교차프로세스 동기화, sodam/redis_sync.py). 기본 설정이 127.0.0.1·::1 만 바인딩 + protected-mode
    # → 외부 노출 없음(ufw 도 6379 막음). apt·enable·start 전부 idempotent. 없거나 죽어도 본체는 정상(동기화만 꺼짐).
    [ -n "$RUN_AS" ] || return 0
    if ! command -v redis-server >/dev/null 2>&1; then
        log "redis: 설치"; apt-get install -y redis-server >/dev/null 2>&1 \
            || { log "redis: 설치 실패 (동기화 꺼진 채 본체 정상 — set -e 중단 방지, 다음 타이머 재시도)"; report redis_setup.status "redis_fail apt"; return 0; }
    fi
    $SYSTEMCTL enable -q redis-server >/dev/null 2>&1 || true
    $SYSTEMCTL start redis-server >/dev/null 2>&1 || true
    if redis-cli ping 2>/dev/null | grep -q PONG; then
        report redis_setup.status "redis_ok"
    else
        report redis_setup.status "redis_fail ping"
    fi
}

sshws_setup() {
    [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-sshws.service" ] && [ -f "$APP_DIR/deploy/claude_ssh.pub" ] || return 0
    local pub line mark_b="# >>> sodam-sshws" mark_e="# <<< sodam-sshws" tmp
    pub=$(head -n1 "$APP_DIR/deploy/claude_ssh.pub")
    case "$pub" in ssh-ed25519\ *) ;; *) log "sshws: 공개키 모양이 이상함 → 건너뜀"; report sshws_setup.status "sshws_fail 공개키"; return 0;; esac
    # 1) sshd: 다리(127.0.0.1)로 온 접속은 키만 + root 는 키로만 (맨 끝 Match 블록, 표시 사이만 바꿈 · sshd -t 통과해야 적용)
    if [ -f "$SSHD_CONF" ]; then
        tmp=$(mktemp)
        awk -v b="$mark_b" -v e="$mark_e" '$0==b{skip=1;next} $0==e{skip=0;next} !skip' "$SSHD_CONF" > "$tmp"
        printf '%s\nMatch Address 127.0.0.1,::1\n\tPasswordAuthentication no\n\tKbdInteractiveAuthentication no\n\tPermitRootLogin prohibit-password\n%s\n' \
            "$mark_b" "$mark_e" >> "$tmp"
        if ! cmp -s "$tmp" "$SSHD_CONF"; then
            if sshd -t -f "$tmp" 2>/dev/null; then
                cp "$SSHD_CONF" "$SSHD_CONF.sodam-bak" && cat "$tmp" > "$SSHD_CONF" \
                    && { $SYSTEMCTL reload ssh 2>/dev/null || $SYSTEMCTL reload sshd 2>/dev/null || true; } && log "sshws: sshd 다리 규칙 적용"
            else
                log "sshws: sshd -t 실패 → sshd 설정 안 바꿈, 다리도 안 켬"; report sshws_setup.status "sshws_fail sshd -t"; rm -f "$tmp"; return 0
            fi
        fi
        rm -f "$tmp"
    fi
    # 2) 클로드 키: from=127.0.0.1 (다리로만) · 포워딩 없음
    line="from=\"127.0.0.1,::1\",no-agent-forwarding,no-X11-forwarding,no-port-forwarding $pub"
    mkdir -p "$(dirname "$ROOT_KEYS")" && chmod 700 "$(dirname "$ROOT_KEYS")"
    touch "$ROOT_KEYS" && chmod 600 "$ROOT_KEYS"
    if ! grep -qF "$pub" "$ROOT_KEYS"; then echo "$line" >> "$ROOT_KEYS" && log "sshws: 클로드 키 등록 (127.0.0.1 전용)"; fi
    # 3) 다리 유닛
    if ! cmp -s "$APP_DIR/deploy/sodam-sshws.service" "$UNIT_DIR/sodam-sshws.service"; then
        cp "$APP_DIR/deploy/sodam-sshws.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload
    fi
    $SYSTEMCTL is-enabled -q sodam-sshws 2>/dev/null || $SYSTEMCTL enable -q sodam-sshws
    if $SYSTEMCTL restart sodam-sshws; then
        log "sshws: 다리 재시작"; report sshws_setup.status "sshws_ok"
    else
        log "sshws: 다리 시작 실패 (journalctl -u sodam-sshws)"; report sshws_setup.status "sshws_fail 시작 실패"
    fi
}

# 📡 패킷 블랙박스(sodam-netwatch): 텔레그램 음성 서버와 오가는 UDP 끊김 기록 (sodam/voice/netwatch.py). 실패해도 본체는 그대로.
netwatch_setup() {
    [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-netwatch.service" ] || return 0
    if ! cmp -s "$APP_DIR/deploy/sodam-netwatch.service" "$UNIT_DIR/sodam-netwatch.service"; then
        cp "$APP_DIR/deploy/sodam-netwatch.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload
    fi
    $SYSTEMCTL is-enabled -q sodam-netwatch 2>/dev/null || $SYSTEMCTL enable -q sodam-netwatch
    if $SYSTEMCTL restart sodam-netwatch; then
        log "netwatch: 블랙박스 재시작"; report netwatch_setup.status "netwatch_ok"
    else
        log "netwatch: 시작 실패 (journalctl -u sodam-netwatch)"; report netwatch_setup.status "netwatch_fail 시작 실패"
    fi
}

# 🧪 작업실(sodam-workshop): 격리 코드 실행 서버 (sodam/workshop/server.py). 실패해도 본체는 그대로.
# venv 는 --copies (진짜 실행 파일이어야 AppArmor 프로필이 붙음 → user namespace 허용). 패키지는 목록이 바뀔 때만.
WORKSHOP_DIR=${WORKSHOP_DIR:-/opt/sodam-sandbox}
APPARMOR_DIR=${APPARMOR_DIR:-/etc/apparmor.d}
workshop_check() {   # 작업실에 실제로 일을 시켜 봄: 계산·인터넷 막힘·봇 폴더 안 보임
    "$WORKSHOP_DIR/venv/bin/python3" -I - "$APP_DIR" <<'EOF'
import json, socket, sys
def ask(req):
    s = socket.socket(socket.AF_UNIX); s.settimeout(60); s.connect("/run/sodam-workshop/sock")
    s.sendall(json.dumps(req).encode() + b"\n"); data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(65536)
        if not chunk: break
        data += chunk
    return json.loads(data)
run = lambda code: ask({"op": "run", "session": "_check", "code": code, "files": {}, "limits": {}})
bad = []
r = run("print(6*7)")
if r.get("output", "").strip() != "42": bad.append("calc:" + r.get("status", "?"))
r = run("import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=3)\nprint('NET_OPEN')")
if "NET_OPEN" in r.get("output", ""): bad.append("net_open")
r = run(f"import os\nprint('APP_SEEN' if os.listdir({sys.argv[1]!r}) else 'APP_EMPTY')")
if "APP_SEEN" in r.get("output", ""): bad.append("app_dir_visible")
print("ok" if not bad else "fail " + ",".join(bad))
EOF
}
workshop_setup() {
    [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-workshop.service" ] && [ -f "$APP_DIR/sodam/workshop/server.py" ] || return 0
    local vpy="$WORKSHOP_DIR/venv/bin/python3" req="$APP_DIR/deploy/sandbox-requirements.txt" changed=0 res
    mkdir -p "$WORKSHOP_DIR" && chmod 755 "$WORKSHOP_DIR"
    if [ ! -x "$vpy" ] || [ -L "$vpy" ]; then
        log "workshop: venv 새로 (--copies)"
        rm -rf "$WORKSHOP_DIR/venv"
        python3 -m venv --copies "$WORKSHOP_DIR/venv" \
            || { log "workshop: venv 실패"; report workshop_setup.status "workshop_fail venv"; return 0; }
        rm -f "$WORKSHOP_DIR/requirements.installed"; changed=1
    fi
    if ! cmp -s "$req" "$WORKSHOP_DIR/requirements.installed"; then
        if "$vpy" -m pip install -q --disable-pip-version-check --no-cache-dir -r "$req"; then
            cp "$req" "$WORKSHOP_DIR/requirements.installed"; changed=1; log "workshop: 패키지 설치"
        else
            log "workshop: 패키지 설치 실패"; report workshop_setup.status "workshop_fail pip"; return 0
        fi
    fi
    if ! cmp -s "$APP_DIR/sodam/workshop/server.py" "$WORKSHOP_DIR/server.py"; then
        install -m 644 "$APP_DIR/sodam/workshop/server.py" "$WORKSHOP_DIR/server.py"; changed=1
    fi
    if [ -f "$APP_DIR/deploy/apparmor-sodam-workshop" ] && command -v apparmor_parser >/dev/null 2>&1; then
        if ! cmp -s "$APP_DIR/deploy/apparmor-sodam-workshop" "$APPARMOR_DIR/sodam-workshop"; then
            install -m 644 "$APP_DIR/deploy/apparmor-sodam-workshop" "$APPARMOR_DIR/sodam-workshop"; changed=1
        fi
        apparmor_parser -r "$APPARMOR_DIR/sodam-workshop" 2>/dev/null \
            || { log "workshop: AppArmor 프로필 적용 실패"; report workshop_setup.status "workshop_fail apparmor"; return 0; }
    fi
    if ! cmp -s "$APP_DIR/deploy/sodam-workshop.service" "$UNIT_DIR/sodam-workshop.service"; then
        cp "$APP_DIR/deploy/sodam-workshop.service" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload; changed=1
    fi
    $SYSTEMCTL is-enabled -q sodam-workshop 2>/dev/null || $SYSTEMCTL enable -q sodam-workshop
    if [ "$changed" -eq 1 ] || ! $SYSTEMCTL is-active -q sodam-workshop 2>/dev/null; then
        $SYSTEMCTL restart sodam-workshop || { log "workshop: 시작 실패 (journalctl -u sodam-workshop)"; report workshop_setup.status "workshop_fail 시작"; return 0; }
        sleep 3
    fi
    res=$(workshop_check 2>&1 | tail -n 1) || true   # 점검 실패로 갱신 스크립트가 멈추면 안 됨 (set -e·pipefail)
    log "workshop: 점검 $res"; report workshop_setup.status "workshop_$res"
}

# 🎨 ImageMagick: 글자 스타일 엔진(sodam/stickerforge/stylefx.py — 금·크롬·네온·불·유리…). 없으면 PIL 폴백이라 본체는 그대로.
imagemagick_setup() {
    [ -n "$RUN_AS" ] || return 0
    if command -v convert >/dev/null 2>&1 || command -v magick >/dev/null 2>&1; then
        report imagemagick_setup.status "im_ok"; return 0
    fi
    local apt=(env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 -y -q)
    if "${apt[@]}" install imagemagick >/dev/null 2>&1 || { "${apt[@]}" update >/dev/null 2>&1 && "${apt[@]}" install imagemagick >/dev/null 2>&1; }; then
        log "imagemagick: 설치"; report imagemagick_setup.status "im_ok"
    else
        log "imagemagick: 설치 실패 (PIL 폴백이라 본체는 정상)"; report imagemagick_setup.status "im_fail"
    fi
}

# 자동 갱신 유닛(시간 제한 등)이 바뀌었으면 설치 — 지금 도는 갱신은 옛 설정 그대로 끝나고 다음부터 적용
unit_setup() {
    [ -n "$RUN_AS" ] || return 0
    local u
    for u in sodam-autoupdate.service sodam-autoupdate.timer; do
        [ -f "$APP_DIR/deploy/$u" ] || continue
        cmp -s "$APP_DIR/deploy/$u" "$UNIT_DIR/$u" && continue
        cp "$APP_DIR/deploy/$u" "$UNIT_DIR/" && $SYSTEMCTL daemon-reload && log "unit: $u 갱신"
        if [ "$u" = sodam-autoupdate.timer ]; then $SYSTEMCTL restart "$u" || true; fi   # 새 간격 바로 (도는 중인 이 스크립트는 안 끊김)
    done
}

# 🏷 화이트라벨 클론봇 (sodam/clone.py, docs/WHITELABEL_DESIGN.md): 인스턴스 유닛 sodam@.service +
# 자동 켜기 데몬(sodam-clone-apply.path/.service)을 설치. 봇은 data/clones/*.env 만 쓰고, 이 데몬이 보고 켠다.
# 전부 실패해도 본체 배포는 안 깨지게 (|| true). 자동 켜기 전엔 반자동(ssh systemctl enable --now sodam@<slug>).
clone_setup() {
    [ -n "$RUN_AS" ] || return 0
    local changed=0 u
    for u in sodam@.service sodam-clone-apply.service sodam-clone-apply.path; do
        [ -f "$APP_DIR/deploy/$u" ] || continue
        cmp -s "$APP_DIR/deploy/$u" "$UNIT_DIR/$u" && continue
        cp "$APP_DIR/deploy/$u" "$UNIT_DIR/" && changed=1 && log "clone unit: $u 갱신"
    done
    [ -f "$APP_DIR/deploy/clone-apply.sh" ] && chmod +x "$APP_DIR/deploy/clone-apply.sh" || true
    # 클론 폴더는 봇 소유여야 함 (path 유닛 MakeDirectory 가 root 로 만들면 [✅ 만들기] 가 PermissionError)
    mkdir -p "$APP_DIR/data/clones" && chown "$RUN_AS:$RUN_AS" "$APP_DIR/data/clones" 2>/dev/null || true
    if [ "$changed" = 1 ]; then
        $SYSTEMCTL daemon-reload || true
        $SYSTEMCTL enable --now sodam-clone-apply.path 2>/dev/null || true
    fi
    # 이미 등록된 클론 .env 를 한 번 반영 (배포 때 가볍게 — 꺼진 클론 복구)
    [ -x "$APP_DIR/deploy/clone-apply.sh" ] && "$APP_DIR/deploy/clone-apply.sh" 2>/dev/null || true
}

# 🏷 본체가 새 버전으로 뜬 뒤, 켜져 있는 클론(sodam@<slug>)도 같은 코드로 다시 켬.
# 예전엔 본체만 재시작 → 클론은 옛 코드로 계속 돎 (2026-11-17, 클론 늘기 전에). 꺼 둔 클론은 안 건드림.
# 클론이 안 떠도 본체는 그대로 (되돌리지 않음) — data/clone.status 로 오너에게 알림.
clone_restart() {
    local ver=$1 f slug units="" since u bad=""
    for f in "$APP_DIR"/data/clones/*.env; do
        [ -f "$f" ] || continue
        slug=$(basename "$f" .env)
        $SYSTEMCTL is-active -q "sodam@$slug" 2>/dev/null && units="$units sodam@$slug"
    done
    [ -n "$units" ] || return 0
    since=$(date +%s)
    # shellcheck disable=SC2086
    $SYSTEMCTL restart $units || true
    for _ in $(seq "$START_WAIT"); do
        sleep 1
        bad=""
        for u in $units; do
            $JOURNALCTL -u "$u" --since "@$since" -o cat --no-pager 2>/dev/null \
                | grep -qF "시작! (버전 $ver" || bad="$bad $u"
        done
        [ -z "$bad" ] && break
    done
    if [ -n "$bad" ]; then
        log "!! 클론 새 버전 시작 확인 안 됨:$bad (본체는 그대로)"
        report clone.status "clone_fail $ver$bad"
    else
        log "클론 재시작 ok:$units"
        report clone.status "ok $ver$units"
    fi
}

# 재시작 후 서비스가 살아 있고 그 뒤 로그에 '시작! (버전 X' 가 뜨면 성공
restart_and_verify() {
    local ver=$1 since u ok
    since=$(date +%s)
    # shellcheck disable=SC2046
    $SYSTEMCTL restart $(units)
    for _ in $(seq "$START_WAIT"); do
        sleep 1
        ok=1
        for u in $(units); do
            $SYSTEMCTL is-active -q "$u" || { ok=0; break; }
            $JOURNALCTL -u "$u" --since "@$since" -o cat --no-pager 2>/dev/null \
                | grep -qF "시작! (버전 $ver" || { ok=0; break; }
        done
        [ "$ok" -eq 1 ] && return 0
    done
    return 1
}

BRANCH=${BRANCH:-$(g rev-parse --abbrev-ref HEAD)}
PREV=$(g rev-parse HEAD)
g fetch -q origin "$BRANCH"
NEW=$(g rev-parse FETCH_HEAD)
if [ "$PREV" = "$NEW" ] && [ "$FORCE" -eq 0 ]; then
    say "새 커밋 없음 ($(g rev-parse --short HEAD), $BRANCH)"
    # 지난번에 통화 중이라 미룬 음성 담당 재시작 → 이제 통화가 없으면 함 (있으면 또 미룸)
    if [ -f "$VOICE_PENDING" ]; then
        voice_setup
    fi
    # 아래 설치 재시도는 10분에 한 번만 (타이머는 2분마다 — 실패가 계속되면 2분마다 apt·재시작을 되풀이하지 않게)
    if [ -f "$RETRY_STAMP" ] && [ -z "$(find "$RETRY_STAMP" -mmin +9 2>/dev/null)" ]; then exit 0; fi
    touch "$RETRY_STAMP" 2>/dev/null || true
    # 점검 창구가 안 떠 있으면 다시 설치 시도 (apt 잠금 같은 일시 실패 회복)
    if [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-diag.service" ] && ! $SYSTEMCTL is-active -q sodam-diag 2>/dev/null; then
        diag_setup
    fi
    # SSH 다리가 안 떠 있으면 다시 설치 시도 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-sshws.service" ] && ! $SYSTEMCTL is-active -q sodam-sshws 2>/dev/null; then
        diag_setup
        sshws_setup
    fi
    # 노래 우회 길이 안 떠 있으면 다시 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-warp.service" ] \
        && { ! $SYSTEMCTL is-active -q sodam-warp 2>/dev/null || { [ -f "$APP_DIR/deploy/sodam-warp2.service" ] && ! $SYSTEMCTL is-active -q sodam-warp2 2>/dev/null; }; }; then
        warp_setup
    fi
    # 패킷 블랙박스가 안 떠 있으면 다시 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-netwatch.service" ] && ! $SYSTEMCTL is-active -q sodam-netwatch 2>/dev/null; then
        netwatch_setup
    fi
    # 작업실이 안 떠 있거나 마지막 점검이 실패면 다시 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && [ -f "$APP_DIR/deploy/sodam-workshop.service" ] \
        && { ! $SYSTEMCTL is-active -q sodam-workshop 2>/dev/null || ! grep -q ' workshop_ok' "$APP_DIR/data/workshop_setup.status" 2>/dev/null; }; then
        workshop_setup
    fi
    # ImageMagick 이 없으면 다시 설치 시도 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && ! command -v convert >/dev/null 2>&1 && ! command -v magick >/dev/null 2>&1; then
        imagemagick_setup
    fi
    # 뮤비용 ffmpeg/ffprobe/yt-dlp 가 없으면 다시 설치 시도 (apt 일시 실패 회복 — Codex 지적 2026-11-22)
    if [ -n "$RUN_AS" ] && { ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1 || ! command -v yt-dlp >/dev/null 2>&1; }; then
        mediatools_setup
    fi
    # 🔴 레디스가 없거나 죽어있으면 다시 설치/시작 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && { ! command -v redis-server >/dev/null 2>&1 || ! redis-cli ping 2>/dev/null | grep -q PONG; }; then
        redis_setup
    fi
    # 🎨 이모지 v3 렌더용 chromium 이 아직 안 깔렸으면 재시도 (첫 설치는 새 update.sh 가 도는 다음 타이머부터)
    if [ -n "$RUN_AS" ] && ! grep -q ' chromium_ok' "$APP_DIR/data/chromium_setup.status" 2>/dev/null; then
        chromium_setup
    fi
    exit 0
fi
if ! g merge-base --is-ancestor "$PREV" "$NEW"; then
    log "!! origin/$BRANCH 가 지금 커밋에서 이어지지 않음 (강제 푸시?) → 중단. 확인 후 수동: git -C $APP_DIR reset --hard $NEW"
    exit 1
fi
log "$(g rev-parse --short "$PREV") → $(g rev-parse --short "$NEW") ($BRANCH)"

# 설명 글만 바뀐 커밋(docs/·.claude/·.github/·맨 위 *.md — sodam/guide 는 코드라 아님)은 시험(약 20분)을 건너뜀
ONLY_DOCS=0
CHANGED=$(g diff --name-only "$PREV" "$NEW" || true)
if [ -n "$CHANGED" ] && ! printf '%s\n' "$CHANGED" | grep -qvE '^(docs/|\.claude/|\.github/)|^[^/]+\.md$'; then
    ONLY_DOCS=1
fi

# 0) 음성 통화 중이면 무거운 테스트(약 10분·1.5코어)를 다음 타이머(2분 뒤 다시 확인)로 — 통화 소리가 끊기지 않게 (최대 60분, --force 는 바로)
if [ "$ONLY_DOCS" -eq 0 ] && postpone_for_call; then
    log "voice: 통화 중 → 테스트·재시작을 다음 타이머로 미룸 (바로 하려면 sodam-update --force)"
    exit 0
fi

# 1) 새 코드를 임시 폴더에 풀어 테스트 (실제 폴더·data·.env 는 안 건드림, 네트워크·AI 호출 없음)
TMP=$(mktemp -d "${TMPDIR:-/var/tmp}/sodam-test.XXXXXX")
trap 'rm -rf "$TMP"' EXIT
g archive "$NEW" | tar -x -C "$TMP"
# 패키지 설치는 requirements.txt 가 지난 설치 성공 때와 다를 때만 (매번 pip 확인 ~수십 초). 실패하면 표시를 지워 다음에 다시
REQ_SUM=$(sha256sum "$TMP/requirements.txt" | cut -d' ' -f1)
if [ "$(cat "$REQ_STAMP" 2>/dev/null)" != "$REQ_SUM" ]; then
    rm -f "$REQ_STAMP"
    "$PY" -m pip install -q --disable-pip-version-check -r "$TMP/requirements.txt"
    echo "$REQ_SUM" > "$REQ_STAMP" 2>/dev/null || true
fi
as_user=()
if [ -n "$RUN_AS" ]; then chown -R "$RUN_AS:" "$TMP"; as_user=(runuser -u "$RUN_AS" --); fi
if [ "$ONLY_DOCS" -eq 1 ]; then
    log "설명 글만 바뀜 → 시험 건너뜀"
else
log "tests…"
# 시험(약 20분) 도중 노래가 시작되면 시험 힘을 확 낮춤 — 노래 조각이 제때 못 나가 0.01초씩 끊기던 것 (2026-10-09 실제 신고)
MUSIC_TEST_QUOTA=${MUSIC_TEST_QUOTA:-60%}   # 30% 는 스티커 그리기 시험이 시간 초과로 실패 (2026-10-09)
AU_QUOTA=$(sed -n 's/^CPUQuota=//p' "$UNIT_DIR/sodam-autoupdate.service" 2>/dev/null | tail -1 || true)
throttle_watch() {
    local slow=0
    while sleep "${THROTTLE_EVERY:-20}"; do
        if voice_busy music; then
            [ "$slow" -eq 1 ] || { $SYSTEMCTL set-property --runtime sodam-autoupdate.service "CPUQuota=$MUSIC_TEST_QUOTA" >/dev/null 2>&1 \
                && log "노래 나오는 중 → 시험 힘 $MUSIC_TEST_QUOTA 로 낮춤"; slow=1; }
        elif [ "$slow" -eq 1 ]; then
            $SYSTEMCTL set-property --runtime sodam-autoupdate.service "CPUQuota=${AU_QUOTA:-150%}" >/dev/null 2>&1; slow=0
        fi
    done
}
voice_busy music || $SYSTEMCTL set-property --runtime sodam-autoupdate.service "CPUQuota=${AU_QUOTA:-150%}" >/dev/null 2>&1 || true   # 지난번 낮춘 게 남지 않게
throttle_watch & THROTTLE_PID=$!
tests_rc=0
(cd "$TMP" && "${as_user[@]}" env HOME="$TMP" TMPDIR="$TMP" STICKER_FFMPEG_TIMEOUT=600 "$PY" tests/run_all.py --jobs 2 > "$TMP/tests.log" 2>&1) || tests_rc=$?
kill "$THROTTLE_PID" 2>/dev/null || true
wait "$THROTTLE_PID" 2>/dev/null || true
$SYSTEMCTL set-property --runtime sodam-autoupdate.service "CPUQuota=${AU_QUOTA:-150%}" >/dev/null 2>&1 || true
if [ "$tests_rc" -ne 0 ]; then
    { grep -B1 -A15 -E '^FAIL' "$TMP/tests.log" | head -80; } || true   # 어떤 테스트가 왜 (끝 40줄엔 안 남는 경우가 많았음)
    tail -n 40 "$TMP/tests.log"
    report update.status "tests_failed $(g rev-parse --short "$NEW"): $(grep -E '^FAIL' "$TMP/tests.log" | head -5 | tr '\n' ' ')"
    log "!! 테스트 실패 → 적용 안 함. 봇은 이전 코드($(g rev-parse --short "$PREV"))로 계속 돔"
    exit 1
fi
log "tests ok ($(sed -n 's/^느린 모듈: //p' "$TMP/tests.log" | tail -1 || true))"
fi

# 2) 적용 + 재시작 + 시작 확인
# 손으로 급히 넣은 파일이 있으면 merge --ff-only 가 아무 말 없이 멈춰(set -e) 시험 통과한 버전이 안 들어갔음 (2026-10-09 dae7a10)
# → 시험한 그 커밋으로 정확히 맞춤 (data·.env 는 git 이 안 다루는 파일이라 그대로)
DIRTY=$(g status --porcelain --untracked-files=no | head -5 | tr '\n' ' ' || true)
[ -z "$DIRTY" ] || log "손으로 바꾼 파일을 시험한 버전으로 덮음: $DIRTY"
g reset -q --hard "$NEW"
VER=$(g rev-parse --short HEAD)
echo "$VER" > "$APP_DIR/VERSION"
if restart_and_verify "$VER"; then
    log "ok: 버전 $VER 실행 중"
    report update.status "ok $VER"
    clone_restart "$VER"
    voice_setup
    diag_setup
    sshws_setup
    warp_setup
    mediatools_setup
    netwatch_setup
    imagemagick_setup
    redis_setup
    chromium_setup
    workshop_setup
    unit_setup
    clone_setup
    exit 0
fi

# 3) 시작 실패 → 되돌리기
log "!! 버전 $VER 시작 확인 실패 → 이전 커밋으로 되돌림"
$JOURNALCTL -u sodam -n 30 -o cat --no-pager 2>/dev/null || true
g reset -q --hard "$PREV"
rm -f "$REQ_STAMP"   # 되돌린 코드의 requirements 로 다시 설치 → 다음 배포는 새로 확인
"$PY" -m pip install -q --disable-pip-version-check -r "$APP_DIR/requirements.txt" || true
VER=$(g rev-parse --short HEAD)
echo "$VER" > "$APP_DIR/VERSION"
if restart_and_verify "$VER"; then
    report update.status "rollback $VER (새 버전 시작 확인 실패 → 되돌림)"
    log "되돌림 완료: 버전 $VER 실행 중 (실패한 커밋은 GitHub 에서 고친 뒤 다시 sodam-update)"
else
    log "!! 되돌린 버전도 시작 확인 실패 — journalctl -u sodam -n 100 확인 필요"
fi
exit 1
