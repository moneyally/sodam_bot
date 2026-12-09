// 소담 이모지 v3 — 효과 애니메이션 프레임 렌더 (sodam/cssfx.py render_anim 가 호출)
// 인자: <spec.json> <fonts_dir> <outdir>  → outdir/a_000.png … (프레임)
// spec.effect: shine(빛흐름) · pulse(글로우 숨쉬기) · blur(흐림→선명) · none. spec.frames 기본 24.
const {chromium} = require('playwright');
const fs = require('fs');
const path = require('path');

const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fontsDir = process.argv[3];
const outdir = process.argv[4];
const N = Math.max(2, Math.min(48, spec.frames || 24));
const effect = spec.effect || 'shine';

let faces = '';
const fam = spec.font || 'BlackHanSans';
for (const f of fs.readdirSync(fontsDir)) {
  if (!f.toLowerCase().endsWith('.ttf')) continue;
  const stem = f.replace(/\.ttf$/i, '');
  const b64 = fs.readFileSync(path.join(fontsDir, f)).toString('base64');
  faces += `@font-face{font-family:"${stem}";src:url(data:font/ttf;base64,${b64});}\n`;
}
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
const grad = Array.isArray(spec.grad) ? spec.grad.join(',') : spec.grad;
const depth = spec.depth || 8;
const dcol = spec.depthColor || '#5a0000';
let backs = '';
for (let i = depth; i >= 1; i--) backs += `<span class="g back" style="transform:translateY(${i}px);-webkit-text-fill-color:${dcol};color:${dcol};">${esc(spec.text)}</span>`;

// #shine = 위에서 흐르는 밝은 빛 띠 (effect=shine 일 때만 보임)
const html = `<!doctype html><html><head><meta charset="utf-8"><style>
${faces}
html,body{margin:0;background:transparent;}
#box{position:relative;display:inline-block;padding:${spec.pad || '50px 64px'};}
.g{font-family:"${fam}";font-size:${spec.size || 220}px;line-height:1;letter-spacing:${spec.ls || '-2px'};white-space:nowrap;}
.back{position:absolute;left:${spec.padL || 64}px;top:${spec.padT || 50}px;z-index:1;}
#t{position:relative;z-index:2;background:linear-gradient(${spec.angle || '178deg'},${grad});
 -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
 paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '3px #2a0505'};
 filter:drop-shadow(0 ${depth + 2}px 7px rgba(0,0,0,.55)) drop-shadow(0 0 ${spec.glow || 11}px ${spec.glowColor || 'rgba(255,60,60,.5)'});}
#shine{position:absolute;left:${spec.padL || 64}px;top:${spec.padT || 50}px;z-index:3;
 background:linear-gradient(105deg,rgba(255,255,255,0) 38%,rgba(255,255,255,.95) 50%,rgba(255,255,255,0) 62%);
 background-size:280% 100%;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;opacity:${effect==='shine'?1:0};}
</style></head><body><div id="box">${backs}<span id="t" class="g">${esc(spec.text)}</span><span id="shine" class="g">${esc(spec.text)}</span></div></body></html>`;

(async () => {
  const b = await chromium.launch({args: ['--no-sandbox']});
  const p = await (await b.newContext({deviceScaleFactor: spec.scale || 2})).newPage();
  await p.setContent(html, {waitUntil: 'load'});
  await p.waitForTimeout(150);
  const box = await p.$('#box');
  for (let i = 0; i < N; i++) {
    const ph = i / N;                    // 0~1 루프 위상
    await p.evaluate(({ph, effect}) => {
      const sh = document.getElementById('shine');
      const t = document.getElementById('t');
      if (effect === 'shine') { sh.style.backgroundPositionX = (100 - ph * 280) + '%'; }
      else if (effect === 'pulse') {       // 글로우 세기 숨쉬기
        const g = 6 + 16 * (0.5 - 0.5 * Math.cos(ph * 2 * Math.PI));
        t.style.filter = `drop-shadow(0 10px 7px rgba(0,0,0,.55)) drop-shadow(0 0 ${g}px rgba(255,210,90,.8))`;
      } else if (effect === 'blur') {      // 흐림→선명→흐림
        const bl = 8 * (0.5 - 0.5 * Math.cos(ph * 2 * Math.PI));
        t.style.filter = `blur(${bl}px) drop-shadow(0 10px 7px rgba(0,0,0,.5))`;
      }
    }, {ph, effect});
    await box.screenshot({path: path.join(outdir, 'a_' + String(i).padStart(3, '0') + '.png'), omitBackground: true});
  }
  await b.close();
})().catch(e => {console.error(e); process.exit(1);});
