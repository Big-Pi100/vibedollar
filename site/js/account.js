/**
 * vibedollar 网页自助全流程 — 单页 4 步状态机。
 *
 * 流程（架构设计 §3.2）:
 *   A 注册(email → vibe_register) → B 验证(email+6位码 → vibe_verify, 拿 api_key)
 *   → C 账户(vibe_balance: tier/credit/quota) → D 支付(Creem 跳转 / 微信二维码+轮询)
 *
 * 安全红线（§3.4）:
 *   - api_key 只存 sessionStorage（关标签即清）, 不落 localStorage/URL/日志
 *   - 新注册成功后完整 key 只展示一次, 附复制按钮与保存提示
 *   - console 一律不打完整 key（maskKey 前 8 位）
 *   - Creem 传 key 用 POST body; account.html 已加 <meta name="referrer" content="no-referrer">
 *
 * 依赖: site/js/mcp-client.js（window.McpClient）; site/js/qrcode.min.js（window.QRCode, 仅微信支付）。
 */
(function () {
  'use strict';

  // ── 公网端点常量（均为对外公开入口, 不含内部地址/密钥）────────────────
  var MCP_ENDPOINT = 'https://mcp.vibedollar.net/mcp';
  var CREEM_CHECKOUT_URL = 'https://mcp.vibedollar.net/creem/checkout';
  var WECHAT_NATIVE_URL = 'https://mcp.vibedollar.net/pay/native';
  var WECHAT_ORDER_URL = 'https://mcp.vibedollar.net/pay/orders/';

  // ── 参数 ────────────────────────────────────────────────────────────
  var KEY_STORAGE = 'vibedollar_api_key';
  var EMAIL_STORAGE = 'vibedollar_email';
  var POLL_INTERVAL_MS = 3000; // 微信轮询间隔
  var POLL_MAX_COUNT = 100; // 最多 100 次 ≈ 5 分钟
  var RESEND_COOLDOWN_SEC = 60; // 验证码重发冷却
  var PLANS = {
    starter: { name: 'Starter', price: '$19/mo' },
    pro: { name: 'Pro', price: '$79/mo' },
    welcome_credit: { name: 'Welcome Credit', price: '$1.00' },
    topup: { name: 'Wallet Top Up', price: '$1 – $200' },
  };
  var VALID_PLANS = Object.keys(PLANS);

  // ── Top Up 常量（与后端 payment/config.py / creem_payment/config.py 对齐）──
  var TOPUP_PRESETS = [5, 10, 20, 50, 100]; // 美元快捷预设（仅填充输入框，非固定档位）
  var WECHAT_TOPUP_MIN_CNY = 1; // 微信最低 ¥1
  var WECHAT_TOPUP_MAX_CNY = 1000; // 微信最高 ¥1000
  var CREEM_TOPUP_MIN_USD = 1; // Creem 最低 $1
  var CREEM_TOPUP_MAX_USD = 200; // Creem 最高 $200
  // 注: 档位人民币价格是**定档**(¥99/¥399, 由支付网关决定), 前端不换算;
  // 原先这里的 CNY_PER_USD 常量从未被使用, 2026-09-10 删除。

  // ── 状态 ────────────────────────────────────────────────────────────
  var state = {
    step: 1, // 1 注册 | 2 验证 | 3 账户 | 4 支付
    email: sessionStorage.getItem(EMAIL_STORAGE) || '',
    apiKey: sessionStorage.getItem(KEY_STORAGE) || '',
    plan: 'starter',
    keyShownOnce: false,
    keyVisible: false, // 账户视图里完整 key 是否展开显示（默认掩码）
    resendTimer: null,
    resendRemain: 0,
    pollTimer: null,
    pollCount: 0,
    pollOutTradeNo: '',
    paying: false,
    pendingTopup: false, // 当前轮询订单是否为钱包充值（决定成功文案）
    freshKey: null, // 刚验证成功拿到的 key（一次性展示用）
    jumpToPay: false, // 从 pricing 页 ?plan= 跳转时, 拿到 key 后直达支付步
  };

  var mcp = null;
  if (typeof window.McpClient === 'function') {
    mcp = new window.McpClient(MCP_ENDPOINT, {
      headers: function () {
        var h = {};
        var key = sessionStorage.getItem(KEY_STORAGE);
        if (key) {
          h['Authorization'] = 'Bearer ' + key;
        }
        return h;
      },
    });
  }

  // ── 工具函数 ────────────────────────────────────────────────────────
  function $(id) {
    return document.getElementById(id);
  }

  function maskKey(key) {
    var k = String(key || '');
    if (k.length <= 8) {
      return k;
    }
    return k.slice(0, 8) + '…';
  }

  /** 账户视图：切换完整 key / 掩码显示（完整 key 仅在用户主动点击时展示）。 */
  function toggleKeyVisible() {
    state.keyVisible = !state.keyVisible;
    var maskedEl = $('api-key-masked');
    var toggleBtn = $('toggle-key-btn');
    var warnEl = $('key-visible-warn');
    if (maskedEl) {
      maskedEl.textContent = state.keyVisible ? state.apiKey : maskKey(state.apiKey);
    }
    if (toggleBtn) {
      toggleBtn.textContent = state.keyVisible ? VibeLang.t('ac.hide') : VibeLang.t('ac.show');
    }
    if (warnEl) {
      warnEl.hidden = !state.keyVisible;
    }
  }

  function escHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function showMsg(id, text, isError) {
    var el = $(id);
    if (!el) {
      return;
    }
    el.textContent = text;
    el.className = 'msg' + (isError ? ' err' : ' ok');
    el.style.display = 'block';
  }

  function clearMsg(id) {
    var el = $(id);
    if (el) {
      el.textContent = '';
      el.style.display = 'none';
    }
  }

  function setBtnBusy(btn, busy, busyText) {
    if (!btn) {
      return;
    }
    if (busy) {
      btn.dataset.origText = btn.textContent;
      btn.textContent = busyText || 'Working…';
      btn.disabled = true;
    } else {
      btn.textContent = btn.dataset.origText || btn.textContent;
      btn.disabled = false;
    }
  }

  function saveKey(key) {
    sessionStorage.setItem(KEY_STORAGE, key);
    state.apiKey = key;
  }

  function saveEmail(email) {
    sessionStorage.setItem(EMAIL_STORAGE, email);
    state.email = email;
  }

  // ── 步骤切换 ────────────────────────────────────────────────────────
  var PANELS = { 1: 'panel-register', 2: 'panel-verify', 3: 'panel-account', 4: 'panel-pay', 5: 'panel-recover' };

  function setStep(n) {
    state.step = n;
    Object.keys(PANELS).forEach(function (k) {
      var el = $(PANELS[k]);
      if (el) {
        el.style.display = String(k) === String(n) ? 'block' : 'none';
      }
    });
    var steps = document.querySelectorAll('.step');
    for (var i = 0; i < steps.length; i++) {
      var s = steps[i];
      var idx = parseInt(s.getAttribute('data-step'), 10);
      s.classList.toggle('active', idx === n);
      s.classList.toggle('done', idx < n);
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  // ── Step A: 注册 ────────────────────────────────────────────────────
  function handleRegister() {
    var emailInput = $('reg-email');
    var email = (emailInput && emailInput.value || '').trim();
    if (!isValidEmail(email)) {
      showMsg('reg-msg', 'Please enter a valid email address.', true);
      return;
    }
    if (!mcp) {
      showMsg('reg-msg', VibeLang.t('ac.clientfail'), true);
      return;
    }
    clearMsg('reg-msg');
    setBtnBusy($('reg-send'), true, 'Sending…');
    saveEmail(email);

    mcp
      .callTool('vibe_register', { email: email })
      .then(function (res) {
        if (res && res.ok) {
          showMsg('reg-msg', res.message || 'Verification code sent. Check your inbox.', false);
          $('verify-email').textContent = state.email;
          setStep(2);
          startResendCooldown();
        } else {
          var err = (res && res.error) || 'Registration failed.';
          showMsg('reg-msg', err, true);
          if (err.indexOf('already registered') !== -1) {
            // 已注册: 引导老用户直接输入已有 key
            $('have-key-toggle').style.display = 'inline-block';
          }
        }
      })
      .catch(function (err) {
        showMsg('reg-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy($('reg-send'), false);
      });
  }

  function isValidEmail(email) {
    return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email);
  }

  // ── Recover API key (2026-08-21: 丢 key 找回入口) ────────────────
  function handleRecoverSend() {
    var emailInput = $('recover-email');
    var email = (emailInput && emailInput.value || '').trim();
    if (!isValidEmail(email)) {
      showMsg('recover-msg', 'Please enter a valid email address.', true);
      return;
    }
    if (!mcp) {
      showMsg('recover-msg', VibeLang.t('ac.clientfail'), true);
      return;
    }
    clearMsg('recover-msg');
    clearMsg('recover-verify-msg');
    setBtnBusy($('recover-send'), true, 'Sending…');
    mcp
      .callTool('vibe_recover_key', { email: email })
      .then(function (res) {
        if (res && res.ok) {
          showMsg('recover-msg', res.message || 'Verification code sent. Check your inbox.', false);
          $('recover-code-wrap').style.display = 'block';
        } else {
          showMsg('recover-msg', (res && res.error) || 'Failed to send code.', true);
        }
      })
      .catch(function (err) {
        showMsg('recover-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy($('recover-send'), false);
      });
  }

  function handleRecoverVerify() {
    var email = ($('recover-email') && $('recover-email').value || '').trim();
    var code = ($('recover-code') && $('recover-code').value || '').trim();
    if (!/^\d{6}$/.test(code)) {
      showMsg('recover-verify-msg', 'Please enter the 6-digit code.', true);
      return;
    }
    if (!mcp) {
      showMsg('recover-verify-msg', VibeLang.t('ac.clientfail'), true);
      return;
    }
    clearMsg('recover-verify-msg');
    setBtnBusy($('recover-verify-btn'), true, 'Verifying…');
    mcp
      .callTool('vibe_recover_verify', { email: email, code: code })
      .then(function (res) {
        if (res && res.ok) {
          showMsg('recover-verify-msg', res.message || 'API key sent to your email.', false);
        } else {
          showMsg('recover-verify-msg', (res && res.error) || 'Verification failed.', true);
        }
      })
      .catch(function (err) {
        showMsg('recover-verify-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy($('recover-verify-btn'), false);
      });
  }

  // ── Step B: 验证 ────────────────────────────────────────────────────
  function handleVerify() {
    var code = ($('verify-code') && $('verify-code').value || '').trim();
    if (!/^\d{6}$/.test(code)) {
      showMsg('verify-msg', 'Please enter the 6-digit code.', true);
      return;
    }
    if (!mcp) {
      showMsg('verify-msg', VibeLang.t('ac.clientfail'), true);
      return;
    }
    clearMsg('verify-msg');
    setBtnBusy($('verify-btn'), true, 'Verifying…');

    mcp
      .callTool('vibe_verify', { email: state.email, code: code })
      .then(function (res) {
        if (res && res.ok && res.api_key) {
          saveKey(res.api_key);
          state.freshKey = res.api_key;
          showMsg('verify-msg', 'Verified. Your API key is ready.', false);
          showAccountView();
        } else {
          var err = (res && res.error) || 'Verification failed.';
          showMsg('verify-msg', err, true);
          if (err.indexOf('already registered') !== -1) {
            $('have-key-toggle').style.display = 'inline-block';
          }
        }
      })
      .catch(function (err) {
        showMsg('verify-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy($('verify-btn'), false);
      });
  }

  function handleResend() {
    if (state.resendRemain > 0) {
      return;
    }
    if (!mcp) {
      return;
    }
    setBtnBusy($('resend-btn'), true, 'Sending…');
    mcp
      .callTool('vibe_register', { email: state.email })
      .then(function (res) {
        if (res && res.ok) {
          showMsg('verify-msg', res.message || 'A new code has been sent.', false);
        } else {
          showMsg('verify-msg', (res && res.error) || 'Failed to resend.', true);
        }
      })
      .catch(function (err) {
        showMsg('verify-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy($('resend-btn'), false);
        startResendCooldown();
      });
  }

  function startResendCooldown() {
    if (state.resendTimer) {
      clearInterval(state.resendTimer);
    }
    state.resendRemain = RESEND_COOLDOWN_SEC;
    updateResendBtn();
    state.resendTimer = setInterval(function () {
      state.resendRemain -= 1;
      if (state.resendRemain <= 0) {
        clearInterval(state.resendTimer);
        state.resendTimer = null;
        state.resendRemain = 0;
      }
      updateResendBtn();
    }, 1000);
  }

  function updateResendBtn() {
    var btn = $('resend-btn');
    if (!btn) {
      return;
    }
    if (state.resendRemain > 0) {
      btn.disabled = true;
      btn.textContent = VibeLang.t('ac.resendt') + ' (' + state.resendRemain + 's)';
    } else {
      btn.disabled = false;
      btn.textContent = VibeLang.t('ac.verify.resend');
    }
  }

  // ── 老用户: 已有 key ────────────────────────────────────────────────
  function handleExistingKey() {
    var key = ($('existing-key') && $('existing-key').value || '').trim();
    if (!key) {
      showMsg('existing-msg', 'Please paste your API key.', true);
      return;
    }
    saveKey(key);
    showAccountView();
  }

  function toggleExistingKey() {
    var wrap = $('existing-key-wrap');
    if (wrap) {
      wrap.style.display = wrap.style.display === 'block' ? 'none' : 'block';
    }
  }

  // ── Step C: 账户视图 ────────────────────────────────────────────────
  function showAccountView() {
    var key = state.apiKey;
    if (!key) {
      setStep(1);
      return;
    }
    // 新注册/新输入 key 的一次性完整展示
    var oneTimeEl = $('key-onetime');
    var keyTextEl = $('api-key-text');
    if (state.freshKey && !state.keyShownOnce) {
      state.keyShownOnce = true;
      if (oneTimeEl) {
        oneTimeEl.style.display = 'block';
      }
      if (keyTextEl) {
        keyTextEl.textContent = state.freshKey;
      }
    } else {
      if (oneTimeEl) {
        oneTimeEl.style.display = 'none';
      }
    }
    // 账户视图里显示掩码 + 复制（默认掩码; 完整 key 需用户主动点 Show）
    state.keyVisible = false;
    var maskedEl = $('api-key-masked');
    if (maskedEl) {
      maskedEl.textContent = maskKey(key);
    }
    var toggleBtn = $('toggle-key-btn');
    if (toggleBtn) {
      toggleBtn.textContent = VibeLang.t('ac.show');
    }
    var keyWarnEl = $('key-visible-warn');
    if (keyWarnEl) {
      keyWarnEl.hidden = true;
    }
    setStep(3);
    loadBalance();
    // 从 pricing 页带着 ?plan= 跳转过来的老用户: 直接进入支付步
    if (state.jumpToPay) {
      setStep(4);
    }
  }

  function loadBalance() {
    var view = $('account-view');
    if (!mcp) {
      if (view) {
        view.innerHTML = '<div class="msg err">Client failed to initialize. Please reload the page.</div>';
      }
      return;
    }
    if (view) {
      view.innerHTML = '<div class="msg ok">' + VibeLang.t('ac.loading') + '…</div>';
    }
    mcp
      .callTool('vibe_balance', {})
      .then(function (res) {
        if (res && res.ok) {
          renderBalance(res);
        } else {
          var err = (res && res.error) || 'Failed to load account.';
          if (view) {
            view.innerHTML = '<div class="msg err">' + escHtml(err) + '</div>';
          }
        }
      })
      .catch(function (err) {
        if (view) {
          view.innerHTML = '<div class="msg err">Network error: ' + escHtml(err.message || err) + '</div>';
        }
      });
  }

  function renderBalance(res) {
    var view = $('account-view');
    if (!view) {
      return;
    }
    var tier = escHtml(res.tier || 'free');
    var status = escHtml(res.status || 'active');
    // 2026-09-10 晚: 双钱包 + 结算币种 (超量从结算币种对应的钱包扣)
    var wallets = res.wallets || {};
    var wUsd = wallets.usd || {};
    var wCny = wallets.cny || {};
    var settle = String(res.settlement_currency || 'usd').toLowerCase();
    var settleSrc = String(res.settlement_currency_source || 'default');
    var usdBal = Number(wUsd.balance || 0).toFixed(2);
    var cnyBal = Number(wCny.balance || 0).toFixed(2);
    var usdRate = Number(wUsd.over_price_per_1k || 0);
    var cnyRate = Number(wCny.over_price_per_1k || 0);

    // 2026-09-10 计费定稿: 主视图改为"领取额度"口径 (claim_quota), 旧 delivered quota 仅兜底
    var cq = res.claim_quota || {};
    var quotaHtml = '';
    if (cq.month_limit != null) {
      var curSym = String(cq.currency || settle).toLowerCase() === 'cny' ? '¥' : '$';
      var rate = Number(cq.over_price_per_1k || 0);
      quotaHtml =
        '<tr><td>Monthly claim allowance</td><td>' + escHtml(cq.month_used) + '</td><td>' +
        escHtml(cq.month_limit) + '</td><td>' + escHtml(rate > 0 ? curSym + rate + ' / 1,000 extra' : 'no overage') + '</td></tr>' +
        '<tr><td>Daily delivery cap</td><td>' + escHtml(cq.daily_used) + '</td><td>' +
        escHtml(cq.daily_cap) + '</td><td>carries over to next day</td></tr>';
    } else {
      var quota = res.quota || {};
      var qUsed = quota.used;
      if (qUsed == null) {
        quotaHtml = '<tr><td colspan="4" class="u-color-muted">No usage details available yet. Check back after your first claim.</td></tr>';
      } else {
        var qScope = escHtml(quota.scope || '');
        quotaHtml =
          '<tr><td>' + qScope + '</td><td>' + escHtml(qUsed) + '</td><td>' +
          escHtml(quota.limit == null ? '–' : (Number(quota.limit) === 0 ? 'Unlimited' : quota.limit)) +
          '</td><td>next month</td></tr>';
      }
    }

    var srcNote = settleSrc === 'user' ? 'chosen by you'
      : settleSrc === 'wallet' ? 'auto (only this wallet has credit)'
      : settleSrc === 'provider' ? 'auto (from your subscription channel)' : 'default';

    // 2026-09-12 owner 核对「这内容对吗」: 免费档 over_price_per_1k = 0 (billing.py
    // 「free 无超出 → 用尽即停」) —— 原实现无条件把 0 当单价印成
    // "$0 / 1,000 … ¥0 / 1,000", 既与下方表格的 "no overage" 自相矛盾,
    // 又暗示"超出额度还能 0 元继续领"。按档位分支: 有超量单价 → 印真实单价;
    // 无 → 明说额度用尽即暂停、不产生费用。
    var hasOver = usdRate > 0 || cnyRate > 0;
    var curLabel = settle.toUpperCase() + ' (' + escHtml(srcNote) + ')';
    var settleHtml = hasOver
      ? '<p class="u-margin-cbe20c">Leads beyond your monthly allowance are charged from the wallet of your settlement currency:' +
        ' <strong>$' + usdRate + ' / 1,000</strong> (USD wallet) or <strong>&yen;' + cnyRate + ' / 1,000</strong> (CNY wallet).' +
        ' Currently: <strong>' + curLabel + '</strong>.</p>'
      : '<p class="u-margin-cbe20c">Your tier has <strong>no overage</strong>: when the monthly allowance is used up,' +
        ' claiming pauses until the next month — nothing is charged and nothing is lost.' +
        ' Leads beyond the allowance are only sold on paid plans (Starter $5 / Pro $3.50 per 1,000 from the USD wallet;' +
        ' &yen;25 / &yen;18 per 1,000 from the CNY wallet).' +
        ' Currently: <strong>' + curLabel + '</strong>.</p>';
    settleHtml +=
      '<p class="u-margin-0-0-10px"><label for="curSel" class="u-font-size-4a5222">Charge overage in</label> ' +
      '<select id="curSel" class="u-padding-9a3a77">' +
      '<option value="">Auto (' + settle.toUpperCase() + ')</option>' +
      '<option value="usd">USD wallet (Creem)</option>' +
      '<option value="cny">CNY wallet (WeChat)</option>' +
      '</select> <span id="cur-msg" class="msg"></span></p>' +
      (hasOver ? ''
        : '<p class="u-color-muted u-margin-0">This setting only takes effect on a paid plan,' +
          ' where overage is charged from the wallet you pick here.</p>');

    view.innerHTML =
      '<div class="bal-grid">' +
      '<div class="bal-cell"><div class="bal-num">' + tier + '</div><div class="bal-label">Tier</div></div>' +
      '<div class="bal-cell"><div class="bal-num">$' + usdBal + '</div><div class="bal-label">USD wallet &middot; Creem</div></div>' +
      '<div class="bal-cell"><div class="bal-num">&yen;' + cnyBal + '</div><div class="bal-label">CNY wallet &middot; WeChat</div></div>' +
      '<div class="bal-cell"><div class="bal-num">' + status + '</div><div class="bal-label">Status</div></div>' +
      '</div>' +
      '<h3>Settlement currency</h3>' +
      settleHtml +
      '<h3>Monthly claim allowance</h3>' +
      '<p class="u-margin-cbe20c">A lead is billed when you first claim it; scoring, re-reading and exporting are free.</p>' +
      '<table class="quota"><thead><tr><th>What</th><th>Used</th><th>Limit</th><th>Beyond the limit</th></tr></thead>' +
      '<tbody>' + quotaHtml + '</tbody></table>';

    var sel = $('curSel');
    if (sel) {
      if (settleSrc === 'user') {
        sel.value = settle;
      }
      sel.addEventListener('change', function () {
        var val = sel.value;
        setMsg('cur-msg', 'Saving\u2026', false);
        mcp.callTool('vibe_set_currency', { currency: val })
          .then(function (r) { return (r && r.data) || r || {}; })
          .then(function (d) {
            if (d && d.ok === false) {
              setMsg('cur-msg', d.error || 'Failed to update', true);
              return;
            }
            setMsg('cur-msg', 'Settlement currency: ' + String(d.settlement_currency || '').toUpperCase(), false);
            loadBalance();
          })
          .catch(function (err) {
            setMsg('cur-msg', (err && err.message) || 'Failed to update', true);
          });
      });
    }

    // 2026-09-11: 原 Welcome Credit 卡片置灰逻辑已删除 —— 该产品 2026-08-30 起
    // 下单入口禁用、2026-09-10 在 Creem 侧归档, account.html 也不再渲染该卡片,
    // 这段代码只会白跑一次 DOM 查询 (且在无 querySelector 的环境里抛错)。

    // 已注册未支付边界: free 档且**两个钱包都没钱** → 显示升级引导条
    // (2026-09-10 分币种: 只看 credit_usd 会把"人民币钱包有钱"的账号误判为没充值)
    var isFree = !res.tier || res.tier === 'free';
    var hasCredit = Number(res.credit_usd || 0) > 0 || Number(res.credit_cny || 0) > 0;
    var upgradeHint = $('upgrade-hint');
    if (upgradeHint) {
      upgradeHint.style.display = isFree && !hasCredit ? 'block' : 'none';
    }
  }

  // ── Step D: 支付 ────────────────────────────────────────────────────
  function selectPlan(plan) {
    if (plan === 'free') {
      // Free 档注册即得 — 点击给选中态 + 提示 (state.plan='free' 仅视觉一致;
      // 付款按钮对 free 有保护, 见 payCreem/payWechat)
      state.plan = plan;
      var cards0 = document.querySelectorAll('.plan-card');
      for (var i = 0; i < cards0.length; i++) {
        cards0[i].classList.toggle('selected', cards0[i].getAttribute('data-plan') === 'free');
      }
      selectTopup(false);
      // 提示显示在卡片正下方 (#free-hint), 不用底部 #pay-msg (看不见)
      showMsg('free-hint', 'Free tier is yours at signup: 1,000 claimed leads / month (1,000/day). No payment needed; upgrade when you need more.', false);
      return;
    }
    if (VALID_PLANS.indexOf(plan) === -1) {
      return;
    }
    clearMsg('pay-msg');
    clearMsg('free-hint');
    state.plan = plan;
    var cards = document.querySelectorAll('.plan-card');
    for (var i = 0; i < cards.length; i++) {
      cards[i].classList.toggle('selected', cards[i].getAttribute('data-plan') === plan);
    }
    // topup 不是 plan-card, 单独高亮 Top Up 区块（互斥）
    selectTopup(plan === 'topup');
  }

  /** Top Up 区块选中态（与 plan-card 互斥; 主要用于 ?plan=topup 跳转展示）。 */
  function selectTopup(selected) {
    var block = $('topup-block');
    if (block) {
      block.classList.toggle('selected', !!selected);
    }
  }

  function payCreem() {
    if (state.plan === 'free') {
      showMsg('free-hint', 'Free tier needs no payment: it is yours at signup. Upgrade to Starter/Pro when you need more.', false);
      return;
    }
    if (state.plan === 'topup') {
      payCreemTopup(); // ?plan=topup 时老按钮走充值流程
      return;
    }
    if (state.paying) {
      return;
    }
    if (!requireApiKeyForPay()) {
      return;
    }
    clearMsg('pay-msg');
    var btn = $('pay-creem');
    setBtnBusy(btn, true, 'Creating checkout…');

    var payload = {
      plan: state.plan,
      api_key: state.apiKey,
      email: state.email || '',
    };

    fetch(CREEM_CHECKOUT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'omit',
      cache: 'no-store',
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return { ok: false, error: 'Unexpected response (HTTP ' + resp.status + ')' };
        });
      })
      .then(function (data) {
        if (data && data.ok && data.url) {
          // 顶级跳转不受 CORS 限制; 页面 no-referrer 防 key 经 Referrer 泄漏
          sessionStorage.setItem('vibedollar_plan', state.plan); // 供 upgrade-success.html 展示
          window.location.href = data.url;
        } else {
          showMsg('pay-msg', (data && data.error) || 'Failed to create checkout.', true);
        }
      })
      .catch(function (err) {
        showMsg('pay-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy(btn, false);
      });
  }

  function payWechat() {
    if (state.plan === 'free') {
      showMsg('free-hint', 'Free tier needs no payment: it is yours at signup. Upgrade to Starter/Pro when you need more.', false);
      return;
    }
    if (state.plan === 'topup') {
      payWechatTopup(); // ?plan=topup 时老按钮走充值流程
      return;
    }
    if (state.paying) {
      return;
    }
    if (!requireApiKeyForPay()) {
      return;
    }
    state.pendingTopup = false; // 订阅支付: 成功文案走订阅口径
    clearMsg('pay-msg');
    var btn = $('pay-wechat');
    setBtnBusy(btn, true, 'Creating order…');

    var payload = {
      api_key: state.apiKey,
      email: state.email || '',
      tier: state.plan,
    };

    fetch(WECHAT_NATIVE_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'omit',
      cache: 'no-store',
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return { ok: false, error: 'Unexpected response (HTTP ' + resp.status + ')' };
        });
      })
      .then(function (data) {
        if (data && data.ok && data.code_url) {
          state.paying = true;
          showMsg('pay-msg', 'Scan the QR code with WeChat to pay.', false);
          renderQr(data.code_url);
          startPolling(data.out_trade_no);
        } else {
          showMsg('pay-msg', (data && data.error) || 'Failed to create payment order.', true);
        }
      })
      .catch(function (err) {
        showMsg('pay-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy(btn, false);
      });
  }

  // ── Top Up: 自由金额钱包充值（微信人民币 / Creem 美元）────────────────
  /** 读取并校验微信充值金额（整数元 1~1000）, 返回人民币分; 非法返回 null（已提示）。 */
  function getTopupCnyCents() {
    var raw = ($('topup-cny') && $('topup-cny').value || '').trim();
    if (!raw) {
      showMsg('pay-msg', '请输入充值金额（¥1-¥1000）。', true);
      return null;
    }
    if (!/^\d+(\.\d+)?$/.test(raw)) {
      showMsg('pay-msg', '请输入有效的充值金额（整数元，¥1-¥1000）。', true);
      return null;
    }
    var cny = Number(raw);
    if (!Number.isInteger(cny)) {
      showMsg('pay-msg', '微信充值金额需为整数元（¥1-¥1000）。', true);
      return null;
    }
    if (cny < WECHAT_TOPUP_MIN_CNY || cny > WECHAT_TOPUP_MAX_CNY) {
      showMsg('pay-msg', '充值金额需在 ¥1-¥1000 之间。', true);
      return null;
    }
    return Math.round(cny * 100);
  }

  /** 读取并校验 Creem 充值金额（$1~$200, 可小数）; 非法返回 null（已提示）。 */
  function getTopupUsd() {
    var raw = ($('topup-usd') && $('topup-usd').value || '').trim();
    if (!raw) {
      showMsg('pay-msg', '请输入充值金额（$1-$200）。', true);
      return null;
    }
    if (!/^\d+(\.\d+)?$/.test(raw)) {
      showMsg('pay-msg', '请输入有效的充值金额（$1-$200）。', true);
      return null;
    }
    var usd = Number(raw);
    if (usd < CREEM_TOPUP_MIN_USD || usd > CREEM_TOPUP_MAX_USD) {
      showMsg('pay-msg', '充值金额需在 $1-$200 之间。', true);
      return null;
    }
    return usd;
  }

  /** 微信钱包充值: POST /pay/native {tier:"topup", amount_cents} → 二维码 + 轮询。 */
  function payWechatTopup() {
    if (state.paying) {
      return;
    }
    if (!requireApiKeyForPay()) {
      return;
    }
    var amountCents = getTopupCnyCents();
    if (amountCents === null) {
      return; // 越界/非法: 已提示, 不发请求
    }
    clearMsg('pay-msg');
    var btn = $('pay-wechat-topup');
    setBtnBusy(btn, true, 'Creating order…');

    var payload = {
      api_key: state.apiKey,
      email: state.email || '',
      tier: 'topup',
      amount_cents: amountCents,
    };

    fetch(WECHAT_NATIVE_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'omit',
      cache: 'no-store',
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return { ok: false, error: 'Unexpected response (HTTP ' + resp.status + ')' };
        });
      })
      .then(function (data) {
        if (data && data.ok && data.code_url) {
          state.paying = true;
          state.pendingTopup = true;
          showMsg('pay-msg', 'Scan the QR code with WeChat to pay.', false);
          renderQr(data.code_url);
          startPolling(data.out_trade_no);
        } else {
          showMsg('pay-msg', (data && data.error) || 'Failed to create payment order.', true);
        }
      })
      .catch(function (err) {
        showMsg('pay-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy(btn, false);
      });
  }

  /** Creem 钱包充值: POST /creem/checkout {plan:"topup"} → 跳转（金额由用户在 Creem 页面 PWYW 输入）。 */
  function payCreemTopup() {
    if (state.paying) {
      return;
    }
    if (!requireApiKeyForPay()) {
      return;
    }
    var usd = getTopupUsd();
    if (usd === null) {
      return; // 越界/非法: 已提示, 不发请求
    }
    clearMsg('pay-msg');
    var btn = $('pay-creem-topup');
    setBtnBusy(btn, true, 'Creating checkout…');

    // Creem PWYW: 金额由用户在 Creem checkout 页面输入, 请求体不传金额
    var payload = {
      plan: 'topup',
      api_key: state.apiKey,
      email: state.email || '',
    };

    fetch(CREEM_CHECKOUT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'omit',
      cache: 'no-store',
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return { ok: false, error: 'Unexpected response (HTTP ' + resp.status + ')' };
        });
      })
      .then(function (data) {
        if (data && data.ok && data.url) {
          sessionStorage.setItem('vibedollar_plan', 'topup'); // 供 upgrade-success.html 展示
          window.location.href = data.url;
        } else {
          showMsg('pay-msg', (data && data.error) || 'Failed to create checkout.', true);
        }
      })
      .catch(function (err) {
        showMsg('pay-msg', VibeLang.t('ac.neterr') + ' ' + (err && err.message ? err.message : err), true);
      })
      .finally(function () {
        setBtnBusy(btn, false);
      });
  }

  function fillTopupPresetCny(cny) {
    var el = $('topup-cny');
    if (el) {
      el.value = String(cny);
    }
  }

  function fillTopupPresetUsd(usd) {
    var el = $('topup-usd');
    if (el) {
      el.value = String(usd);
    }
  }

  /** 快捷预设按钮: 仅填充输入框, 非固定档位（用户可再编辑）。 */
  function bindTopupPresetButtons() {
    var cnyBtns = document.querySelectorAll('.preset-btn[data-cny]');
    for (var i = 0; i < cnyBtns.length; i++) {
      cnyBtns[i].addEventListener('click', function () {
        fillTopupPresetCny(this.getAttribute('data-cny'));
      });
    }
    var usdBtns = document.querySelectorAll('.preset-btn[data-usd]');
    for (var j = 0; j < usdBtns.length; j++) {
      usdBtns[j].addEventListener('click', function () {
        fillTopupPresetUsd(this.getAttribute('data-usd'));
      });
    }
  }

  function renderQr(codeUrl) {
    var area = $('qr-area');
    if (!area) {
      return;
    }
    area.innerHTML = '';
    if (typeof window.QRCode !== 'function') {
      area.innerHTML = '<div class="msg err">QR library failed to load. Please reload the page.</div>';
      return;
    }
    try {
      /* global QRCode */
      new window.QRCode(area, {
        text: codeUrl,
        width: 220,
        height: 220,
        colorDark: '#000000',
        colorLight: '#ffffff',
        correctLevel: window.QRCode.CorrectLevel.M,
      });
    } catch (e) {
      area.innerHTML = '<div class="msg err">Failed to render QR code: ' + escHtml(e.message || e) + '</div>';
    }
  }

  function startPolling(outTradeNo) {
    stopPolling();
    state.pollOutTradeNo = outTradeNo;
    state.pollCount = 0;
    state.pollTimer = setInterval(function () {
      state.pollCount += 1;
      pollOnce(outTradeNo);
    }, POLL_INTERVAL_MS);
    pollOnce(outTradeNo);
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function pollOnce(outTradeNo) {
    fetch(WECHAT_ORDER_URL + encodeURIComponent(outTradeNo), {
      method: 'GET',
      credentials: 'omit',
      cache: 'no-store',
    })
      .then(function (resp) {
        return resp.json().catch(function () {
          return { ok: false, error: 'Unexpected response (HTTP ' + resp.status + ')' };
        });
      })
      .then(function (data) {
        // 服务端契约: ok===true 当且仅当 SUCCESS && tier_applied && !error
        if (data && data.ok) {
          stopPolling();
          state.paying = false;
          var successMsg = state.pendingTopup
            ? 'Payment successful — your wallet has been topped up.'
            : 'Payment successful — your tier and wallet have been updated.';
          state.pendingTopup = false;
          showMsg('pay-msg', successMsg, false);
          setBtnBusy($('pay-creem'), false);
          setBtnBusy($('pay-wechat'), false);
          $('recheck-btn').style.display = 'none';
          var viewBtn = $('view-account-btn');
          if (viewBtn) {
            viewBtn.style.display = 'inline-block';
          }
          loadBalance();
          return;
        }
        // v2.4: 服务端返回明确错误 (如 welcome_credit already claimed) → 立即显示, 停止轮询
        if (data && data.error) {
          stopPolling();
          state.paying = false;
          state.pendingTopup = false;
          setBtnBusy($('pay-creem'), false);
          setBtnBusy($('pay-wechat'), false);
          $('recheck-btn').style.display = 'none';
          var viewBtn2 = $('view-account-btn');
          if (viewBtn2) {
            viewBtn2.style.display = 'inline-block';
          }
          var isWelcomeClaimed = data.error.indexOf('already claimed') >= 0;
          if (isWelcomeClaimed) {
            showMsg('pay-msg', 'Welcome Credit has already been claimed — this one-time new-user credit is only available once. Your payment of ¥0.01 will not add credit.', true);
          } else {
            showMsg('pay-msg', 'Payment error: ' + escHtml(data.error), true);
          }
          loadBalance();
          return;
        }
        if (state.pollCount >= POLL_MAX_COUNT) {
          stopPolling();
          state.paying = false;
          setBtnBusy($('pay-creem'), false);
          setBtnBusy($('pay-wechat'), false);
          $('view-account-btn').style.display = 'none';
          showMsg(
            'pay-msg',
            'Still waiting for payment confirmation. If you already paid, click “Check again”.',
            true
          );
          $('recheck-btn').style.display = 'inline-block';
        }
      })
      .catch(function () {
        // 网络抖动不中断轮询; 到上限后给“重新查询”出口
        if (state.pollCount >= POLL_MAX_COUNT) {
          stopPolling();
          state.paying = false;
          setBtnBusy($('pay-creem'), false);
          setBtnBusy($('pay-wechat'), false);
          $('view-account-btn').style.display = 'none';
          showMsg('pay-msg', 'Could not reach the payment gateway. Click “Check again”.', true);
          $('recheck-btn').style.display = 'inline-block';
        }
      });
  }

  function requireApiKeyForPay() {
    if (state.apiKey) {
      return true;
    }
    showMsg('pay-msg', 'Please register or enter your API key first.', true);
    setStep(1);
    return false;
  }

  function goPay() {
    var viewBtn = $('view-account-btn');
    if (viewBtn) {
      viewBtn.style.display = 'none';
    }
    if (state.apiKey) {
      setStep(4);
    } else {
      showMsg('pay-msg', 'Please register or enter your API key first.', true);
      setStep(1);
    }
  }

  function recheckOrder() {
    $('recheck-btn').style.display = 'none';
    $('view-account-btn').style.display = 'none';
    if (!state.pollOutTradeNo) {
      showMsg('pay-msg', 'No pending order. Please start a new payment.', true);
      return;
    }
    showMsg('pay-msg', 'Checking payment status…', false);
    state.paying = false;
    state.pollCount = 0;
    state.pollTimer = setInterval(function () {
      state.pollCount += 1;
      pollOnce(state.pollOutTradeNo);
    }, POLL_INTERVAL_MS);
  }

  // ── 通用: 复制 / 退出 ───────────────────────────────────────────────
  function copyKey() {
    var key = state.apiKey;
    if (!key) {
      return;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(key).then(
        function () {
          flashCopy('Copied!');
        },
        function () {
          fallbackCopy(key);
        }
      );
    } else {
      fallbackCopy(key);
    }
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand('copy');
      flashCopy('Copied!');
    } catch (e) {
      flashCopy('Copy failed — please copy manually.');
    }
    document.body.removeChild(ta);
  }

  function flashCopy(text) {
    var el = $('copy-hint');
    if (el) {
      el.textContent = text;
      el.style.display = 'inline';
      setTimeout(function () {
        el.style.display = 'none';
      }, 2000);
    }
  }

  function logout() {
    stopPolling();
    sessionStorage.removeItem(KEY_STORAGE);
    sessionStorage.removeItem(EMAIL_STORAGE);
    sessionStorage.removeItem('vibedollar_plan');
    state.apiKey = '';
    state.email = '';
    state.freshKey = null;
    state.keyShownOnce = false;
    state.keyVisible = false;
    state.paying = false;
    state.pendingTopup = false;
    clearMsg('pay-msg');
    $('qr-area').innerHTML = '';
    $('recheck-btn').style.display = 'none';
    var viewBtn = $('view-account-btn');
    if (viewBtn) {
      viewBtn.style.display = 'none';
    }
    var keyWarnEl = $('key-visible-warn');
    if (keyWarnEl) {
      keyWarnEl.hidden = true;
    }
    var upgradeHint = $('upgrade-hint');
    if (upgradeHint) {
      upgradeHint.style.display = 'none';
    }
    $('reg-email').value = '';
    $('existing-key').value = '';
    $('have-key-toggle').style.display = 'inline-block';
    setStep(1);
  }

  // ── 初始化 ──────────────────────────────────────────────────────────
  function parsePlanParam() {
    var params = new URLSearchParams(window.location.search);
    var plan = params.get('plan');
    state.jumpToPay = params.has('plan');
    return VALID_PLANS.indexOf(plan) !== -1 ? plan : 'starter';
  }

  function bindEvents() {
    $('reg-send').addEventListener('click', handleRegister);
    $('reg-email').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        handleRegister();
      }
    });
    $('verify-btn').addEventListener('click', handleVerify);
    $('verify-code').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        handleVerify();
      }
    });
    $('resend-btn').addEventListener('click', handleResend);
    $('have-key-toggle').addEventListener('click', function (e) {
      e.preventDefault();
      toggleExistingKey();
    });
    $('existing-key-submit').addEventListener('click', handleExistingKey);
    $('existing-key').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        handleExistingKey();
      }
    });
    $('copy-key-btn').addEventListener('click', copyKey);
    var copyBtn2 = $('copy-key-btn-2');
    if (copyBtn2) {
      copyBtn2.addEventListener('click', copyKey);
    }
    var toggleBtn = $('toggle-key-btn');
    if (toggleBtn) {
      toggleBtn.addEventListener('click', toggleKeyVisible);
    }
    var upgradeHintBtn = $('upgrade-hint-btn');
    if (upgradeHintBtn) {
      upgradeHintBtn.addEventListener('click', goPay);
    }
    var viewAccountBtn = $('view-account-btn');
    if (viewAccountBtn) {
      viewAccountBtn.addEventListener('click', function () {
        setStep(3);
        loadBalance();
      });
    }
    $('logout-btn').addEventListener('click', logout);
    var goPayBtn = $('go-pay-btn');
    if (goPayBtn) {
      goPayBtn.addEventListener('click', goPay);
    }
    $('pay-creem').addEventListener('click', payCreem);
    $('pay-wechat').addEventListener('click', payWechat);
    $('pay-creem-topup').addEventListener('click', payCreemTopup);
    $('pay-wechat-topup').addEventListener('click', payWechatTopup);
    $('recheck-btn').addEventListener('click', recheckOrder);
    // Recover API key 绑定 (2026-08-21)
    var recoverToggle = $('recover-toggle');
    if (recoverToggle) {
      recoverToggle.addEventListener('click', function () { setStep(5); });
    }
    $('recover-send').addEventListener('click', handleRecoverSend);
    $('recover-verify-btn').addEventListener('click', handleRecoverVerify);
    var recoverBack = $('recover-back');
    if (recoverBack) {
      recoverBack.addEventListener('click', function () {
        setStep(1);
        clearMsg('recover-msg');
        clearMsg('recover-verify-msg');
        $('recover-code-wrap').style.display = 'none';
      });
    }
    bindTopupPresetButtons();
  }

  /** 套餐卡片点击绑定 — 独立于 mcp, 必须在 init 最前执行 (mcp 加载失败也能点卡)。 */
  function bindPlanCards() {
    var cards = document.querySelectorAll('.plan-card');
    for (var i = 0; i < cards.length; i++) {
      cards[i].addEventListener('click', function () {
        selectPlan(this.getAttribute('data-plan'));
      });
    }
  }

  function init() {
    // 卡片绑定不依赖 mcp: 即使 mcp-client 加载失败 (CDN 瞬时/网络), 套餐卡仍可点击
    bindPlanCards();
    if (!mcp) {
      var panels = document.querySelectorAll('.panel');
      for (var i = 0; i < panels.length; i++) {
        panels[i].style.display = 'block';
      }
      showMsg('reg-msg', 'Client library failed to load. Please reload the page.', true);
      return;
    }
    bindEvents();
    state.plan = parsePlanParam();
    selectPlan(state.plan);

    if (state.apiKey) {
      // 已有会话: 直接进账户视图（也可直接支付）
      showAccountView();
    } else {
      setStep(1);
    }
    // 初始化 MCP 会话（失败可稍后由首次调用重试）
    mcp.initialize().catch(function (err) {
      console.warn('[account] MCP initialize failed:', err && err.message ? err.message : err);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
