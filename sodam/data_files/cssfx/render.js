// 소담 이모지 v3 — CSS/Chromium 정적 배너 렌더 (sodam/cssfx.py render_spec).
// 인자: <spec.json> <fonts_dir> <out.png>. 스타일·레이어는 layers.js 공용 (chrome/glass/holo).
const {chromium} = require('playwright');
const fs = require('fs');
const path = require('path');
const L = require(path.join(__dirname, 'layers.js'));

const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const fontsDir = process.argv[3];
const out = process.argv[4];
const html = L.pageHtml(spec, fontsDir, L.buildLayers(spec));

(async () => {
  const b = await chromium.launch({args: ['--no-sandbox']});
  const p = await (await b.newContext({deviceScaleFactor: spec.scale || 3})).newPage();
  await p.setContent(html, {waitUntil: 'load'});
  await p.waitForTimeout(200);
  await (await p.$('#box')).screenshot({path: out, omitBackground: !spec.bg});
  await b.close();
})().catch(e => {console.error(e); process.exit(1);});
