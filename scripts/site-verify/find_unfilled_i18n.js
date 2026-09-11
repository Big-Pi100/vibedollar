/**
 * 找出 data-i18n 占位没被填充的元素（语言系统只填 map 里有定义的键）。
 * 用法: node find_unfilled_i18n.js <url>
 */
const http = require('http');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const TARGET = process.argv[2] || 'https://vibedollar.net/app.html';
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

(async () => {
  PORT = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + path.join(__dirname, 'chrome-profile-i18n'),
    '--window-size=1400,900', 'about:blank'], { stdio: 'ignore' });
  watchdog(120000, chrome, 'find_unfilled_i18n');
  try {
    for (let i = 0; i < 40; i++) { try { await httpJson('/json/version'); break; } catch (e) { await sleep(250); } }
    const t = await httpJson('/json/new?about:blank', 'PUT');
    const ws = new WebSocket(t.webSocketDebuggerUrl, { perMessageDeflate: false });
    let seq = 0; const pending = new Map();
    await new Promise((r, j) => { ws.on('open', r); ws.on('error', j); });
    ws.on('message', (raw) => { const m = JSON.parse(raw); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } });
    const send = (m, p) => new Promise((r) => { const id = ++seq; pending.set(id, r); ws.send(JSON.stringify({ id, method: m, params: p || {} })); });
    await send('Runtime.enable'); await send('Page.enable');
    await send('Page.addScriptToEvaluateOnNewDocument', { source: `try{localStorage.setItem('vibe-lang','en')}catch(e){}` });
    await send('Page.navigate', { url: TARGET });
    await sleep(5000);
    const expr = `(function(){
      var out = [];
      var els = document.querySelectorAll('[data-i18n]');
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        var k = el.getAttribute('data-i18n');
        var txt = (el.textContent || '').trim();
        if (!txt || txt === k) out.push((el.id || el.tagName) + ' -> ' + k + ' (text="' + txt.slice(0, 30) + '")');
      }
      return JSON.stringify({ total: els.length, unfilled: out });
    })()`;
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
    console.log(r.result.result.value);
    ws.close();
  } finally { chrome.kill(); }
})();
