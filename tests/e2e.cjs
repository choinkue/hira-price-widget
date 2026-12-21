/* E2E: 로컬 정적 서버에서 5개 항목 × 모든 시/도 × 모든 시/군/구 조합을 검증한다.
   사용: python3 -m http.server 8765 & node tests/e2e.cjs [baseUrl]
   기대값은 data/prices.json 으로부터 위젯 코드와 독립적으로 다시 계산한다. */
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const BASE = process.argv[2] || 'http://localhost:8765';
const D = JSON.parse(fs.readFileSync(path.join(ROOT, 'data/prices.json'), 'utf8'));

const won = (n) => Math.round(n).toLocaleString('ko-KR') + '원';
const fails = [];
let checks = 0;
const eq = (label, got, want) => { checks++; if (got !== want) fails.push(`${label}: got "${got}" want "${want}"`); };

function expectedLine(avg, natAvg) {
  const r = Math.round(((avg - natAvg) / natAvg) * 1000) / 10;
  if (r === 0) return '전국 평균과 같은 가격이에요.';
  return '전국 평균보다 ' + Math.abs(r).toFixed(1) + '% ' + (r > 0 ? '비싸요.' : '싸요.');
}
function expectedN(n) {
  if (n == null || n === 0) return '';
  return '조사한 병원 ' + n.toLocaleString('ko-KR') + '곳' + (n < 3 ? ' · 적어서 참고용으로만 보세요' : '');
}

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 900 } });
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

  await page.goto(`${BASE}/widget.html`);
  await page.waitForFunction(() => document.querySelectorAll('#item option').length > 0);

  const read = () => page.evaluate(() => ({
    region: document.getElementById('region').textContent,
    avg: document.getElementById('avg').textContent,
    avg2: document.getElementById('avg2').textContent,
    min: document.getElementById('min').textContent,
    max: document.getElementById('max').textContent,
    line: document.getElementById('line').textContent,
    n: document.getElementById('n').hidden ? '' : document.getElementById('n').textContent,
    unit: document.getElementById('unit').textContent,
  }));

  // 푸터/배너
  eq('asof', await page.textContent('#asof'), D.meta.base_date);
  eq('source', await page.textContent('#source'), D.meta.source_label);
  eq('sample banner hidden', await page.$eval('#sample-banner', (e) => e.hidden), !D.meta.is_sample);

  // 항목 5개
  const itemIds = await page.$$eval('#item option', (o) => o.map((x) => x.value));
  eq('item ids', itemIds.join(','), D.items.map((i) => i.id).join(','));
  eq('item count', itemIds.length, 5);

  let combos = 0;
  for (const it of D.items) {
    await page.selectOption('#item', it.id);
    const nat = D.national[it.id];

    // 전국
    let s = await read();
    eq(`${it.id}/전국 region`, s.region, `전국 · ${it.name}`);
    eq(`${it.id}/전국 avg`, s.avg, won(nat[1]));
    eq(`${it.id}/전국 avg2`, s.avg2, won(nat[1]));
    eq(`${it.id}/전국 min`, s.min, won(nat[0]));
    eq(`${it.id}/전국 max`, s.max, won(nat[2]));
    eq(`${it.id}/전국 line`, s.line, '전국 평균과 같은 가격이에요.');
    eq(`${it.id}/전국 n`, s.n, expectedN(nat[3]));
    eq(`${it.id}/unit`, s.unit, it.unit ? '※ ' + it.unit : '');
    eq(`${it.id}/sgg disabled at national`, await page.$eval('#sgg', (e) => e.disabled), true);

    const sidos = await page.$$eval('#sido option', (o) => o.map((x) => x.value).filter(Boolean));
    eq(`${it.id}/sido list`, sidos.join(','), D.sido_order.filter((x) => D.regions[it.id][x]).join(','));

    for (const sido of sidos) {
      await page.selectOption('#sido', sido);
      const R = D.regions[it.id][sido];
      s = await read();
      eq(`${it.id}/${sido} region`, s.region, `${sido} 전체 · ${it.name}`);
      eq(`${it.id}/${sido} avg`, s.avg, won(R.all[1]));
      eq(`${it.id}/${sido} min`, s.min, won(R.all[0]));
      eq(`${it.id}/${sido} max`, s.max, won(R.all[2]));
      eq(`${it.id}/${sido} line`, s.line, expectedLine(R.all[1], nat[1]));
      eq(`${it.id}/${sido} n`, s.n, expectedN(R.all[3]));

      const sggs = await page.$$eval('#sgg option', (o) => o.map((x) => x.value).filter(Boolean));
      eq(`${it.id}/${sido} sgg count`, sggs.length, Object.keys(R.sgg).length);
      for (const g of sggs) {
        await page.selectOption('#sgg', g);
        const v = R.sgg[g];
        s = await read();
        const k = `${it.id}/${sido}/${g}`;
        eq(`${k} region`, s.region, `${sido} ${g} · ${it.name}`);
        eq(`${k} avg`, s.avg, won(v[1]));
        eq(`${k} min`, s.min, won(v[0]));
        eq(`${k} max`, s.max, won(v[2]));
        eq(`${k} line`, s.line, expectedLine(v[1], nat[1]));
        eq(`${k} n`, s.n, expectedN(v[3]));
        eq(`${k} order`, v[0] <= v[1] && v[1] <= v[2], true);
        combos++;
      }
      // 시/도 변경 시 시군구 초기화
      await page.selectOption('#sido', '');
      eq(`${it.id} reset sgg`, await page.$eval('#sgg', (e) => e.value), '');
    }
  }

  // 반응형: 320px 에서 가로 스크롤/넘침 없음
  for (const w of [320, 360, 480, 390, 1280]) {
    await page.setViewportSize({ width: w, height: 800 });
    await page.selectOption('#item', 'endoscopy');
    await page.selectOption('#sido', '서울');
    await page.selectOption('#sgg', '강남구');
    const o = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
    eq(`no horizontal overflow @${w}px`, o.sw <= o.cw, true);
  }

  // URL 파라미터 프리셋
  await page.goto(`${BASE}/widget.html?item=pneumo&sido=부산&sgg=해운대구`);
  await page.waitForFunction(() => document.getElementById('avg').textContent.includes('원'));
  eq('preset avg', (await read()).avg, won(D.regions.pneumo['부산'].sgg['해운대구'][1]));
  eq('preset region', (await read()).region, '부산 해운대구 · 폐렴구균 예방접종');

  // 티스토리 임베드 스니펫 + postMessage 높이 조절 (embed_snippet.html 을 로컬 URL 로 치환해 사용)
  let snippet = fs.readFileSync(path.join(ROOT, 'embed_snippet.html'), 'utf8');
  eq('snippet lines <= 5', snippet.trim().split('\n').length <= 5, true);
  snippet = snippet.replace(/src="[^"]+"/, `src="${BASE}/widget.html"`);
  await page.route(`${BASE}/__harness`, (r) => r.fulfill({ contentType: 'text/html', body: `<!doctype html><body style="margin:0"><p>본문</p>${snippet}<p>하단</p></body>` }));
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto(`${BASE}/__harness`);
  const frame = page.frameLocator('#hira-w');
  await frame.locator('#avg').waitFor();
  await page.waitForFunction(() => document.getElementById('hira-w').style.height !== '' && document.getElementById('hira-w').style.height !== '950px');
  const h1 = await page.$eval('#hira-w', (e) => e.getBoundingClientRect().height);
  const inner = await page.frames().find((f) => f.url().endsWith('widget.html')).evaluate(() => document.getElementById('app').getBoundingClientRect().height);
  eq('iframe height tracks content (±6px)', Math.abs(h1 - inner) <= 6, true);
  await frame.locator('#item').selectOption('thyroid');
  await frame.locator('#sido').selectOption('경기');
  await page.waitForTimeout(250);
  const h2 = await page.$eval('#hira-w', (e) => e.getBoundingClientRect().height);
  const inner2 = await page.frames().find((f) => f.url().endsWith('widget.html')).evaluate(() => document.getElementById('app').getBoundingClientRect().height);
  eq('iframe height after change (±6px)', Math.abs(h2 - inner2) <= 6, true);

  eq('no JS errors', errors.join(' | '), '');
  await browser.close();

  console.log(`mode=${D.meta.mode} · is_sample=${D.meta.is_sample} · 지역 조합(시군구) ${combos}개 · 검사 ${checks}건 · 실패 ${fails.length}건`);
  if (fails.length) { console.log(fails.slice(0, 20).join('\n')); process.exit(1); }
  console.log('ALL PASS');
})().catch((e) => { console.error(e); process.exit(1); });
