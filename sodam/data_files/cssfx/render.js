// 소담 이모지 v3 — CSS/Chromium 텍스트 배너 렌더 (sodam/cssfx.py render_spec 가 호출)
// 인자: <spec.json> <fonts_dir> <out.png>
// spec: {text, font, grad, stroke, depth, depthColor, glow, glowColor, angle, bg, size, ls}
// 비결(설계서): -webkit-text-fill-color:transparent + 반사띠 그라데이션 + 뒤레이어 입체 + paint-order:stroke fill.
const {chromium} = require('playwright');
const fs = require('fs');
const path = require('path');

const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fontsDir = process.argv[3];
const out = process.argv[4];

// 폰트 폴더의 .ttf 를 전부 @font-face 로 (family = 파일명)
let faces = '';
let fam = spec.font || 'BlackHanSans';
for (const f of fs.readdirSync(fontsDir)) {
  if (!f.toLowerCase().endsWith('.ttf')) continue;
  const stem = f.replace(/\.ttf$/i, '');
  const b64 = fs.readFileSync(path.join(fontsDir, f)).toString('base64');
  faces += `@font-face{font-family:"${stem}";src:url(data:font/ttf;base64,${b64});}\n`;
}
const grad = Array.isArray(spec.grad) ? spec.grad.join(',') : spec.grad;
const depth = spec.depth || 8;
const dcol = spec.depthColor || '#5a0000';
let backs = '';
for (let i = depth; i >= 1; i--) {
  backs += `<span class="g back" style="transform:translateY(${i}px);-webkit-text-fill-color:${dcol};color:${dcol};">${escapeHtml(spec.text)}</span>`;
}
function escapeHtml(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
${faces}
html,body{margin:0;background:${spec.bg || 'transparent'};}
#box{position:relative;display:inline-block;padding:${spec.pad || '50px 64px'};}
.g{font-family:"${fam}";font-size:${spec.size || 240}px;line-height:1;letter-spacing:${spec.ls || '-2px'};white-space:nowrap;}
.back{position:absolute;left:${spec.padL || 64}px;top:${spec.padT || 50}px;z-index:1;}
#t{position:relative;z-index:2;
 background:linear-gradient(${spec.angle || '178deg'},${grad});
 -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
 paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '3px #2a0505'};
 filter:drop-shadow(0 ${depth + 2}px 7px rgba(0,0,0,.55)) drop-shadow(0 0 ${spec.glow || 11}px ${spec.glowColor || 'rgba(255,60,60,.5)'});}
</style></head><body><div id="box">${backs}<span id="t" class="g">${escapeHtml(spec.text)}</span></div></body></html>`;

(async () => {
  const b = await chromium.launch({args: ['--no-sandbox']});
  const ctx = await b.newContext({deviceScaleFactor: spec.scale || 3});
  const p = await ctx.newPage();
  await p.setContent(html, {waitUntil: 'load'});
  await p.waitForTimeout(200);
  await (await p.$('#box')).screenshot({path: out, omitBackground: !spec.bg});
  await b.close();
})().catch(e => {console.error(e); process.exit(1);});
