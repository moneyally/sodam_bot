// 소담 이모지 v3 — 효과 애니 프레임 렌더 (sodam/cssfx.py render_anim). 인자: <spec.json> <fonts_dir> <outdir>
// 레이어/스타일은 layers.js 공용(chrome/glass/holo). 효과는 매 프레임 #t·#shine·#box 를 손봄(loop 되는 연속효과):
//   shine·shimmer(크롬 전용, #shine 필요)·pulse(글로우 숨쉬기)·blur(흐림↔선명)·flicker(네온 깜빡)·flow(색 흐름/무지개)·rock(3D 흔들)·none
// 새 효과 = EFFECT 분기 한 줄. spec.frames 기본 24.
const {chromium} = require('playwright');
const fs = require('fs');
const path = require('path');
const L = require(path.join(__dirname, 'layers.js'));

const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fontsDir = process.argv[3];
const outdir = process.argv[4];
const N = Math.max(2, Math.min(48, spec.frames || 24));
let effect = spec.effect || 'shine';
const built = L.buildLayers(spec);
if ((effect === 'shine' || effect === 'shimmer') && !built.hasShine) effect = 'flow';  // 글래스/홀로엔 #shine 없음 → 색 흐름으로
const html = L.pageHtml(spec, fontsDir, built);

(async () => {
  const b = await chromium.launch({args: ['--no-sandbox']});
  const p = await (await b.newContext({deviceScaleFactor: spec.scale || 2})).newPage();
  await p.setContent(html, {waitUntil: 'load'});
  await p.waitForTimeout(150);
  const box = await p.$('#box');
  for (let i = 0; i < N; i++) {
    const ph = i / N;  // 0~1 루프
    await p.evaluate(({ph, effect, BASE}) => {
      const sh = document.getElementById('shine');
      const t = document.getElementById('t');
      const bx = document.getElementById('box');
      const TAU = 2 * Math.PI;
      t.style.filter = BASE; t.style.opacity = '1'; bx.style.transform = ''; if (sh) sh.style.opacity = '0';
      if (effect === 'shine' && sh) { sh.style.opacity = '1'; sh.style.backgroundPositionX = (100 - ph * 280) + '%'; }
      else if (effect === 'shimmer' && sh) { sh.style.opacity = '1'; sh.style.backgroundPositionX = (100 - ph * 560) + '%'; }
      else if (effect === 'pulse') { const g = 6 + 18 * (0.5 - 0.5 * Math.cos(ph * TAU)); t.style.filter = BASE + ` drop-shadow(0 0 ${g}px rgba(255,235,160,.85))`; }
      else if (effect === 'blur') { const bl = 7 * (0.5 - 0.5 * Math.cos(ph * TAU)); t.style.filter = `blur(${bl}px) ` + BASE; }
      else if (effect === 'flicker') { const f = (Math.sin(ph*TAU*6)+Math.sin(ph*TAU*11)+Math.sin(ph*TAU*17)); const on = f > -0.4 ? 1 : 0.4; const g = 4 + 20*on; t.style.filter = BASE + ` drop-shadow(0 0 ${g}px rgba(140,220,255,${0.5+0.4*on}))`; t.style.opacity = (0.72+0.28*on).toString(); }
      else if (effect === 'flow') { t.style.filter = BASE + ` hue-rotate(${Math.round(ph*360)}deg) saturate(1.25)`; }
      else if (effect === 'rock') { bx.style.transform = `rotateY(${Math.sin(ph*TAU)*11}deg) rotateX(${Math.cos(ph*TAU)*3}deg)`; }
    }, {ph, effect, BASE: built.baseFilter});
    await box.screenshot({path: path.join(outdir, 'a_' + String(i).padStart(3, '0') + '.png'), omitBackground: !spec.bg});
  }
  await b.close();
})().catch(e => {console.error(e); process.exit(1);});
