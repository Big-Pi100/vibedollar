#!/usr/bin/env node
/**
 * account.js 状态机单测（Node + 轻量 fake DOM, 零网络）。
 *
 * 覆盖:
 *   1. init 读取 ?plan=pro → 预选 Pro 档位
 *   2. 注册: vibe_register(email) → 进入验证步
 *   3. 验证: vibe_verify(email, code) → api_key 写入 sessionStorage, 进入账户步
 *   4. 账户: vibe_balance 渲染 tier/credit/quota
 *   5. Creem 支付: POST /creem/checkout {plan, api_key, email} → 顶级跳转
 *   6. 微信支付: POST /api/pay/native → 渲染二维码 + 轮询成功 → 刷新账户
 *   7. 退出登录: 清 sessionStorage, 回到注册步
 *
 * 运行: node scripts/test_account_flow.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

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

// ── Fake DOM 元素 ─────────────────────────────────────────────────
function makeElement(id) {
  var el = {
    id: id,
    value: '',
    textContent: '',
    innerHTML: '',
    disabled: false,
    style: {},
    dataset: {},
    _listeners: {},
    _classes: new Set(),
    _attrs: {},
    classList: {
      add: (c) => el._classes.add(c),
      remove: (c) => el._classes.delete(c),
      toggle: (c, force) => {
        if (force === undefined) {
          el._classes.has(c) ? el._classes.delete(c) : el._classes.add(c);
        } else if (force) {
          el._classes.add(c);
        } else {
          el._classes.delete(c);
        }
      },
      contains: (c) => el._classes.has(c),
    },
    addEventListener(ev, fn) {
      el._listeners[ev] = fn;
    },
    getAttribute(name) {
      return el._attrs[name] || null;
    },
    setAttribute(name, v) {
      el._attrs[name] = String(v);
    },
    click() {
      const fn = el._listeners['click'];
      if (fn) {
        // 真实 DOM: this=元素, 事件对象含 preventDefault
        return fn.call(el, { preventDefault() {} });
      }
    },
    keydown(key) {
      const fn = el._listeners['keydown'];
      if (fn) {
        return fn.call(el, { key: key });
      }
    },
    appendChild() {},
    removeChild() {},
    select() {},
  };
  return el;
}

// ── Fake 环境 ─────────────────────────────────────────────────────
function buildSandbox(overrides) {
  const elements = new Map();
  const getEl = (id) => {
    if (!elements.has(id)) {
      elements.set(id, makeElement(id));
    }
    return elements.get(id);
  };

  const stepEls = [1, 2, 3, 4].map((n) => {
    const e = makeElement('step-' + n);
    e._attrs['data-step'] = String(n);
    return e;
  });
  const planEls = ['starter', 'pro', 'welcome_credit'].map((p) => {
    const e = makeElement('plan-' + p);
    e._attrs['data-plan'] = p;
    return e;
  });
  const panelEls = ['panel-register', 'panel-verify', 'panel-account', 'panel-pay'].map((p) => {
    const e = makeElement(p);
    e.style.display = 'none';
    return e;
  });
  // Top Up 快捷预设按钮（data-cny / data-usd）
  // 2026-09-10 分币种: 人民币快捷档不再与美元档挂钩 (旧 ¥36/72/144/360/720 是
  // "$5/10/20/50/100 × 7.2" 的汇率时代产物), 改为整数档 ¥50/100/200/500/1000
  const PRESET_CNY = [50, 100, 200, 500, 1000];
  const PRESET_USD = [5, 10, 20, 50, 100];
  const cnyPresetEls = [];
  const usdPresetEls = [];
  PRESET_CNY.forEach((cny) => {
    const e = makeElement('preset-cny-' + cny);
    e._attrs['data-cny'] = String(cny);
    cnyPresetEls.push(e);
    elements.set(e.id, e);
  });
  PRESET_USD.forEach((usd) => {
    const e = makeElement('preset-usd-' + usd);
    e._attrs['data-usd'] = String(usd);
    usdPresetEls.push(e);
    elements.set(e.id, e);
  });

  const store = new Map();
  const sessionStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
    clear: () => store.clear(),
  };

  const mcp = overrides.mcp || {
    calls: [],
    async initialize() {
      this.calls.push(['initialize']);
      return { protocolVersion: '2025-03-26' };
    },
    async callTool(name, args) {
      this.calls.push(['callTool', name, args]);
      if (name === 'vibe_register') {
        return { ok: true, status: 'pending', message: 'sent', email: args.email, error: '' };
      }
      if (name === 'vibe_verify') {
        return { ok: true, api_key: 'vibedollar_TESTKEY123', credit_usd: 0, tier: 'free', email: args.email, error: '' };
      }
      if (name === 'vibe_balance') {
        return {
          ok: true,
          api_key: 'vibedollar_TESTKEY123',
          credit_usd: 0,
          tier: 'free',
          status: 'active',
          quota: { vibe_knowledge: { used: 1, limit: 50, reset_in_days: 30 } },
          error: '',
        };
      }
      return { ok: false, error: 'unknown tool' };
    },
  };

  const fetchCalls = [];
  const fetchImpl = overrides.fetchImpl
    ? overrides.fetchImpl
    : async (url, init) => {
        fetchCalls.push({ url, init });
        const body = init && init.body ? JSON.parse(init.body) : {};
        if (url === 'https://mcp.vibedollar.net/creem/checkout') {
          return { ok: true, json: async () => ({ ok: true, url: 'https://checkout.creem.io/xyz' }) };
        }
        if (url === 'https://mcp.vibedollar.net/creem/checkout') {
          return { ok: true, json: async () => ({ ok: true, url: 'https://checkout.creem.io/xyz' }) };
        }
        if (url === 'https://mcp.vibedollar.net/pay/native') {
          return { ok: true, json: async () => ({ ok: true, out_trade_no: 'VD123', code_url: 'weixin://wxpay/bizpayurl?pr=abc' }) };
        }
        if (url.indexOf('https://mcp.vibedollar.net/pay/orders/') === 0) {
          return { ok: true, json: async () => ({ ok: true, status: 'SUCCESS', tier: 'starter', tier_applied: true, error: '' }) };
        }
        throw new Error('unexpected fetch: ' + url);
      };

  let qrText = null;
  function FakeQRCode(el, opts) {
    qrText = (opts && opts.text) || (typeof opts === 'string' ? opts : '');
  }
  FakeQRCode.CorrectLevel = { M: 1 };

  const sandbox = {
    console: console,
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    setInterval: setInterval,
    clearInterval: clearInterval,
    AbortController: AbortController,
    URLSearchParams: URLSearchParams,
    JSON: JSON,
    Object: Object,
    Array: Array,
    String: String,
    Number: Number,
    Math: Math,
    Date: Date,
    Promise: Promise,
    Error: Error,
    // 2026-09-10: account.js 用 VibeLang.t() 取文案 (浏览器里由 lang.js 提供),
    // 原测试沙箱没注入 → 整套用例在 T2 就 ReferenceError 失效。补最小桩:
    // 断言用到的少数 key 给真实英文, 其余回退 key 本身。
    VibeLang: {
      lang: 'en',
      t: function (k) {
        var MAP = {
          'ac.hide': 'Hide',
          'ac.show': 'Show',
          'ac.claimed': 'Claimed',
          'ac.onetime': 'One-time'
        };
        return MAP[k] || k;
      }
    },
    sessionStorage: sessionStorage,
    navigator: { clipboard: { writeText: async () => {} } },
    fetch: fetchImpl,
    QRCode: FakeQRCode,
    McpClient: function FakeClient(endpoint, opts) {
      this.endpoint = endpoint;
      this.opts = opts;
      Object.assign(this, mcp);
      this.initialize = mcp.initialize.bind(mcp);
      this.callTool = mcp.callTool.bind(mcp);
    },
    location: { search: overrides.search || '', href: '' },
    scrollTo: () => {},
    getElementById: getEl,
    addEventListener: () => {},
    readyState: 'complete',
  };
  sandbox.window = sandbox;
  sandbox.document = sandbox;
  // 2026-09-11: 沙箱此前没有 querySelector → 页面代码里任何一次单元素查询都会
  // 变成 TypeError 并被 loadBalance 的 catch 吞成 "Network error"。补上最小桩
  // (返回 null = 元件不存在, 与真实页面上找不到该卡片的语义一致)。
  sandbox.querySelector = () => null;
  sandbox.querySelectorAll = (sel) => {
    if (sel === '.step') return stepEls;
    if (sel === '.plan-card') return planEls;
    if (sel === '.panel') return panelEls;
    if (sel === '.preset-btn[data-cny]') return cnyPresetEls;
    if (sel === '.preset-btn[data-usd]') return usdPresetEls;
    return [];
  };
  // 绑定 plan-card/step/panel 元素到 getElementById 之外还要可通过 id 取到
  [].concat(stepEls, planEls, panelEls).forEach((e) => {
    if (!elements.has(e.id)) elements.set(e.id, e);
  });

  return { sandbox, getEl, mcp, fetchCalls, sessionStorage, getQrText: () => qrText, setQrText: (v) => (qrText = v) };
}

async function flush(n) {
  for (let i = 0; i < (n || 3); i++) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

const accountSrc = fs.readFileSync(path.join(__dirname, '..', 'site', 'js', 'account.js'), 'utf8');

async function main() {
  // ── T1: init 预选 ?plan=pro ─────────────────────────────────────
  console.log('T1: init reads ?plan=pro');
  {
    const env = buildSandbox({ search: '?plan=pro' });
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    const pro = env.getEl('plan-pro');
    assert(pro.classList.contains('selected'), 'pro plan-card selected');
    const starter = env.getEl('plan-starter');
    assert(!starter.classList.contains('selected'), 'starter not selected');
    // 无 api_key → 停在注册步
    assert(env.getEl('panel-register').style.display === 'block', 'register panel visible on first visit');
  }

  // ── T2: 注册 → 验证 → 账户 ─────────────────────────────────────
  console.log('T2: register -> verify -> account');
  {
    const env = buildSandbox({ search: '' });
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();

    env.getEl('reg-email').value = 'user@example.com';
    env.getEl('reg-send').click();
    await flush();
    const regCall = env.mcp.calls.find((c) => c[0] === 'callTool' && c[1] === 'vibe_register');
    assert(regCall && regCall[2].email === 'user@example.com', 'vibe_register called with email');
    assert(env.getEl('panel-verify').style.display === 'block', 'verify panel visible after register');
    assert(env.getEl('verify-email').textContent === 'user@example.com', 'verify-email shows address');

    env.getEl('verify-code').value = '123456';
    env.getEl('verify-btn').click();
    await flush();
    const verifyCall = env.mcp.calls.find((c) => c[0] === 'callTool' && c[1] === 'vibe_verify');
    assert(verifyCall && verifyCall[2].code === '123456', 'vibe_verify called with code');
    assert(env.sessionStorage.getItem('vibedollar_api_key') === 'vibedollar_TESTKEY123', 'api_key saved to sessionStorage');
    assert(env.getEl('panel-account').style.display === 'block', 'account panel visible');
    assert(env.getEl('key-onetime').style.display === 'block', 'one-time key box shown');
    assert(env.getEl('api-key-text').textContent === 'vibedollar_TESTKEY123', 'full key shown once');
    const balanceCall = env.mcp.calls.find((c) => c[0] === 'callTool' && c[1] === 'vibe_balance');
    assert(balanceCall, 'vibe_balance called for account view');
    assert(env.getEl('account-view').innerHTML.indexOf('Monthly claim allowance') !== -1, 'quota table rendered');
    // 2026-09-10 分币种: 账户视图应显示双钱包 + 结算币种
    assert(env.getEl('account-view').innerHTML.indexOf('Settlement currency') !== -1, 'settlement currency block rendered');
  }

  // ── T3: Creem 支付跳转 ──────────────────────────────────────────
  console.log('T3: Creem checkout redirect');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    env.sessionStorage.setItem('vibedollar_email', 'user@example.com');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    // 已有 key → 直接账户视图
    assert(env.getEl('panel-account').style.display === 'block', 'account panel visible with existing key');
    env.getEl('pay-creem').click();
    await flush();
    const call = env.fetchCalls.find((c) => c.url === 'https://mcp.vibedollar.net/creem/checkout');
    assert(call, 'POST /creem/checkout called');
    const body = call ? JSON.parse(call.init.body) : {};
    assert(body.api_key === 'vibedollar_ABC123', 'api_key sent in POST body');
    assert(body.plan === 'starter', 'default plan starter in body');
    assert(env.sandbox.location.href === 'https://checkout.creem.io/xyz', 'window.location.href set to checkout url');
  }

  // ── T4: 微信支付二维码 + 轮询成功 ───────────────────────────────
  console.log('T4: WeChat native + QR + poll success');
  {
    const env = buildSandbox({ search: '?plan=pro' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    assert(env.getEl('panel-pay').style.display === 'block', 'pay panel visible with key');

    env.getEl('pay-wechat').click();
    await flush(5);
    const native = env.fetchCalls.find((c) => c.url === 'https://mcp.vibedollar.net/pay/native');
    assert(native, 'POST /api/pay/native called');
    const nbody = native ? JSON.parse(native.init.body) : {};
    assert(nbody.tier === 'pro', 'tier=pro (from ?plan=) in native body');
    assert(env.getQrText() === 'weixin://wxpay/bizpayurl?pr=abc', 'QR rendered with code_url');
    // 轮询命中 SUCCESS → 提示成功
    await flush(5);
    assert(env.getEl('pay-msg').textContent.indexOf('Payment successful') !== -1, 'success message shown');
    // 刷新余额
    const balanceCalls = env.mcp.calls.filter((c) => c[0] === 'callTool' && c[1] === 'vibe_balance');
    assert(balanceCalls.length >= 2, 'vibe_balance refreshed after payment');
  }

  // ── T5: 退出登录 ────────────────────────────────────────────────
  console.log('T5: logout clears session');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('logout-btn').click();
    await flush();
    assert(env.sessionStorage.getItem('vibedollar_api_key') === null, 'api_key removed from sessionStorage');
    assert(env.getEl('panel-register').style.display === 'block', 'back to register step');
  }

  // ── T6: 老用户输入已有 key ──────────────────────────────────────
  console.log('T6: existing key path');
  {
    const env = buildSandbox({ search: '' });
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('existing-key-wrap').style.display = 'none';
    env.getEl('existing-key-submit').click();
    await flush();
    // 空 key → 错误提示
    assert(env.getEl('existing-msg').textContent.indexOf('Please paste') !== -1, 'empty key rejected');

    env.getEl('existing-key').value = 'vibedollar_OLDDDDD';
    env.getEl('existing-key-submit').click();
    await flush();
    assert(env.sessionStorage.getItem('vibedollar_api_key') === 'vibedollar_OLDDDDD', 'existing key saved');
    assert(env.getEl('panel-account').style.display === 'block', 'account view shown');
    assert(env.getEl('key-onetime').style.display === 'none', 'one-time box hidden for existing key');
  }

  // ── T7: 账户视图 api_key 掩码/完整切换 ──────────────────────────
  console.log('T7: api_key masked by default, Show toggles full key');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123456789');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    // 默认掩码 (前 8 位 + …), 不显示完整 key
    const masked = env.getEl('api-key-masked');
    assert(masked.textContent.indexOf('vibedoll') !== -1, 'masked key shows prefix');
    assert(masked.textContent.indexOf('…') !== -1, 'masked key uses ellipsis');
    assert(masked.textContent.indexOf('ABC123456789') === -1, 'full key not shown by default');
    // 点击 Show → 完整 key
    env.getEl('toggle-key-btn').click();
    await flush();
    assert(masked.textContent === 'vibedollar_ABC123456789', 'Show reveals full key');
    assert(env.getEl('toggle-key-btn').textContent === 'Hide', 'button flips to Hide');
    // 再次点击 → 恢复掩码
    env.getEl('toggle-key-btn').click();
    await flush();
    assert(masked.textContent.indexOf('…') !== -1, 'Hide restores mask');
    assert(env.getEl('toggle-key-btn').textContent === 'Show', 'button flips back to Show');
  }

  // ── T8: free 档 + 无余额 → 显示升级引导条 ───────────────────────
  console.log('T8: free tier upgrade hint shown/hidden');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_FREEKEY');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    // 默认 vibe_balance 返回 tier=free, credit=0 → 引导条显示
    assert(env.getEl('upgrade-hint').style.display === 'block', 'upgrade hint visible for free tier');
    // 点击引导条 → 去支付步
    env.getEl('upgrade-hint-btn').click();
    await flush();
    assert(env.getEl('panel-pay').style.display === 'block', 'upgrade hint navigates to pay step');
  }

  // ── T9: 微信支付成功后显示 “View my account” 按钮 ──────────────
  console.log('T9: WeChat success shows view-account button');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('pay-wechat').click();
    await flush(6);
    assert(env.getEl('view-account-btn').style.display === 'inline-block', 'view-account button shown after success');
    assert(env.getEl('recheck-btn').style.display === 'none', 'recheck button hidden after success');
    env.getEl('view-account-btn').click();
    await flush();
    assert(env.getEl('panel-account').style.display === 'block', 'view-account navigates to account step');
  }

  // ── T10: 微信充值 happy path ─────────────────────────────────────
  console.log('T10: WeChat topup -> native POST tier=topup amount_cents -> QR + poll');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('topup-cny').value = '36';
    env.getEl('pay-wechat-topup').click();
    await flush(5);
    const native = env.fetchCalls.find(
      (c) => c.url === 'https://mcp.vibedollar.net/pay/native' && JSON.parse(c.init.body).tier === 'topup'
    );
    assert(native, 'POST /pay/native called for topup');
    const nbody = native ? JSON.parse(native.init.body) : {};
    assert(nbody.tier === 'topup', 'tier=topup in native body');
    assert(nbody.amount_cents === 3600, 'amount_cents=3600 for ¥36');
    assert(nbody.api_key === 'vibedollar_ABC123', 'api_key sent in native body');
    assert(env.getQrText() === 'weixin://wxpay/bizpayurl?pr=abc', 'QR rendered with code_url');
    await flush(5);
    assert(env.getEl('pay-msg').textContent.indexOf('topped up') !== -1, 'topup success message shown');
  }

  // ── T11: 微信充值金额校验（越界/非整数/空 → 不发请求）────────────
  console.log('T11: WeChat topup amount validation rejects out-of-range');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    const nativeCalls = () => env.fetchCalls.filter((c) => c.url === 'https://mcp.vibedollar.net/pay/native').length;

    env.getEl('topup-cny').value = '0';
    env.getEl('pay-wechat-topup').click();
    await flush();
    assert(nativeCalls() === 0, 'no request for ¥0');
    assert(env.getEl('pay-msg').textContent.indexOf('¥1-¥1000') !== -1, 'range error shown for ¥0');

    env.getEl('topup-cny').value = '1001';
    env.getEl('pay-wechat-topup').click();
    await flush();
    assert(nativeCalls() === 0, 'no request for ¥1001');

    env.getEl('topup-cny').value = '1.5';
    env.getEl('pay-wechat-topup').click();
    await flush();
    assert(nativeCalls() === 0, 'no request for ¥1.5 (non-integer)');

    env.getEl('topup-cny').value = '';
    env.getEl('pay-wechat-topup').click();
    await flush();
    assert(nativeCalls() === 0, 'no request for empty amount');

    // 边界合法值 ¥1000 → 100000 分
    env.getEl('topup-cny').value = '1000';
    env.getEl('pay-wechat-topup').click();
    await flush();
    const native = env.fetchCalls.find(
      (c) => c.url === 'https://mcp.vibedollar.net/pay/native' && JSON.parse(c.init.body).tier === 'topup'
    );
    assert(native, 'request sent for ¥1000 (boundary valid)');
    const nbody = native ? JSON.parse(native.init.body) : {};
    assert(nbody.amount_cents === 100000, 'amount_cents=100000 for ¥1000');
  }

  // ── T12: Creem 充值 happy path（PWYW, 请求体不传金额）─────────────
  console.log('T12: Creem topup -> checkout POST plan=topup -> redirect');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('topup-usd').value = '5';
    env.getEl('pay-creem-topup').click();
    await flush();
    const call = env.fetchCalls.find((c) => c.url === 'https://mcp.vibedollar.net/creem/checkout');
    assert(call, 'POST /creem/checkout called for topup');
    const body = call ? JSON.parse(call.init.body) : {};
    assert(body.plan === 'topup', 'plan=topup in checkout body');
    assert(body.api_key === 'vibedollar_ABC123', 'api_key sent');
    assert(!('amount_cents' in body) && !('amount' in body), 'no amount in checkout body (PWYW)');
    assert(env.sandbox.location.href === 'https://checkout.creem.io/xyz', 'redirect to creem checkout');
    assert(env.sessionStorage.getItem('vibedollar_plan') === 'topup', 'vibedollar_plan stored for success page');
  }

  // ── T13: Creem 充值金额校验（越界/非法 → 不发请求）────────────────
  console.log('T13: Creem topup amount validation rejects out-of-range');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    const checkoutCalls = () => env.fetchCalls.filter((c) => c.url === 'https://mcp.vibedollar.net/creem/checkout').length;

    env.getEl('topup-usd').value = '0.5';
    env.getEl('pay-creem-topup').click();
    await flush();
    assert(checkoutCalls() === 0, 'no request for $0.5');
    assert(env.getEl('pay-msg').textContent.indexOf('$1-$200') !== -1, 'range error shown for $0.5');

    env.getEl('topup-usd').value = '201';
    env.getEl('pay-creem-topup').click();
    await flush();
    assert(checkoutCalls() === 0, 'no request for $201');

    env.getEl('topup-usd').value = '';
    env.getEl('pay-creem-topup').click();
    await flush();
    assert(checkoutCalls() === 0, 'no request for empty amount');

    // 小数合法 → 请求发出
    env.getEl('topup-usd').value = '10.5';
    env.getEl('pay-creem-topup').click();
    await flush();
    const call = env.fetchCalls.find((c) => c.url === 'https://mcp.vibedollar.net/creem/checkout');
    assert(call, 'request sent for $10.5 (decimal valid)');
  }

  // ── T14: ?plan=topup 跳转 → 支付步 + Top Up 区块高亮 ──────────────
  console.log('T14: ?plan=topup highlights topup block');
  {
    const env = buildSandbox({ search: '?plan=topup' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    assert(env.getEl('panel-pay').style.display === 'block', 'pay panel visible with ?plan=topup');
    assert(env.getEl('topup-block').classList.contains('selected'), 'topup block highlighted');
    assert(!env.getEl('plan-starter').classList.contains('selected'), 'starter not selected for topup');
    // 老按钮守卫: 点击 pay-wechat 时 state.plan=topup → 走充值流程
    env.getEl('topup-cny').value = '72';
    env.getEl('pay-wechat').click();
    await flush(5);
    const native = env.fetchCalls.find(
      (c) => c.url === 'https://mcp.vibedollar.net/pay/native' && JSON.parse(c.init.body).tier === 'topup'
    );
    assert(native, 'legacy pay-wechat routes to topup when plan=topup');
    const nbody = native ? JSON.parse(native.init.body) : {};
    assert(nbody.amount_cents === 7200, 'amount_cents=7200 for ¥72 via legacy button');
  }

  // ── T15: 快捷预设按钮仅填充输入框 ────────────────────────────────
  console.log('T15: preset buttons fill inputs only');
  {
    const env = buildSandbox({ search: '' });
    env.sessionStorage.setItem('vibedollar_api_key', 'vibedollar_ABC123');
    vm.runInNewContext(accountSrc, env.sandbox);
    await flush();
    env.getEl('preset-cny-500').click();
    assert(env.getEl('topup-cny').value === '500', 'wechat preset ¥500 fills cny input');
    env.getEl('preset-usd-100').click();
    assert(env.getEl('topup-usd').value === '100', 'creem preset $100 fills usd input');
    // 互不干扰, 且可再编辑
    env.getEl('topup-cny').value = '42';
    assert(env.getEl('topup-cny').value === '42', 'input remains editable after preset');
  }

  console.log('\nRESULT: ' + passed + ' passed, ' + failed + ' failed');
  process.exit(failed === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error('TEST CRASH:', e);
  process.exit(1);
});
