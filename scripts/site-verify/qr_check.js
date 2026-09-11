/**
 * QR 渲染验证（两种渲染器都要过）:
 *   默认(canvas): 现代浏览器走 canvas 分支
 *   --force-table: 先让 canvas 不可用, 逼出表格分支(被我们改造成 class + CSS 变量)
 * 渲染后截图 → OpenCV 反解 → 必须与 payload 一致, 且无 CSP 违规。
 *
 * 用法: node qr_check.js <payload> [pageUrl] [--force-table]
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const WebSocket = require(path.join(__dirname, 'node_modules', 'ws'));
const { freePort, watchdog } = require(path.join(__dirname, '_util.js'));

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
let PORT = 0;   // 运行时取空闲端口（见 _util.freePort）
const USER_DIR = path.join(__dirname, 'chrome-profile-qr2');
const args = process.argv.slice(2);
const FORCE_TABLE = args.includes('--force-table');
const rest = args.filter((a) => a !== '--force-table');
const PAYLOAD = rest[0] || 'weixin://wxpay/bizpayurl?pr=TESTPAYLOAD1234';
const PAGE = rest[1] || 'https://vibedollar.net/account.html';
const SHOT = FORCE_TABLE ? 'qr_table.png' : 'qr_canvas.png';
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

(async () => {
  fs.rmSync(USER_DIR, { recursive: true, force: true });
  PORT = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + USER_DIR, '--window-size=1280,1200', 'about:blank'], { stdio: 'ignore' });
  watchdog(180000, chrome, 'qr_check');
  const out = { payload: PAYLOAD, page: PAGE, renderer: FORCE_TABLE ? 'table(forced)' : 'canvas(default)' };
  try {
    for (let i = 0; i < 40; i++) { try { await httpJson('/json/version'); break; } catch (e) { await sleep(250); } }
    const t = await httpJson('/json/new?about:blank', 'PUT');
    const ws = new WebSocket(t.webSocketDebuggerUrl, { perMessageDeflate: false });
    await new Promise((r, j) => { ws.on('open', r); ws.on('error', j); });
    let seq = 0; const pending = new Map(); const violations = []; const exceptions = [];
    ws.on('message', (raw) => {
      const m = JSON.parse(raw);
      if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
      if (m.method === 'Log.entryAdded' && (m.params.entry.source === 'security' || /Refused to/i.test(m.params.entry.text || ''))) {
        violations.push((m.params.entry.text || '').slice(0, 200));
      }
      if (m.method === 'Runtime.exceptionThrown') exceptions.push(String((m.params.exceptionDetails.exception || {}).description || '').slice(0, 200));
    });
    const send = (method, params) => new Promise((r) => { const id = ++seq; pending.set(id, r); ws.send(JSON.stringify({ id, method, params: params || {} })); });
    await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable');
    if (FORCE_TABLE) {
      // qrcodejs 用 `typeof CanvasRenderingContext2D` 探测 canvas → 探测失败即走表格渲染器;
      // 只把这个全局抹掉(canvas 本身仍可用, 不影响 makeImage)。
      await send('Page.addScriptToEvaluateOnNewDocument', {
        source: `(function(){ try { window.CanvasRenderingContext2D = undefined; } catch(e){} })();`,
      });
    }
    await send('Page.navigate', { url: PAGE });
    await sleep(4000);

    const setup = `(function(){
      try {
      var d = document.createElement('div');
      d.id = 'qr-test';
      d.style.position = 'fixed'; d.style.left = '20px'; d.style.top = '20px';
      d.style.background = '#fff'; d.style.padding = '10px'; d.style.zIndex = '99999';
      document.body.appendChild(d);
      window.__qr = new QRCode(d, { text: ${JSON.stringify(PAYLOAD)}, width: 240, height: 240,
        colorDark: '#000000', colorLight: '#ffffff', correctLevel: QRCode.CorrectLevel.M });
      var tbl = d.querySelector('table'), cv = d.querySelector('canvas');
      var td = d.querySelector('td');
      var cs = td ? getComputedStyle(td) : null;
      var cvs = cv ? getComputedStyle(cv) : null;
      return JSON.stringify({
        table: !!tbl, tableClass: tbl ? tbl.className : null,
        canvas: !!cv, canvasW: cv ? cv.width : null,
        cells: d.querySelectorAll('td').length,
        innerStyleAttrs: d.querySelectorAll('#qr-test [style]').length,
        tdSize: cs ? (cs.width + ' x ' + cs.height) : null,
        tdBorder: cs ? cs.borderTopWidth : null,
        darkBg: d.querySelector('td.d') ? getComputedStyle(d.querySelector('td.d')).backgroundColor : null,
        lightBg: d.querySelector('td.l') ? getComputedStyle(d.querySelector('td.l')).backgroundColor : null,
        canvasDisplay: cvs ? cvs.display : null
      });
      } catch (e) { return JSON.stringify({ error: String(e && e.message || e) }); }
    })()`;
    const r = await send('Runtime.evaluate', { expression: setup, returnByValue: true });
    out.dom = r.result.result && r.result.result.value ? JSON.parse(r.result.result.value) : { evalError: JSON.stringify(r.result).slice(0, 300) };
    await sleep(400);

    const rect = await send('Runtime.evaluate', {
      expression: `(function(){var b=document.getElementById('qr-test').getBoundingClientRect();return JSON.stringify({x:b.x,y:b.y,width:b.width,height:b.height})})()`,
      returnByValue: true,
    });
    const clip = JSON.parse(rect.result.result.value);
    const shot = await send('Page.captureScreenshot', { format: 'png', clip: { x: clip.x, y: clip.y, width: clip.width, height: clip.height, scale: 2 } });
    fs.writeFileSync(path.join(__dirname, SHOT), Buffer.from(shot.result.data, 'base64'));
    out.screenshot = SHOT;
    out.violations = violations;
    out.exceptions = exceptions;
    ws.close();
    await httpJson('/json/close/' + t.id).catch(() => {});
  } finally { chrome.kill(); }
  console.log(JSON.stringify(out, null, 1));
})();
