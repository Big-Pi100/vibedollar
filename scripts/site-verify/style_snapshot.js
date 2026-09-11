/**
 * 计算样式快照：把每个元素的关键 computed style 抓下来，用于"改造前/后"对比。
 *
 * 用法: node style_snapshot.js <out.json> <url1> [url2 ...]
 * 强制 localStorage 语言=en 后再 reload，保证两次运行确定性（否则 geo-IP 会切中/英文）。
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
let PORT = 0;   // 运行时取空闲端口（见 _util.freePort）
const USER_DIR = path.join(__dirname, 'chrome-profile-style');

const PROPS = ['display', 'position', 'width', 'height',
  'marginTop', 'marginRight', 'marginBottom', 'marginLeft',
  'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft',
  'color', 'backgroundColor', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing',
  'textAlign', 'textTransform', 'opacity', 'borderTopWidth', 'borderTopStyle', 'borderTopColor',
  'borderRadius', 'flexDirection', 'flexWrap', 'justifyContent', 'alignItems', 'gap',
  'gridTemplateColumns', 'boxShadow', 'overflow', 'textDecorationLine', 'whiteSpace',
  'wordBreak', 'verticalAlign', 'minWidth', 'maxWidth', 'listStyleType'];

const SNAP = `(function () {
  var props = ${JSON.stringify(PROPS)};
  var els = document.querySelectorAll('body *');
  var out = [];
  for (var i = 0; i < els.length; i++) {
    var el = els[i];
    var cs = getComputedStyle(el);
    var vals = [];
    for (var p = 0; p < props.length; p++) vals.push(cs[props[p]]);
    out.push(el.tagName + '|' + (el.id || '') + '|' + (typeof el.className === 'string' ? el.className : '') + '|' + vals.join(','));
  }
  return out.join('\\n');
})()`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function httpJson(p, method) {
  return new Promise((res, rej) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: p, method: method || 'GET' }, (r) => {
      let b = '';
      r.on('data', (c) => (b += c));
      r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { res(b); } });
    });
    req.on('error', rej);
    req.end();
  });
}

async function snapshot(url) {
  const t = await httpJson('/json/new?about:blank', 'PUT');
  const ws = new WebSocket(t.webSocketDebuggerUrl, { perMessageDeflate: false });
  let seq = 0;
  const pending = new Map();
  const violations = [];
  await new Promise((r, j) => { ws.on('open', r); ws.on('error', j); });
  ws.on('message', (raw) => {
    const m = JSON.parse(raw);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Log.entryAdded' && (m.params.entry.source === 'security' || /Refused to/i.test(m.params.entry.text || ''))) {
      violations.push((m.params.entry.text || '').slice(0, 160));
    }
  });
  const send = (method, params) => new Promise((r) => { const id = ++seq; pending.set(id, r); ws.send(JSON.stringify({ id, method, params: params || {} })); });

  await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable');
  const jsErrors = [];
  ws.on('message', (raw) => {
    const m = JSON.parse(raw);
    if (m.method === 'Runtime.exceptionThrown') jsErrors.push(String((m.params.exceptionDetails.exception || {}).description || '').slice(0, 200));
    if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error' && m.params.entry.source !== 'security') {
      jsErrors.push((m.params.entry.text || '').slice(0, 200));
    }
  });
  // 每个新文档创建时就把语言钉死为 en（比 navigate→setItem→reload 更确定）
  await send('Page.addScriptToEvaluateOnNewDocument', {
    source: `try { localStorage.setItem('vibe-lang','en'); } catch (e) {}`,
  });
  await send('Page.navigate', { url });
  await sleep(6000);
  // 等字体就绪（否则 webfont/回退字体切换会让文本宽度抖动，干扰对比）
  await send('Runtime.evaluate', {
    expression: `document.fonts.ready.then(function(){ return document.fonts.size; })`,
    awaitPromise: true, returnByValue: true,
  });
  await sleep(2000);
  const fontInfo = await send('Runtime.evaluate', {
    expression: `JSON.stringify({loaded: document.fonts.size, inter: document.fonts.check('15px Inter'), family: getComputedStyle(document.body).fontFamily})`,
    returnByValue: true,
  });
  const r = await send('Runtime.evaluate', { expression: SNAP, returnByValue: true });
  const sig = r.result.result.value || '';
  ws.close();
  await httpJson('/json/close/' + t.id).catch(() => {});
  return { url, violations, jsErrors, fonts: JSON.parse(fontInfo.result.result.value), lines: sig.split('\n').filter(Boolean) };
}

(async () => {
  const out = process.argv[2];
  const urls = process.argv.slice(3);
  fs.rmSync(USER_DIR, { recursive: true, force: true });
  PORT = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + USER_DIR, '--window-size=1280,900', 'about:blank'], { stdio: 'ignore' });
  watchdog(180000, chrome, 'style_snapshot');
  const results = [];
  try {
    for (let i = 0; i < 40; i++) { try { await httpJson('/json/version'); break; } catch (e) { await sleep(250); } }
    for (const u of urls) {
      process.stderr.write('snapshot ' + u + '\n');
      results.push(await snapshot(u));
    }
  } finally { chrome.kill(); }
  fs.writeFileSync(out, JSON.stringify(results, null, 1), 'utf-8');
  console.log('pages=' + results.length + ' elements=' + results.reduce((a, r) => a + r.lines.length, 0)
    + ' violations=' + results.reduce((a, r) => a + r.violations.length, 0));
})();
