/**
 * 用无头 Chrome + CDP 检查线上页面：CSP 违规 / JS 异常 / 关键功能探针。
 *
 * 用法: node csp_browser_check.js <out.json> <url1> [url2 ...]
 * 依赖: 同目录 npm i ws
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
let PORT = 0;   // 运行时取空闲端口（见 _util.freePort）
const USER_DIR = path.join(__dirname, 'chrome-profile');

const PROBE = `JSON.stringify({
  lang: document.documentElement.getAttribute('data-lang'),
  theme: document.documentElement.getAttribute('data-theme'),
  vibeLang: typeof window.VibeLang,
  vibeTheme: typeof window.VibeTheme,
  langKeys: window.VibeLangTexts ? Object.keys(window.VibeLangTexts).length : -1,
  i18nTotal: document.querySelectorAll('[data-i18n]').length,
  i18nFilled: Array.from(document.querySelectorAll('[data-i18n]')).filter(function (e) { return e.textContent.trim() !== ''; }).length,
  langBtns: document.querySelectorAll('.vibe-lang-btn').length,
  panes: Array.from(document.querySelectorAll('.pane')).map(function (p) { return p.style.display || ''; }),
  scripts: Array.from(document.scripts).map(function (s) { return s.src ? s.src.replace(location.origin, '') : '[inline]'; })
})`;

function httpJson(urlPath, method) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: PORT, path: urlPath, method: method || 'GET' }, (res) => {
      let body = '';
      res.on('data', (c) => (body += c));
      res.on('end', () => {
        try { resolve(JSON.parse(body)); } catch (e) { resolve(body); }
      });
    });
    req.on('error', reject);
    req.end();
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForDevTools() {
  for (let i = 0; i < 40; i++) {
    try { return await httpJson('/json/version'); } catch (e) { await sleep(250); }
  }
  throw new Error('Chrome DevTools endpoint not reachable');
}

async function checkUrl(url) {
  const target = await httpJson('/json/new?about:blank', 'PUT');
  const ws = new WebSocket(target.webSocketDebuggerUrl, { perMessageDeflate: false });
  let seq = 0;
  const pending = new Map();
  const violations = [];
  const exceptions = [];
  const consoleErrors = [];
  const failedRequests = [];

  await new Promise((res, rej) => { ws.on('open', res); ws.on('error', rej); });
  ws.on('message', (raw) => {
    let m;
    try { m = JSON.parse(raw); } catch (e) { return; }
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === 'Log.entryAdded') {
      const e = m.params.entry;
      const text = (e.text || '') + ' ' + (e.url || '');
      if (e.source === 'security' || /Content Security Policy|Refused to/i.test(text)) {
        violations.push({ level: e.level, source: e.source, text: (e.text || '').slice(0, 300) });
      } else if (e.level === 'error') {
        consoleErrors.push((e.text || '').slice(0, 200));
      }
    } else if (m.method === 'Runtime.exceptionThrown') {
      const d = m.params.exceptionDetails || {};
      exceptions.push(((d.exception && (d.exception.description || d.exception.value)) || d.text || '').slice(0, 300));
    } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      consoleErrors.push((m.params.args || []).map((a) => a.value || a.description || '').join(' ').slice(0, 200));
    } else if (m.method === 'Network.loadingFailed') {
      failedRequests.push((m.params.errorText || '') + ' blocked=' + m.params.blockedReason);
    }
  });
  const send = (method, params) => new Promise((res) => {
    const id = ++seq;
    pending.set(id, res);
    ws.send(JSON.stringify({ id, method, params: params || {} }));
  });

  await send('Runtime.enable');
  await send('Log.enable');
  await send('Page.enable');
  await send('Network.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url });
  await sleep(4000);

  const probe = await send('Runtime.evaluate', { expression: PROBE, returnByValue: true });
  let probes = null;
  try { probes = JSON.parse(probe.result.result.value); } catch (e) { probes = { error: String(e) }; }

  const result = {
    url,
    violations,
    exceptions,
    consoleErrors,
    failedRequests,
    probes,
  };
  ws.close();
  await httpJson('/json/close/' + target.id).catch(() => {});
  return result;
}

(async () => {
  const out = process.argv[2];
  const urls = process.argv.slice(3);
  fs.rmSync(USER_DIR, { recursive: true, force: true });
  PORT = await freePort();
  const chrome = spawn(CHROME, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--remote-debugging-port=' + PORT,
    '--user-data-dir=' + USER_DIR,
    '--window-size=1280,900',
    'about:blank',
  ], { stdio: 'ignore' });
  watchdog(180000, chrome, 'csp_browser_check');

  const results = [];
  try {
    await waitForDevTools();
    for (const u of urls) {
      process.stderr.write('checking ' + u + '\n');
      results.push(await checkUrl(u));
    }
  } finally {
    chrome.kill();
  }
  fs.writeFileSync(out, JSON.stringify(results, null, 1), 'utf-8');
  const bad = results.filter((r) => r.violations.length || r.exceptions.length);
  console.log('pages=' + results.length + ' withViolationsOrExceptions=' + bad.length);
  for (const r of bad) {
    console.log('--- ' + r.url);
    r.violations.slice(0, 4).forEach((v) => console.log('   violation: ' + v.text));
    r.exceptions.slice(0, 4).forEach((v) => console.log('   exception: ' + v));
  }
})();
