/**
 * 线上 app 页面实拍 v2 (P2 视觉核验) —— 无头 chromium, 真实登录 → 选到有线索的订阅
 * → 待评分(视觉基线) + 触达(本次新增) 各截一张, 并 dump 真实渲染内容。
 *
 * 用法:
 *   VIBE_KEY=xxx OUT_DIR=E:\vibedollar\_tools\out NODE_PATH=<...>/node_modules \
 *     node E:\vibedollar\_tools\shot_app.js
 */
const path = require('path');
const { chromium } = require('playwright-core');

const EXE = process.env.CHROME_EXE
  || 'C:\\Users\\Lenovo\\AppData\\Local\\ms-playwright\\chromium-1208\\chrome-win64\\chrome.exe';
const KEY = process.env.VIBE_KEY || '';
const OUT = process.env.OUT_DIR || __dirname;
const URL = process.env.APP_URL || 'https://vibedollar.net/app.html';

const cardsIn = (id) => `document.querySelectorAll('#${id} .pend-row').length`;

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
  // 语言: APP_LANG=en → 点顶部语言开关里的 EN (证明英文界面下不再中英混杂)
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

  const subs = await page.$$('.subnav-item');
  console.log('订阅数:', subs.length);

  let picked = null;
  for (const s of subs) {
    await s.click();
    await page.waitForTimeout(4500);
    const tabVisible = await page.isVisible('#wbTabOutreach').catch(() => false);
    if (!tabVisible) continue;
    await page.click('#wbTabOutreach');
    await page.waitForTimeout(3500);
    const n = await page.evaluate(cardsIn('outreach-pane'));
    console.log('  试订阅 → 触达卡数:', n);
    if (n > 0) { picked = s; break; }
  }
  if (!picked && subs.length) { await subs[0].click(); await page.waitForTimeout(4000); }

  // 视觉基线: 待评分 tab
  await page.click('#wbTabPending');
  await page.waitForTimeout(2000);
  await page.screenshot({ path: path.join(OUT, 'shot-1-pending.png') });

  // 本次新增: 触达 tab (等建议回来)
  await page.click('#wbTabOutreach');
  await page.waitForTimeout(9000);
  await page.screenshot({ path: path.join(OUT, 'shot-2-outreach.png'), fullPage: true });

  const info = await page.evaluate(() => {
    const p = document.getElementById('outreach-pane');
    const rows = p ? Array.from(p.querySelectorAll('.pend-row')) : [];
    const txt = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim().slice(0, 220) : '');
    return {
      页签在: !!document.getElementById('wbTabOutreach'),
      面板字节: p ? p.innerHTML.length : 0,
      卡片数: rows.length,
      结论徽标: Array.from(p ? p.querySelectorAll('.pend-kwt') : []).map((e) => e.textContent.trim()),
      动作按钮: Array.from(p ? p.querySelectorAll('.card-acts .act') : []).map((e) => e.textContent.trim()),
      首卡全文: txt(rows[0]),
      各卡草稿: rows.slice(0, 4).map((r) => {
        const b = Array.from(r.querySelectorAll('.pend-body b'))
          .find((x) => /draft|草稿/i.test(x.textContent));
        return b ? b.parentNode.textContent.replace(/\s+/g, ' ').trim().slice(0, 130) : '';
      }),
      空态: txt(p && p.querySelector('.empty')),
      页脚: txt(p && p.querySelector('.pane-hd:last-child')),
      // EN 模式下的客观检查: 触达面板里还有没有中文字符 (R14 回归)
      中文残留字符数: p ? (p.textContent.match(/[\u4e00-\u9fff]/g) || []).length : -1,
      中文片段: p ? Array.from(p.querySelectorAll('.pend-body,.pend-why,.pend-title,.pane-hd'))
        .map((e) => e.textContent.replace(/\s+/g, ' ').trim())
        .filter((s) => /[\u4e00-\u9fff]/.test(s)).slice(0, 3) : [],
    };
  });
  console.log(JSON.stringify(info, null, 2));
  console.log('JS 错误:', errs.length ? errs.slice(0, 6) : '(无)');
  await browser.close();
})().catch((e) => { console.log('FATAL', String(e).slice(0, 500)); process.exit(1); });
