/**
 * 交互回归测试（静态快照覆盖不到 JS 动态切换）:
 *   1. pricing: Global/China 选项卡点击后对应面板可见
 *   2. app: 无 key 时认证侧栏 #sideAuth 应可见（CSP 外置曾把它永久隐藏）
 *   3. account: 带真实 key 应显示出 key 面板与用量表（走 MCP 真接口）
 *   4. upgrade-success?plan=pro: 套餐徽章应可见
 *
 * 用法: node functional_check.js <apiKeyFile>
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
let PORT = 0;   // 运行时取空闲端口（见 _util.freePort）
const USER_DIR = path.join(__dirname, 'chrome-profile-func');
const KEY = process.argv[2] ? fs.readFileSync(process.argv[2], 'utf-8').trim() : '';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function httpJson(p, method) {
  return new Promise((res, rej) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method: method || 'GET' }, (r) => {
      let b = ''; r.on('data', (c) => (b += c)); r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { res(b); } });
    });
    req.on('error', rej); req.end();
  });
}

async function openPage(url, preScript) {
  const t = await httpJson('/json/new?about:blank', 'PUT');
  const ws = new WebSocket(t.webSocketDebuggerUrl, { perMessageDeflate: false });
  let seq = 0; const pending = new Map(); const violations = []; const errors = [];
  await new Promise((r, j) => { ws.on('open', r); ws.on('error', j); });
  ws.on('message', (raw) => {
    const m = JSON.parse(raw);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Log.entryAdded' && (m.params.entry.source === 'security' || /Refused to/i.test(m.params.entry.text || ''))) violations.push((m.params.entry.text || '').slice(0, 200));
    if (m.method === 'Runtime.exceptionThrown') errors.push(String((m.params.exceptionDetails.exception || {}).description || '').slice(0, 200));
  });
  const send = (m, p) => new Promise((r) => { const id = ++seq; pending.set(id, r); ws.send(JSON.stringify({ id, method: m, params: p || {} })); });
  await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `try{localStorage.setItem('vibe-lang','en')}catch(e){}` + (preScript || '') });
  await send('Page.navigate', { url });
  await sleep(6500);
  return {
    eval: async (expr) => {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
      return r.result.result ? r.result.result.value : null;
    },
    close: async () => { ws.close(); await httpJson('/json/close/' + t.id).catch(() => {}); },
    violations, errors, url,
  };
}

function safeParse(s) { try { return JSON.parse(s); } catch (e) { return { __parseError: String(s) }; } }
const results = [];
function check(name, ok, detail) { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? 'OK  ' : 'FAIL'} ${name} — ${detail}`); }

(async () => {
  fs.rmSync(USER_DIR, { recursive: true, force: true });
  PORT = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run', '--remote-debugging-port=' + PORT, '--user-data-dir=' + USER_DIR, '--window-size=1280,1000', 'about:blank'], { stdio: 'ignore' });
  watchdog(180000, chrome, 'functional_check');
  try {
    for (let i = 0; i < 40; i++) { try { await httpJson('/json/version'); break; } catch (e) { await sleep(250); } }

    // 1) pricing 选项卡
    let p = await openPage('https://vibedollar.net/pricing.html');
    let state = await p.eval(`(function(){var g=document.getElementById('global'),c=document.getElementById('china');return JSON.stringify({g:getComputedStyle(g).display,c:getComputedStyle(c).display})})()`);
    check('pricing 初始面板状态', safeParse(state).g === 'block' || safeParse(state).c === 'block', state);
    await p.eval(`document.querySelector('.region-tab[data-tab="china"]').click()`);
    await sleep(400);
    state = await p.eval(`(function(){var g=document.getElementById('global'),c=document.getElementById('china');return JSON.stringify({g:getComputedStyle(g).display,c:getComputedStyle(c).display})})()`);
    check('点击 China 后该面板可见', safeParse(state).c === 'block' && safeParse(state).g === 'none', state);
    await p.eval(`document.querySelector('.region-tab[data-tab="global"]').click()`);
    await sleep(400);
    state = await p.eval(`(function(){var g=document.getElementById('global'),c=document.getElementById('china');return JSON.stringify({g:getComputedStyle(g).display,c:getComputedStyle(c).display})})()`);
    check('点回 Global 后切换正常', safeParse(state).g === 'block' && safeParse(state).c === 'none', state);
    check('pricing 无 CSP 违规', p.violations.length === 0, JSON.stringify(p.violations.slice(0, 2)));
    await p.close();

    // 2) app 认证侧栏
    p = await openPage('https://vibedollar.net/app.html');
    state = await p.eval(`(function(){var a=document.getElementById('sideAuth');return JSON.stringify({display:getComputedStyle(a).display, cls:a.className})})()`);
    check('app 无 key 时认证侧栏可见', safeParse(state).display !== 'none', state);
    check('app 无 CSP 违规', p.violations.length === 0, JSON.stringify(p.violations.slice(0, 2)));
    await p.close();

    // 3) account 带真实 key
    if (KEY) {
      p = await openPage('https://vibedollar.net/account.html',
        `try{sessionStorage.setItem('vibedollar_api_key', ${JSON.stringify(KEY)});}catch(e){}`);
      await sleep(4000);
      state = await p.eval(`(function(){
        var acc=document.getElementById('panel-account');
        var keybox=document.querySelector('.keybox code');
        return JSON.stringify({
          panelAccount: acc?getComputedStyle(acc).display:null,
          keyText: keybox?keybox.textContent.trim().slice(0,16):null,
          balText: (document.querySelector('.bal-num')||{}).textContent,
          panels: Array.from(document.querySelectorAll('.panel')).map(function(x){return (x.id||'?')+':'+getComputedStyle(x).display}).join(' ')
        })})()`);
      const s = safeParse(state);
      check('account 带 key 后账户面板可见', s.panelAccount !== 'none' && s.panelAccount !== null, state.slice(0, 180));
      check('account 无 CSP 违规', p.violations.length === 0, JSON.stringify(p.violations.slice(0, 2)));
      console.log('     panels: ' + s.panels + ' | keyText=' + s.keyText + ' | balance=' + s.balText);
      await p.close();
    } else {
      check('account 测试（跳过：未提供 key 文件）', false, 'no key');
    }

    // 4) upgrade-success 徽章（读 sessionStorage 'vibedollar_plan'，不是 URL 参数）
    p = await openPage('https://vibedollar.net/upgrade-success.html',
      `try{sessionStorage.setItem('vibedollar_plan','pro');}catch(e){}`);
    state = await p.eval(`(function(){var b=document.getElementById('plan-badge-wrap');return JSON.stringify({display:b?getComputedStyle(b).display:null, text:(b||{}).textContent})})()`);
    check('upgrade-success 徽章可见', safeParse(state).display !== 'none', state);
    check('upgrade-success 无 CSP 违规', p.violations.length === 0, JSON.stringify(p.violations.slice(0, 2)));
    await p.close();
  } finally { chrome.kill(); }
  const failed = results.filter((r) => !r.ok);
  console.log(`\n共 ${results.length} 项，失败 ${failed.length}`);
  process.exit(failed.length ? 1 : 0);
})();
