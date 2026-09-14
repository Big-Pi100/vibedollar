/**
 * 线上 app 实拍 (P2 合并版: 触达建议已内嵌进「相关线索」) —— 无头 chromium。
 *
 * 用法:
 *   VIBE_KEY=xxx OUT_DIR=... APP_LANG=en NODE_PATH=<...>/node_modules node shot_app.js
 */
const path = require('path');
const { chromium } = require('playwright-core');

const EXE = process.env.CHROME_EXE
  || 'C:\\Users\\Lenovo\\AppData\\Local\\ms-playwright\\chromium-1208\\chrome-win64\\chrome.exe';
const KEY = process.env.VIBE_KEY || '';
const OUT = process.env.OUT_DIR || __dirname;
const URL = process.env.APP_URL || 'https://vibedollar.net/app.html';

(async () => {
  const browser = await chromium.launch({
    executablePath: EXE, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage({ viewport: { width: 1380, height: 1200 } });
  const errs = [];
  page.on('console', (m) => { if (m.type() === 'error') errs.push('console: ' + m.text().slice(0, 160)); });
  page.on('pageerror', (e) => errs.push('pageerror: ' + String(e).slice(0, 200)));

  await page.goto(URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForTimeout(2000);
  const LANG = (process.env.APP_LANG || '').toLowerCase();
  if (LANG) {
    await page.evaluate((want) => {
      const sw = document.getElementById('langSwitch');
      const btns = sw ? Array.from(sw.querySelectorAll('button,a,span')) : [];
      const hit = btns.find((b) => b.textContent.trim().toLowerCase() === want);
      if (hit) hit.click();
    }, LANG);
    await page.waitForTimeout(1200);
    console.log('lang switched to:', LANG);
  }
  await page.fill('#auth-key', KEY);
  await page.click('#auth-submit');
  await page.waitForTimeout(7000);

  console.log('独立 tab 已移除(应为 false):', await page.evaluate(
    () => !!document.getElementById('wbTabOutreach') || !!document.getElementById('outreach-pane')));

  const subs = await page.$$('.subnav-item');
  console.log('订阅数:', subs.length);
  for (const s of subs) {
    await s.click();
    await page.waitForTimeout(4500);
    if (!(await page.isVisible('#wbTabRelated').catch(() => false))) continue;
    await page.click('#wbTabRelated');
    await page.waitForTimeout(6000);   // 等前 3 条建议
    const n = await page.evaluate(() => document.querySelectorAll('#related-pane .lead[data-id]').length);
    const adv = await page.evaluate(() => document.querySelectorAll('#related-pane [data-out-copy]').length);
    console.log(`  订阅 → 线索卡 ${n} 张, 已取建议 ${adv} 条`);
    if (n > 0) break;
  }
  await page.click('#wbTabRelated');
  await page.waitForTimeout(6000);
  await page.screenshot({ path: path.join(OUT, 'shot-related-advice.png'), fullPage: true });

  const info = await page.evaluate(() => {
    const p = document.getElementById('related-pane');
    const txt = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim().slice(0, 230) : '');
    const cards = Array.from(p.querySelectorAll('.lead[data-id]'));
    return {
      独立tab: !!document.getElementById('wbTabOutreach'),
      线索卡数: cards.length,
      带建议的卡: cards.filter((c) => c.querySelector('[data-out-copy]')).length,
      动作按钮: Array.from(p.querySelectorAll('.card-acts .act')).map((e) => e.textContent.trim()).slice(0, 12),
      各卡草稿: cards.slice(0, 4).map((c) => {
        const b = Array.from(c.querySelectorAll('.lead-body b'))
          .find((x) => /draft|草稿/i.test(x.textContent));
        return b ? b.parentNode.textContent.replace(/\s+/g, ' ').trim().slice(0, 120) : '';
      }),
      首卡全文: txt(cards[0]),
      中文残留字符数: p ? (p.textContent.match(/[\u4e00-\u9fff]/g) || []).length : -1,
      中文片段: p ? Array.from(p.querySelectorAll('.mi,.pend-why,.lead-body,.lead-sub'))
        .map((e) => e.textContent.replace(/\s+/g, ' ').trim())
        .filter((s) => /[\u4e00-\u9fff]/.test(s)).slice(0, 3) : [],
    };
  });
  console.log(JSON.stringify(info, null, 2));
  console.log('JS 错误:', errs.length ? errs.slice(0, 6) : '(无)');
  await browser.close();
})().catch((e) => { console.log('FATAL', String(e).slice(0, 400)); process.exit(1); });
