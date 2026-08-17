#!/usr/bin/env node
/**
 * T05 前端静态安全断言（Node, 零网络）。
 *
 * 读 site/js/account.js + site/js/mcp-client.js + 两个 HTML, 断言:
 *   1. api_key 只存 sessionStorage, 不落 localStorage / URL / console / 日志
 *   2. 页面 no-referrer; Creem 传 key 走 POST body
 *   3. 无 eval / new Function / document.write / 内联注入
 *   4. XSS: 所有动态 innerHTML 插值均经过 escHtml
 *
 * 运行: node scripts/test_security.js
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const accountJs = fs.readFileSync(path.join(ROOT, 'site', 'js', 'account.js'), 'utf8');
const mcpClientJs = fs.readFileSync(path.join(ROOT, 'site', 'js', 'mcp-client.js'), 'utf8');
const accountHtml = fs.readFileSync(path.join(ROOT, 'site', 'account.html'), 'utf8');
const successHtml = fs.readFileSync(path.join(ROOT, 'site', 'upgrade-success.html'), 'utf8');

let passed = 0;
let failed = 0;
function assert(cond, msg) {
  if (cond) {
    passed += 1;
    console.log('  ok -', msg);
  } else {
    failed += 1;
    console.error('  FAIL -', msg);
  }
}

console.log('S1: api_key 只存 sessionStorage');
assert(!/localStorage\.(setItem|getItem|removeItem)/.test(accountJs), 'no localStorage usage in account.js');
assert(/sessionStorage\.setItem\(KEY_STORAGE/.test(accountJs), 'api_key saved to sessionStorage');
assert(!/localStorage/.test(mcpClientJs), 'no localStorage in mcp-client.js');

console.log('S2: api_key 不进 URL / console / 日志');
assert(!/api_key=/.test(accountJs), 'no api_key= in URL string');
assert(!/URLSearchParams\([^)]*api_key/.test(accountJs), 'no api_key via URLSearchParams');
assert(!/console\.(log|debug|info)\(/.test(accountJs), 'no console.log/debug/info (would leak)');
const consoleWarns = accountJs.match(/console\.warn\([^)]*\)/g) || [];
for (const w of consoleWarns) {
  assert(!/apiKey|api_key/.test(w), 'console.warn does not reference apiKey: ' + w.slice(0, 60));
}

console.log('S3: Creem 传 key 走 POST body, 页面 no-referrer');
assert(/api_key:\s*state\.apiKey/.test(accountJs), 'Creem/WeChat payload includes api_key');
assert(/body:\s*JSON\.stringify\(payload\)/.test(accountJs), 'key sent in POST body');
assert(/<meta name="referrer" content="no-referrer">/.test(accountHtml), 'account.html no-referrer');
assert(/<meta name="referrer" content="no-referrer">/.test(successHtml), 'upgrade-success.html no-referrer');

console.log('S4: 无 eval / new Function / document.write');
assert(!/eval\(/.test(accountJs), 'no eval in account.js');
assert(!/new Function/.test(accountJs), 'no new Function in account.js');
assert(!/document\.write/.test(accountJs), 'no document.write in account.js');
assert(!/eval\(/.test(mcpClientJs), 'no eval in mcp-client.js');

console.log('S5: XSS — 动态 innerHTML 必须 escape');
assert(/function escHtml/.test(accountJs), 'escHtml helper exists');
// 精确扫描: 含动态数据插值 (res.xxx / err / e.message) 的 innerHTML 行必须带 escHtml
const dynamicPatterns = [/\+ res\./, /\+ err\b/, /\+ escHtml\(err/, /escHtml\(e\.message/];
for (const pat of dynamicPatterns) {
  const lines = accountJs.split('\n').filter((ln) => ln.includes('innerHTML') && pat.test(ln));
  for (const ln of lines) {
    assert(/escHtml\(/.test(ln), 'dynamic innerHTML escaped: ' + ln.trim().slice(0, 80));
  }
}
// 所有渲染的 balance 字段均 escape
assert(/escHtml\(res\.tier/.test(accountJs), 'tier escaped');
assert(/escHtml\(res\.status/.test(accountJs), 'status escaped');
assert(/escHtml\(tool\)/.test(accountJs), 'quota tool escaped');
assert(/escHtml\(used\)/.test(accountJs), 'quota used escaped');
assert(/escHtml\(limit\)/.test(accountJs), 'quota limit escaped');
assert(/escHtml\(reset\)/.test(accountJs), 'quota reset escaped');
// 用户可控文本一律 textContent 而非 innerHTML
assert(/\.textContent\s*=\s*state\.email/.test(accountJs), 'verify-email uses textContent');
assert(/\.textContent\s*=\s*state\.freshKey/.test(accountJs), 'one-time key uses textContent');

console.log('S6: 完整 key 默认掩码, 仅主动点击展开');
assert(/state\.keyVisible = false/.test(accountJs), 'key masked by default');
assert(/function toggleKeyVisible/.test(accountJs), 'toggleKeyVisible implemented');
assert(/maskKey\(state\.apiKey\)/.test(accountJs), 'masked display uses maskKey');

console.log('\nRESULT: ' + passed + ' passed, ' + failed + ' failed');
process.exit(failed === 0 ? 0 : 1);
