/**
 * app 端 UI 回归（打桩 MCP 客户端 —— 不需要真 key、不花额度、不碰生产数据）
 *
 * 覆盖 2026-09-11 新增的两块:
 *   §14 搜索面（Sub 清单）: 清单为空 → 阻断原因可见；按简介搜索 → 加/删 → 列表更新
 *   §13.5 领取闸门: 有未提交判定时禁止再领；提交/标记的本地流程
 *
 * 用法:
 *   node app_ui_check.js [url]        # 默认 http://127.0.0.1:8899/app.html
 * 前置: 本地静态服务 (cd site && python -m http.server 8899)
 *
 * 原理: 在页面脚本之前注入 window.McpClient 桩 + 一个测试 key，
 * 于是 app.js 走"已登录"分支，但所有工具调用都由桩返回固定数据。
 */
const http = require('http');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const TARGET = process.argv[2] || 'http://127.0.0.1:8899/app.html';
// 档位可指定: 默认 pro; 传 free 用于验证"低额度下页面不被客户端闸门卡死"
const TIER = process.argv[3] || 'pro';
const TIER_CAPS = { free: 1000, starter: 5000, pro: 30000 };
const TIER_DAILY = { free: 1000, starter: 1000, pro: 3000 };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let PORT = 0;

function httpJson(p, method) {
  return new Promise((res, rej) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method: method || 'GET' }, (r) => {
      let b = ''; r.on('data', (c) => (b += c)); r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { res(b); } });
    });
    req.on('error', rej); req.end();
  });
}

// 注入: McpClient 桩（页面加载后、提交 key 之前替换 —— mcp-client.js 会覆盖早注入的桩）
const STUB = `
window.__calls = [];
window.McpClient = function (endpoint, opts) {
  this.endpoint = endpoint;
  this.initialize = function () { return Promise.resolve({}); };
  this.callTool = function (name, args) {
    window.__calls.push({ name: name, args: args });
    var R = function (v) { return Promise.resolve(v); };
    if (name === 'vibe_balance') return R({ ok: true, tier: '${TIER}', credit_usd: 0,
      wallets: { usd: 0, cny: 0 }, settlement_currency: 'usd',
      claim_quota: { month_used: 0, month_limit: ${TIER_CAPS[TIER] || 1000}, currency: 'usd',
                     daily_used: 0, daily_cap: ${TIER_DAILY[TIER] || 1000}, wallet: 0 } });
    if (name === 'vibe_list_subs') return R({ ok: true, data: { subscriptions: [
      { id: 7, product: 'test product for ui check', status: 'active', new_leads: 3,
        stats: { new: 3, sent: 0, delivered: 0, rejected: 0 } } ] } });
    if (name === 'vibe_sub_list_update') {
      var mode = (args && args.mode) || 'replace';
      if (mode === 'list') {
        // 初始为空 → 验证"清单空"的阻断原因；add 之后返回 1 条
        return R(window.__sfAdded
          ? { ok: true, subs: [{ sub: 'shaving', status: 'needs_pull', pull_state: 'queued' }], count: 1 }
          : { ok: true, subs: [], count: 0 });
      }
      if (mode === 'add') window.__sfAdded = true;
      if (mode === 'remove') window.__sfAdded = false;
      return R({ ok: true, mode: mode, subs: [], count: 0 });
    }
    if (name === 'vibe_sub_search') return R({ ok: true, query: (args && args.query) || '',
      total: 2, count: 2, items: [
        { sub: 'shaving', description: 'All about shaving...', subscribers: 27871,
          active_users: 100, num_posts: 17910, posts_90d: null, volume_measured: false,
          stock: 'needs_pull', tier: 'none', delivered: 0, listed: false },
        { sub: 'Wetshaving', description: 'A community of enthusiasts and artisans',
          subscribers: 153750, active_users: 200, num_posts: 23415, posts_90d: 557,
          volume_measured: true, stock: 'in_pool', tier: 'deep', delivered: 3, listed: true } ] });
    if (name === 'vibe_keywords') return R({ ok: true, data: { keywords: [
      { kw: 'need a tool', status: 'active', kw_type: 'tail', source: 'manual' } ] } });
    if (name === 'vibe_delivered') return R({ ok: true, data: { delivered: [], total: 0 } });
    if (name === 'vibe_rejected') return R({ ok: true, data: { rejected: [], total: 0 } });
    if (name === 'vibe_leads') return R({ ok: true, data: {
      posts: [ { id: 101, title: 'Test lead title', body: 'Body text', url: 'https://www.reddit.com/r/x/comments/1/a/',
                 subreddit: 'shaving', kw: 'need a tool', kw_type: 'tail', score: 0 } ],
      count: 1, source_status: 'ok',
      stats: { new: 2, sent: 1, delivered: 0, rejected: 0 } } });
    if (name === 'vibe_submit_score') return R({ ok: true, passed: 1, rejected: 0, errors: [] });
    if (name === 'vibe_sub_health') return R({ ok: true, data: { tier: 'free' } });
    return R({ ok: true });
  };
};
window.confirm = function () { return true; };
`;

const results = [];
function check(name, ok, detail) {
  results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? 'OK  ' : 'FAIL'} ${name} — ${String(detail).slice(0, 150)}`);
}

(async () => {
  PORT = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--remote-debugging-port=' + PORT,
    '--user-data-dir=' + path.join(__dirname, 'chrome-profile-appui'),
    '--window-size=1400,1000', 'about:blank'], { stdio: 'ignore' });
  watchdog(180000, chrome, 'app_ui_check');
  try {
    for (let i = 0; i < 40; i++) { try { await httpJson('/json/version'); break; } catch (e) { await sleep(250); } }
    const t = await httpJson('/json/new?about:blank', 'PUT');
    const ws = new WebSocket(t.webSocketDebuggerUrl, { perMessageDeflate: false });
    let seq = 0; const pending = new Map(); const errors = [];
    await new Promise((r, j) => { ws.on('open', r); ws.on('error', j); });
    ws.on('message', (raw) => {
      const m = JSON.parse(raw);
      if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
      if (m.method === 'Runtime.exceptionThrown') {
        errors.push(String((m.params.exceptionDetails.exception || {}).description || '').slice(0, 200));
      }
    });
    const send = (m, p) => new Promise((r) => { const id = ++seq; pending.set(id, r); ws.send(JSON.stringify({ id, method: m, params: p || {} })); });
    const ev = async (expr) => {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
      return r.result && r.result.result ? r.result.result.value : null;
    };
    await send('Runtime.enable'); await send('Page.enable');
    await send('Page.addScriptToEvaluateOnNewDocument', {
      source: `try{localStorage.setItem('vibe-lang','en')}catch(e){}` });
    await send('Page.navigate', { url: TARGET });
    await sleep(4000);

    // 1. 装桩 + 走真实登录流程（桩必须在页面脚本加载后替换，否则被 mcp-client.js 覆盖）
    await ev(STUB);
    await ev(`document.getElementById('auth-key').value='TESTKEY'; document.getElementById('auth-submit').click();`);
    await sleep(3000);
    console.log('     [dbg] ' + JSON.stringify(await ev(`(function(){
      return { calls: window.__calls.map(function(c){return c.name}),
               subs: getComputedStyle(document.getElementById('view-subs')).display,
               auth: getComputedStyle(document.getElementById('view-auth')).display,
               key: (sessionStorage.getItem('vibedollar_api_key')||'').slice(0,6),
               subnav: document.querySelectorAll('#subList .subnav-item').length,
               msg: (document.getElementById('auth-msg')||{}).textContent };})()`)));
    check('桩生效: 已进入订阅视图',
      (await ev(`getComputedStyle(document.getElementById('view-subs')).display`)) !== 'none',
      await ev(`getComputedStyle(document.getElementById('view-subs')).display`));

    // 2. 打开订阅 → 默认落在「待评分」
    await ev(`document.querySelector('#subList .subnav-item').click()`);
    await sleep(2500);
    check('打开订阅默认「待评分」', (await ev(`document.getElementById('pending-pane').classList.contains('on')`)) === true, 'pending-pane.on');
    const why1 = await ev(`(document.querySelector('.pend-why')||{}).textContent || ''`);
    check('搜索面为空 → 阻断原因可见', /Search face is empty/.test(String(why1)), String(why1).slice(0, 80));
    // 调试: 到目前为止的调用序列（定位队列堵塞点）
    console.log('     calls so far: ' +
      JSON.stringify(await ev(`window.__calls.map(function(c){return c.name})`)));

    // 3. 切到词表 tab → 搜索面区块可见且提示清单空
    await ev(`document.getElementById('wbTabKw').click()`);
    await sleep(1800);
    check('搜索面区块已渲染', (await ev(`!!document.getElementById('sfList') && !!document.getElementById('sfQ')`)) === true, '#sfList/#sfQ');
    const note1 = await ev(`(document.getElementById('sfNote')||{}).textContent || ''`);
    check('清单空提示可见', /empty list means no candidates/.test(String(note1)), String(note1).slice(0, 80));

    // 4. 按简介搜索 → 出结果（含简介与在池状态）
    await ev(`document.getElementById('sfQ').value='shaving'; document.getElementById('sfGo').click();`);
    await sleep(1500);
    const rows = await ev(`document.querySelectorAll('#sfResults tbody tr').length`);
    check('搜索出 2 条结果', rows === 2, 'rows=' + rows);
    const hasDesc = await ev(`/All about shaving/.test(document.getElementById('sfResults').textContent)`);
    check('结果里带 sub 简介', hasDesc === true, 'desc rendered');
    const vol = await ev(`/\\?/.test(document.getElementById('sfResults').textContent)`);
    check('未实测体量显示为 ?', vol === true, 'volume placeholder');

    // 5. 加入搜索面 → 列表更新 + 提示消失
    await ev(`document.querySelector('#sfResults .sf-add').click()`);
    await sleep(2000);
    const added = await ev(`document.querySelectorAll('#sfList tbody tr').length`);
    check('加入后清单出现 1 条', added === 1, 'rows=' + added);
    const called = await ev(`JSON.stringify(window.__calls.filter(function(c){return c.name==='vibe_sub_list_update' && c.args && c.args.mode==='add'}))`);
    check('确实调用了 sub_list_update(add)', /\"mode\":\"add\"/.test(String(called)), String(called).slice(0, 90));

    // 6. 移除 → 列表清空
    await ev(`document.querySelector('#sfList .sf-del').click()`);
    await sleep(1800);
    check('移除后清单为空', (await ev(`document.querySelectorAll('#sfList tbody tr').length`)) === 0, 'rows=0');

    // 7. 领取闸门: 先领一批 → 标记 1 条 → 再领应被拦
    await ev(`document.getElementById('wbTabPending').click()`);
    await sleep(800);
    await ev(`document.getElementById('pend-claim').click()`);
    await sleep(1800);
    const marked0 = await ev(`document.querySelectorAll('#pending-pane .pend-row').length`);
    check('领取后出现 1 条待判定', marked0 === 1, 'rows=' + marked0);
    await ev(`document.querySelector('#pending-pane [data-pend-judge="relevant"]').click()`);
    await sleep(600);
    const claimsBefore = await ev(`window.__calls.filter(function(c){return c.name==='vibe_leads'}).length`);
    await ev(`document.getElementById('pend-claim').click()`);
    await sleep(1200);
    const claimsAfter = await ev(`window.__calls.filter(function(c){return c.name==='vibe_leads'}).length`);
    const gateMsg = await ev(`(document.getElementById('pend-msg')||{}).textContent || ''`);
    check('有未提交判定时禁止再领', claimsAfter === claimsBefore && /Submit the 1 marked/.test(String(gateMsg)),
      `claims ${claimsBefore}->${claimsAfter}; msg=${String(gateMsg).slice(0, 60)}`);

    // 8. 提交判定 → 通过
    await ev(`document.getElementById('pend-submit').click()`);
    await sleep(1500);
    const submits = await ev(`window.__calls.filter(function(c){return c.name==='vibe_submit_score'}).length`);
    check('提交判定已发出', submits === 1, 'submit_score calls=' + submits);
    check('无 JS 异常', errors.length === 0, JSON.stringify(errors.slice(0, 2)));
    ws.close();
  } finally { chrome.kill(); }
  const failed = results.filter((r) => !r.ok);
  console.log(`\n共 ${results.length} 项，失败 ${failed.length}`);
  process.exit(failed.length ? 1 : 0);
})();
