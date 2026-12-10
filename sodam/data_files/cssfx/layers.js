// 소담 이모지 v3 — 스타일별 레이어 CSS/HTML 공용 (render.js·anim.js 둘 다 require).
// 스타일을 한 곳에서 정의해 정적 렌더와 움직이는 이모지가 항상 같은 모양이 되게.
const fs = require('fs');
const path = require('path');

function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}

function fontFaces(fontsDir){
  let faces = '';
  for (const f of fs.readdirSync(fontsDir)) {
    if (!f.toLowerCase().endsWith('.ttf')) continue;
    const stem = f.replace(/\.ttf$/i, '');
    const b64 = fs.readFileSync(path.join(fontsDir, f)).toString('base64');
    faces += `@font-face{font-family:"${stem}";src:url(data:font/ttf;base64,${b64});}\n`;
  }
  return faces;
}

// spec.style: chrome(금속·기본) · glass(반투명 유리) · holo(홀로그램 무지개)
// 반환: {css, layers(html), baseFilter(#t 기본 filter), hasShine}
function buildLayers(spec){
  const T = esc(spec.text);
  const grad = Array.isArray(spec.grad) ? spec.grad.join(',') : spec.grad;
  const angle = spec.angle || '178deg';
  const padL = spec.padL || 64, padT = spec.padT || 50;
  const style = spec.style || 'chrome';
  let css = '', layers = '', baseFilter = '', hasShine = false;

  if (style === 'glass') {
    const gg = spec.glassGrad || 'linear-gradient(180deg,rgba(255,255,255,.97) 0%,rgba(228,240,255,.82) 20%,rgba(150,190,255,.5) 46%,rgba(70,130,255,.42) 56%,rgba(30,80,220,.62) 100%)';
    const core = spec.glowCore || '#2a6bff';
    baseFilter = `drop-shadow(0 2px 1px rgba(255,255,255,.75)) drop-shadow(0 7px 11px rgba(15,35,110,.5)) drop-shadow(0 0 ${spec.glow || 16}px ${spec.glowColor || 'rgba(90,150,255,.55)'})`;
    css = `
 #glow{position:absolute;left:${padL}px;top:${padT}px;z-index:1;color:${core};-webkit-text-fill-color:${core};filter:blur(${spec.blur || 26}px);opacity:${spec.glowOpacity || .75};}
 #t{position:relative;z-index:2;background:${gg};-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
  paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '2px rgba(255,255,255,.55)'};filter:${baseFilter};}
 #hi{position:absolute;left:${padL}px;top:${padT}px;z-index:3;
  background:linear-gradient(180deg,rgba(255,255,255,.95) 0%,rgba(255,255,255,.35) 22%,rgba(255,255,255,0) 40%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;}`;
    layers = `<span id="glow" class="g">${T}</span><span id="t" class="g">${T}</span><span id="hi" class="g">${T}</span>`;
  } else if (style === 'holo') {
    const hg0 = grad || '#ff5fd2 0%,#9b6bff 22%,#58d7ff 44%,#5effc4 62%,#fff07a 80%,#ff7ad1 100%';
    const gg = hg0.startsWith('linear') ? hg0 : `linear-gradient(${spec.angle || '120deg'},${hg0})`;
    baseFilter = `drop-shadow(0 3px 6px rgba(40,10,70,.5)) drop-shadow(0 0 ${spec.glow || 15}px ${spec.glowColor || 'rgba(190,140,255,.6)'})`;
    css = `
 #glow{position:absolute;left:${padL}px;top:${padT}px;z-index:1;color:#fff;-webkit-text-fill-color:#dff;filter:blur(${spec.blur || 20}px);opacity:.6;}
 #t{position:relative;z-index:2;background:${gg};background-size:${spec.bsize || '200% 100%'};-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
  paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '2px rgba(255,255,255,.7)'};filter:${baseFilter};}
 #hi{position:absolute;left:${padL}px;top:${padT}px;z-index:3;
  background:linear-gradient(180deg,rgba(255,255,255,.9) 0%,rgba(255,255,255,.25) 20%,rgba(255,255,255,0) 38%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;}`;
    layers = `<span id="glow" class="g">${T}</span><span id="t" class="g">${T}</span><span id="hi" class="g">${T}</span>`;
  } else if (style === 'fire') {   // 🔥 불 — 따뜻한 불꽃 그라데이션 + 주황 글로우 (metal back 없음)
    const fg = grad || '#fff7d6 0%,#ffe08a 18%,#ffb02e 38%,#ff6a14 58%,#ff2e0e 78%,#b31400 100%';
    baseFilter = `drop-shadow(0 2px 4px rgba(90,20,0,.55)) drop-shadow(0 0 ${spec.glow || 18}px ${spec.glowColor || 'rgba(255,120,30,.72)'})`;
    css = `
 #glow{position:absolute;left:${padL}px;top:${padT}px;z-index:1;color:#ff7a1e;-webkit-text-fill-color:#ff7a1e;filter:blur(${spec.blur || 22}px);opacity:.7;}
 #t{position:relative;z-index:2;background:linear-gradient(${spec.angle || '185deg'},${fg});-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
  paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '3px #5a1400'};filter:${baseFilter};}
 #hi{position:absolute;left:${padL}px;top:${padT}px;z-index:3;
  background:linear-gradient(180deg,rgba(255,255,255,.92) 0%,rgba(255,255,255,.3) 20%,rgba(255,255,255,0) 40%);
  -webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;}`;
    layers = `<span id="glow" class="g">${T}</span><span id="t" class="g">${T}</span><span id="hi" class="g">${T}</span>`;
  } else if (style === 'neon') {   // 💡 네온 — 흰 코어 + 색 테두리 + 다중 글로우(네온관)
    const nc = spec.neon || '#2bf5ff';
    baseFilter = `drop-shadow(0 0 3px ${nc}) drop-shadow(0 0 ${spec.glow || 13}px ${nc}) drop-shadow(0 0 ${(spec.glow || 13) * 2}px ${spec.glowColor || nc})`;
    css = `
 #t{position:relative;z-index:2;color:rgba(255,255,255,.97);-webkit-text-fill-color:rgba(255,255,255,.97);
  paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || ('2.5px ' + nc)};filter:${baseFilter};}`;
    layers = `<span id="t" class="g">${T}</span>`;
  } else {  // chrome
    const depth = spec.depth || 8;
    const dcol = spec.depthColor || '#5a0000';
    baseFilter = `drop-shadow(0 ${depth + 2}px 7px rgba(0,0,0,.55)) drop-shadow(0 0 ${spec.glow || 11}px ${spec.glowColor || 'rgba(255,60,60,.5)'})`;
    let backs = '';
    for (let i = depth; i >= 1; i--) backs += `<span class="g back" style="transform:translateY(${i}px);-webkit-text-fill-color:${dcol};color:${dcol};">${T}</span>`;
    css = `
 .back{position:absolute;left:${padL}px;top:${padT}px;z-index:1;}
 #t{position:relative;z-index:2;background:linear-gradient(${angle},${grad});-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;
  paint-order:stroke fill;-webkit-text-stroke:${spec.stroke || '3px #2a0505'};filter:${baseFilter};}
 #shine{position:absolute;left:${padL}px;top:${padT}px;z-index:3;
  background:linear-gradient(105deg,rgba(255,255,255,0) 38%,rgba(255,255,255,.95) 50%,rgba(255,255,255,0) 62%);
  background-size:280% 100%;-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent;opacity:0;}`;
    layers = backs + `<span id="t" class="g">${T}</span><span id="shine" class="g">${T}</span>`;
    hasShine = true;
  }
  return {css, layers, baseFilter, hasShine, T};
}

function pageHtml(spec, fontsDir, built){
  const fam = spec.font || 'BlackHanSans';
  return `<!doctype html><html><head><meta charset="utf-8"><style>
${fontFaces(fontsDir)}
html,body{margin:0;background:${spec.bg || 'transparent'};}
#stage{perspective:900px;display:inline-block;}
#box{position:relative;display:inline-block;padding:${spec.pad || '50px 64px'};transform-style:preserve-3d;}
.g{font-family:"${fam}";font-size:${spec.size || 240}px;line-height:1;letter-spacing:${spec.ls || '-2px'};white-space:nowrap;}
${built.css}
</style></head><body><div id="stage"><div id="box">${built.layers}</div></div></body></html>`;
}

module.exports = {esc, buildLayers, pageHtml, fontFaces};
