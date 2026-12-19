/* 고정 페이지(pages/*.html) 반응형·접근성 검증 (Playwright).
   사용: python3 -m http.server 8765 & node tests/pages_layout.cjs [baseUrl] [--shots 저장폴더]
   - 폭 320/375/768/1280px 에서 페이지 가로 넘침 없음 (표는 래퍼 안에서만 스크롤)
   - 콘솔 오류·실패한 네트워크 요청 없음 (외부 요청 0건)
   - 목차 앵커 클릭 시 해당 섹션으로 이동, 이동 메뉴 링크 유효
   - 터치 대상(이동 메뉴) 높이 ≥ 40px, 본문 글자 크기 ≥ 15px
   - 표 래퍼는 키보드 포커스 가능 */
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const args = process.argv.slice(2);
const BASE = args.find((a) => a.startsWith('http')) || 'http://127.0.0.1:8765';
const shotIdx = args.indexOf('--shots');
const SHOTS = shotIdx >= 0 ? args[shotIdx + 1] : null;
const PAGES = ['terms.html', 'about.html', 'editorial-policy.html'];
const WIDTHS = [320, 375, 768, 1280];

const fails = [];
let checks = 0;
const ok = (cond, msg) => { checks++; if (!cond) fails.push(msg); };

(async () => {
  const browser = await chromium.launch();
  if (SHOTS) fs.mkdirSync(SHOTS, { recursive: true });

  for (const name of PAGES) {
    for (const w of WIDTHS) {
      const ctx = await browser.newContext({ viewport: { width: w, height: 900 }, deviceScaleFactor: SHOTS ? 2 : 1 });
      const page = await ctx.newPage();
      const problems = [], external = [];
      page.on('pageerror', (e) => problems.push('pageerror: ' + e));
      page.on('console', (m) => { if (m.type() === 'error') problems.push('console: ' + m.text()); });
      page.on('requestfailed', (r) => problems.push('requestfailed: ' + r.url()));
      page.on('request', (r) => { if (!r.url().startsWith(BASE) && !r.url().startsWith('data:')) external.push(r.url()); });

      const tag = `${name}@${w}`;
      const resp = await page.goto(`${BASE}/pages/${name}`, { waitUntil: 'load' });
      ok(resp && resp.status() === 200, `${tag}: HTTP ${resp && resp.status()}`);
      ok(problems.length === 0, `${tag}: ${problems.join(' | ')}`);
      ok(external.length === 0, `${tag}: 외부 요청 발생 ${external.join(', ')}`);

      // 가로 넘침(문서 전체)
      const m = await page.evaluate(() => ({
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
        bodyFont: parseFloat(getComputedStyle(document.querySelector('.kh-page p')).fontSize),
        h1: document.querySelectorAll('h1').length,
      }));
      ok(m.sw <= m.cw, `${tag}: 가로 스크롤 발생 (scrollWidth ${m.sw} > ${m.cw})`);
      ok(m.bodyFont >= 15, `${tag}: 본문 글자 ${m.bodyFont}px < 15px`);
      ok(m.h1 === 1, `${tag}: h1 ${m.h1}개`);

      // 개별 요소가 .kh-page 폭을 넘지 않는지 (표 래퍼 내부 제외)
      const overflowEls = await page.evaluate(() => {
        const root = document.querySelector('.kh-page').getBoundingClientRect();
        const out = [];
        document.querySelectorAll('.kh-page *').forEach((el) => {
          if (el.closest('.kh-table-wrap') && !el.classList.contains('kh-table-wrap')) return;
          const r = el.getBoundingClientRect();
          if (r.width > 0 && (r.right > root.right + 1 || r.left < root.left - 1)) out.push(el.tagName + '.' + el.className);
        });
        return out.slice(0, 5);
      });
      ok(overflowEls.length === 0, `${tag}: 영역 밖으로 나가는 요소 ${overflowEls.join(', ')}`);

      // 표: 래퍼 안에서만 스크롤, 키보드 포커스 가능
      const tables = await page.evaluate(() => [...document.querySelectorAll('.kh-table-wrap')].map((t) => ({
        tab: t.getAttribute('tabindex'), inside: t.getBoundingClientRect().right <= document.documentElement.clientWidth + 1,
      })));
      ok(tables.every((t) => t.tab === '0' && t.inside), `${tag}: 표 래퍼 문제 ${JSON.stringify(tables)}`);

      // 이동 메뉴: 터치 대상 크기, 현재 페이지 표시
      const nav = await page.evaluate(() => [...document.querySelectorAll('.kh-nav a')].map((a) => ({
        h: a.getBoundingClientRect().height, cur: a.getAttribute('aria-current'), href: a.getAttribute('href'),
      })));
      ok(nav.length === 6 && nav.every((a) => a.h >= 40), `${tag}: 이동 메뉴 높이 ${nav.map((a) => a.h | 0)}`);
      ok(nav.filter((a) => a.cur === 'page').every((a) => a.href === name), `${tag}: aria-current 대상 오류`);

      // 목차 앵커 이동(최초 1회 폭에서만)
      if (w === 375) {
        const hrefs = await page.$$eval('.kh-toc a', (as) => as.map((a) => a.getAttribute('href')));
        for (const h of hrefs) {
          await page.click(`.kh-toc a[href="${h}"]`);
          await page.waitForTimeout(30);
          // 문서 끝쪽 섹션은 더 스크롤할 수 없어 화면 위쪽에 닿지 않을 수 있으므로 '화면 안에 보이는가'로 판정
          const top = await page.evaluate((id) => document.getElementById(id).getBoundingClientRect().top, h.slice(1));
          ok(top >= -2 && top < 800, `${tag}: ${h} 이동 후 섹션이 화면 안에 없음 top=${top}`);
        }
        // 페이지 간 링크 이동
        const other = PAGES.find((p) => p !== name);
        await page.goto(`${BASE}/pages/${name}`);
        await page.click(`.kh-nav a[href="${other}"] >> nth=0`);
        await page.waitForURL(`**/pages/${other}`);
        ok(page.url().endsWith(`/pages/${other}`), `${tag}: 메뉴 이동 실패 → ${page.url()}`);
      }

      if (SHOTS && (w === 375 || w === 1280)) {
        await page.goto(`${BASE}/pages/${name}`);
        await page.screenshot({ path: path.join(SHOTS, `${name.replace('.html', '')}-${w}.png`), fullPage: true });
      }
      await ctx.close();
    }
  }
  await browser.close();

  console.log(`checks: ${checks}, failures: ${fails.length}`);
  fails.forEach((f) => console.log('  ✗ ' + f));
  process.exit(fails.length ? 1 : 0);
})();
