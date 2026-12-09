# 소담 이모지 v3 — 설계서 (DGPT 넘기, 프레임워크, 최고 퀄리티)

2026-12-09 오너 요청: "디지피티처럼 프레임워크로 질문카드 받고, 그보다 한 단계 업그레이드된 소담 이모지 v3 를 최고 퀄리티로 재설계+제작."

## 0. 왜 v3 (현 v2 의 한계)
- v2 `make_emoji`/stylefx = 고정 5스타일(gold·chrome·fire·neon·glass), PIL/IM 평면 그라데이션 → **DGPT 의 3D 크롬·입체 금속 못 냄**, 디자인 다양성 부족(하드코딩).
- DGPT 분석(영상·스샷 실측): **주문서(상호/한줄/내용×4/문의) + 번호 템플릿 카탈로그(이모지 11쪽×6 ≈ 66, 전광판 8) + 글자 끼우기 + 애니메이션**. AI 매번 생성 아님 — 미리 만든 **템플릿(배경에셋+글자스타일) + 폰트 글자**.
- 핵심 깨달음: **라이브러리 바꿔야 함** = PIL/IM 원시 그리기 → **HTML/CSS + Chromium 렌더** (그라데이션·3D·베벨·글로우·웹폰트가 CSS 에선 기본). **한글은 폰트라 완벽**(AI 는 한글 깨뜨림).

## 1. 렌더 엔진 = CSS + Chromium (✅ 프로토 검증됨)
`scratchpad/v3/render.js` 프로토로 **DGPT급 3D 크롬 한글** 확인 (red·gold·blue, 값만 바꿔 = 프레임워크). 핵심 CSS:
- **그라데이션 클립**: `background:linear-gradient(...)` + `-webkit-background-clip:text` + **`-webkit-text-fill-color:transparent`**(⚠️ `color:transparent` 아님 — 그래야 외곽선과 같이 그라데이션이 삶).
- **반사 띠**(크롬 광택): 그라데이션 중간에 `#ffffff` 밴드 (예 `…#ff4d4d 44%,#ffffff 50%,#ff2a2a 56%…`).
- **3D 입체**: text-shadow 스택은 그라데이션을 덮음 → **뒤 레이어 복제**(어두운 색 글자를 1~depth px 아래 z-index 1)로 몸체 + 앞 레이어(z 2) 크롬.
- **외곽선**: `paint-order:stroke fill` + `-webkit-text-stroke` (외곽선을 글자 뒤로).
- **글로우**: `filter:drop-shadow(글로우색)`.
- deviceScaleFactor 3 수퍼샘플 → 선명.

### 1-1. 부품(값) = 프레임워크
렌더 spec(JSON) = `{text, font, grad[], stroke, depth, depthColor, glow, glowColor, angle, bg, frame, layers[]}`. **스타일 하나 = 함수 아니라 값 세트.** 새 스타일 = 토큰 추가. 하드코딩 금지(오너 철학).

## 2. 배경·프레임·레이아웃 (DGPT 템플릿 구조)
- **배경 에셋 라이브러리**(퀄 핵심): 테마별(불·보케·네온·나뭇잎·스페이스·전기…) 배경 PNG 를 **미리** 둠(`data_files/bgs/`). 한 번 gpt-image·무료소스로 만들고 재사용 → 빠르고 일관. 매 요청 AI 아님.
- **프레임/판**: 둥근판·금테·캡슐·네온테 = CSS(box border/radius/gradient).
- **레이아웃**: 상호(큰 3D)·한줄(부제)·내용줄(아이콘+강조색)·하단 바(문의/코드) — CSS grid/flex. `*글자*`=강조색, `-`=줄 빼기, 16자 제한.
- **로고/사진**: 손님 사진 → 배경제거(keying) → 합성.

## 3. 출력 = 100×100 타일 (이음새 0 유지)
- **전체 배너를 큰 캔버스에 한 번 렌더 → 한 번만 축소 → 100×100 격자 crop** (banner.build_tiles 원칙 그대로). Chromium 스크린샷을 PIL 로 받아 슬라이스.
- 전광판 배너 = 여러 타일 한 줄(이모지 칸에서 이어 치면 배너). 단일 이모지 = 1타일.

## 4. 애니메이션 (DGPT "한글자씩 움직임")
- 커스텀 이모지는 **동영상(WebM VP9, 100×100, 64KB, ≤3s)** 가능 → emojipack 에 **format="video"** 추가 (현재 static 만).
- 글자별 모션(반짝 띠 흐르기·글로우 펄스·살짝 흔들): CSS 애니/키프레임 → Playwright 로 프레임 캡처 → stickerforge 로 WebM 인코딩. (stickerforge 애니 엔진 재활용)
- 정적(static WEBP) 우선 출시, 동영상은 다음 단계.

## 5. UX = 주문서 + 질문 카드 카탈로그
- **이모지**: 질문카드(v2 에 넣은 스타일 버튼)의 확장 — 번호 카탈로그(쪽 넘김) + "번호 + 글씨" → 미리보기. "막 못 만들게"(자유입력 X, 칸 채우기).
- **전광판/광고지**: 주문서 양식(`상호/한줄/내용1~4/문의/코드` + `*강조*`·`-`·16자·끝에 버튼·사진) → 템플릿 번호 고름 → 미리보기 → (이용권) 최종.
- 요청자만·재시작OK(menu.lasting_token)·확인 카드.

## 6. 코드 배치 (확장규칙)
- `sodam/cssfx.py` — Chromium 렌더러(spec→PNG). node playwright 서브프로세스 또는 python playwright. **한 번에 하나(_LOCK)**, 타임아웃, 실패 시 stylefx 폴백.
- `sodam/stickerforge/banner.py` — 렌더러를 cssfx 로(IM/PIL 폴백 유지), 슬라이스 그대로.
- `sodam/emojipack.py` — video 포맷 지원.
- `sodam/panels/emojiv3.py` — 주문서 파서·카탈로그 UX·AI 도구.
- `sodam/data_files/bgs/`, `templates.py` — 배경 에셋 + 템플릿 값.

## 7. 인프라 — ⚠️ VPS 에 Chromium 필요
- sodam 런타임은 Hetzner VPS(4코어·8GB, 음악/음성도 돎). **headless Chromium + node playwright 설치**(update.sh `chromium_setup`, ~400MB). 렌더는 launch-per-render·직렬(_LOCK)·렌더 후 close → 메모리 스파이크 관리.
- 로컬 컨테이너엔 이미 있음(`/opt/pw-browsers`). **VPS 설치가 전제** — 안 깔리면 cssfx 는 폴백(stylefx), 품질 저하.
- 결정 필요: Chromium 의존성 추가 OK? (품질 ↔ 무게 트레이드오프)

## 8. 단계 (phasing)
1. ✅ **렌더 엔진 프로토** (3D 크롬 검증) — scratchpad/v3
2. `sodam/cssfx.py` 모듈 + 폰트/스타일 토큰 + 테스트(렌더 결과 비-빈·크기·광택)
3. 배경 에셋 몇 개 + 템플릿 값 5~10개(레드크롬·골드·블루·네온판·캡슐·커피·스페이스…)
4. 100×100 슬라이스 연결(banner) + emojipack 올리기
5. 주문서 파서 + 번호 카탈로그 UX + 질문카드
6. 동영상 이모지(애니) + emojipack video
7. VPS chromium_setup + 배포

## 9. 안 하는 것 / 함정
- AI 로 한글 텍스트 생성 X (깨짐) — 글자는 항상 폰트.
- 매 요청 AI 생성 X — 배경은 에셋 재사용(DGPT 방식).
- `color:transparent` 쓰면 그라데이션 안 뜸 → `-webkit-text-fill-color:transparent`.
- text-shadow 로 3D 하면 그라데이션 덮임 → 뒤 레이어 복제.
- 타일 따로 그리면 이음새 → 전체 한 번 렌더 후 슬라이스.
