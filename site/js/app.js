/**
 * vibedollar App — 产品描述 → 客户线索 自动筛选管道 (2026-09-06 重构)。
 *
 * 架构: 纯前端零后端改动 — 直连 MCP (mcp.vibedollar.net/mcp)。
 *   订阅后台积累候选 (lead_pool) → 工作台自动管道: 领取 → 用户评分引擎
 *   (自带 LLM key, 前端直连, prompt 可改) 自动分流:
 *     relevant   → vibe_submit_score 自动提交 (仅回传判定, 不产生费用) → 相关线索 tab
 *     irrelevant → 同样自动提交 rejected    → 回收 tab (可恢复)
 *   自动流水线: 领一批评一批, 批到池空/配额停。
 *
 * 后端契约: vibe_leads 领取即 sent (闸门); vibe_submit_score 只受理 sent;
 *   vibe_recover_lead (2026-09-06 新增) 把 rejected 恢复回 sent 重评。
 */
(function () {
  'use strict';

  var MCP_ENDPOINT = 'https://mcp.vibedollar.net/mcp';
  var KEY_STORAGE = 'vibedollar_api_key';
  var POLL_SUBS_MS = 30000;       // 订阅列表轮询
  var POLL_ANALYZE_MS = 60000;    // 新订阅分析中轮询(慢)
  var LEADS_PAGE = 20;

  var state = {
    apiKey: '',
    balance: null,
    subs: [],
    subTimer: null,
    curSub: null,        // 当前订阅 {id, product, ...}
    curStats: null,      // 后端库存 {new,sent,delivered,rejected}
    recycled: [],        // 管道判 irrelevant 已自动提交 (本次会话, 可恢复)
    deliveredHist: [],   // 历史交付 (vibe_delivered)
    loadError: false,
    // 2026-09-06 A (工作台缓存设计 docs/frontend-workbench-refresh-design-20260906.md):
    // 切订阅零重拉 — 每订阅缓存 + 视图状态; 仅首次打开/该订阅管道跑完/手动刷新才拉
    wbCache: {},         // [subId] -> {delivered, recycled, dState, rState, at}
    wbDelState: 'idle',  // 当前视图: idle|loading|ok|err
    wbRecState: 'idle',
    kwCache: {},         // [subId] -> {kw, subs, at} — 词表 tab 缓存 (变更即失效)
  };

  var mcp = null;

  // ── 工具 ─────────────────────────────────────────────
  function $(id) {
    return document.getElementById(id);
  }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function normUrl(u) {
    u = String(u || '');
    if (/^reddit:[A-Za-z0-9]+$/.test(u)) {
      return 'https://www.reddit.com/comments/' + u.slice(7);
    }
    return u;
  }
  function fmt(t) {
    return t ? String(t).slice(0, 16) : '—';
  }
  function T(key, vars) {
    return window.VibeLang ? window.VibeLang.t(key, vars) : key;
  }
  function setMsg(id, text, isErr) {
    var el = $(id);
    if (!el) return;
    el.textContent = text || '';
    el.className = 'msg' + (isErr ? ' err' : ' ok');
  }
  function clearMsg(id) {
    var el = $(id);
    if (el) el.className = 'msg';
  }
  function toast(text, kind) {
    var el = $('sub-msg');
    if (el) {
      el.textContent = text || '';
      el.className = 'msg ' + (kind === 'err' ? 'err' : 'ok');
      setTimeout(function () { el.className = 'msg'; }, 5000);
    }
  }
  function busy(btn, on, text) {
    if (!btn) return;
    if (on) {
      btn.dataset.orig = btn.textContent;
      btn.textContent = text || '…';
      btn.disabled = true;
    } else {
      btn.textContent = btn.dataset.orig || btn.textContent;
      btn.disabled = false;
    }
  }
  function sleep(ms) {
    return new Promise(function (res) { setTimeout(res, ms); });
  }
  function initMcp(attempt) {
    attempt = attempt || 1;
    mcp = new window.McpClient(MCP_ENDPOINT, {
      headers: function () {
        var h = {};
        if (state.apiKey) h['Authorization'] = 'Bearer ' + state.apiKey;
        return h;
      },
    });
    return mcp.initialize().catch(function (err) {
      if (attempt < 3) {
        return sleep(1500 * attempt).then(function () { return initMcp(attempt + 1); });
      }
      throw err;
    });
  }
  var MCP_CALL_TIMEOUT_MS = 60000; // mcp 请求兜底超时 — 防止管道永久锁死
  // ── MCP 调用 + 客户端速率节流 (2026-09-06 v3) ──────────
  // 后端限流: 滑动窗口按 tier (free 5 / starter 10 / pro 20 req 每 60s),
  // 所有鉴权工具共享。自动管道连批极易撞窗 — 但 UI 读取类工具
  // (list_subs/balance/delivered/rejected/keywords/subs…) 低频, 不应被
  // 管道占满的窗口拖住 (否则用户点任何界面都 sleep → "每个环节都卡")。
  // 方案: 前置节流只对管道密集工具生效; 其余直接放行 (撞限流由
  // 错误重试兜底 — 见 mcpCallOnce rate-limit 分支)。
  var MCP_RATE_WINDOW_MS = 60000;
  var MCP_RATE_LIMIT_BY_TIER = { free: 5, starter: 10, pro: 20 };
  // ── 统一限流预算 (2026-09-06 队列): 单一闸口在 mcpCallOnce — 所有调用都过 ──
  //   score(leads/submit — 队列评分) 硬上限 per tier (Q2: free2/starter6/pro14);
  //   ui(其余) 软上限 free2/starter3/pro4; 总量再留 margin ≤ limit-1。
  //   UI 稀疏不卡; 队列评分恒 ≤ 档位 → 两者合计不超服务端窗, 429 基本绝迹。
  var Q_SCORE_CAP = { free: 2, starter: 6, pro: 14 };
  var qTimes = [];   // {t, kind:'score'|'ui'} 本页近窗调用 (近似时序)

  function mcpRateLimitForTier() {
    var tier = (state.balance && state.balance.tier) || 'free';
    return MCP_RATE_LIMIT_BY_TIER[tier] || MCP_RATE_LIMIT_BY_TIER.free;
  }
  function qIsScore(name) { return name === 'vibe_leads' || name === 'vibe_submit_score'; }
  function qScoreCap() {
    var tier = (state.balance && state.balance.tier) || 'free';
    return Q_SCORE_CAP[tier] || Q_SCORE_CAP.free;
  }
  // 还需等待 ms (0=可发): 评分超档位硬上限 → 等同类出窗; 总量 ≥ limit-1 → 等最早出窗。
  // UI 类无独立上限 — 评分配额闲置时 UI 可用满余量 (登录/开订阅爆发不卡)。
  function qWaitMs(kind) {
    var now = Date.now();
    var times = [];
    for (var i = 0; i < qTimes.length; i++) {
      if (now - qTimes[i].t <= MCP_RATE_WINDOW_MS) times.push(qTimes[i]);
    }
    qTimes = times;
    var need = 0;
    if (kind === 'score') {
      var cap = qScoreCap();
      var same = [];
      qTimes.forEach(function (x) { if (x.kind === 'score') same.push(x.t); });
      if (same.length >= cap) {
        var idx = same.length - cap;
        if (idx >= 0) need = Math.max(need, MCP_RATE_WINDOW_MS - (now - same[idx]) + 60);
      }
    }
    var limit = mcpRateLimitForTier();
    if (qTimes.length >= limit - 1 && qTimes.length) {
      need = Math.max(need, MCP_RATE_WINDOW_MS - (now - qTimes[0].t) + 60);
    }
    return need;
  }
  async function qGate(kind) {
    var wait = qWaitMs(kind);
    while (wait > 0) {
      await sleep(Math.min(wait, 60000));
      wait = qWaitMs(kind);
    }
    qTimes.push({ t: Date.now(), kind: kind });
  }
  // 解析后端 rate limit 错误 → 需要等待的秒数 (0=无法解析)
  function mcpRateWaitFromErr(msg) {
    var m = String(msg || '').match(/rate limit exceeded\s*\((\d+)\s*req\/(\d+)s/);
    if (!m) return 0;
    return parseInt(m[2], 10) * 1000 + 200;
  }

  // ── MCP 并发池 (2026-09-06 B: 实测网络地板 ~1.2s/请求 — 全局串行 =
  // N 个独立动作线性叠加, 是"所有操作都卡"主因) ──────────
  // UI 读取类 (delivered/rejected/keywords/subs/health/list_subs/balance…)
  // 相互独立 → ≤3 并发大幅降总时延; 评分管道类 (leads/submit/recover) 由各自
  // await 顺序推进 (本就依赖链), 客户端节流仍防撞限流窗; 并发短爆发由
  // mcpCallOnce 的单次重试兜底 (撞 429 等窗一次即过)。
  var MCP_MAX_CONCURRENT = 3;
  var mcpQueue = [];
  var mcpActive = 0;

  function call(name, args) {
    return new Promise(function (resolve, reject) {
      mcpQueue.push({ name: name, args: args, resolve: resolve, reject: reject });
      mcpPump();
    });
  }
  function mcpPump() {
    while (mcpActive < MCP_MAX_CONCURRENT && mcpQueue.length) {
      var job = mcpQueue.shift();
      mcpActive++;
      mcpCallOnce(job.name, job.args, 0).then(function (r) {
        mcpActive--;
        job.resolve(r);
        mcpPump();
      }, function (e) {
        mcpActive--;
        job.reject(e);
        mcpPump();
      });
    }
  }

  async function mcpCallOnce(name, args, retry) {
    // 统一预算闸口 (2026-09-06): score/UI 均过 — 防服务端 429 (UI 读取不挤评分)
    await qGate(qIsScore(name) ? 'score' : 'ui');
    var timer = null;
    var timedOut = false;
    var timeoutP = new Promise(function (_, reject) {
      timer = setTimeout(function () {
        timedOut = true;
        reject(new Error('MCP call timeout (' + (MCP_CALL_TIMEOUT_MS / 1000) + 's)'));
      }, MCP_CALL_TIMEOUT_MS);
    });
    try {
      if (!mcp) await initMcp();
      var res = await Promise.race([
        mcp.callTool(name, args || {}),
        timeoutP,
      ]);
      return res || {};
    } catch (e) {
      var msg = (e && e.message) || '';
      var isNet = !timedOut && e && (e.name === 'McpTransportError' || /Failed to fetch|network|Network/i.test(msg));
      if (isNet && retry < 1) {
        await sleep(1200);
        return mcpCallOnce(name, args, retry + 1); // 任务内递归 — 不重排队
      }
      if (/rate limit exceeded/i.test(msg) && retry < 1) {
        // 客户端预算估算剩余; 多标签/外部占用 → 整窗
        var rw = qWaitMs(qIsScore(name) ? 'score' : 'ui');
        if (rw <= 0) rw = mcpRateWaitFromErr(msg) || MCP_RATE_WINDOW_MS;
        engLogLine('err', T('eng.rateWait', { s: Math.ceil(rw / 1000) }));
        await sleep(rw);
        return mcpCallOnce(name, args, retry + 1);
      }
      throw e;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  // ── 语言 (vibe 统一) ────────────────────────────────
  function applyLang() {
    if (!window.VibeLang) return;
    var map = [
      ['pgTitle', 'app.title'], ['pgTag', 'app.tagline'],
      ['authNeedKey', 'auth.needKey'], ['authDesc', 'auth.needKey'],
      ['authPasteLbl', 'auth.pasteKey'], ['auth-submit', 'auth.submitKey'],
      ['auth-register', 'auth.register'], ['subNewTitle', 'sub.new'],
      ['subNewDesc', 'sub.newDesc'], ['subDescLbl', 'sub.descLabel'],
      ['sub-desc-hint', 'sub.descHint'], ['sub-comp-lbl', 'sub.competitorKw'],
      ['sub-create', 'sub.create'], ['sideEyebrow', 'side.eyebrow'],
      ['sideNew', 'side.new'], ['sideLogout', 'top.logout'],
      ['subEmptyTitle', 'sub.empty'], ['wbTabRelatedLbl', 'wb.tabRelated'],
      ['wbTabRecycleLbl', 'wb.tabRecycle'],
      ['wbTabKwLbl', 'wb.tabKw'], ['wbTabSdLbl', 'wb.tabSd'],
      ['sideHealthLbl', 'health.nav'], ['sideHealthMeta', 'health.navMeta'],
      ['healthTitle', 'health.title'], ['healthDesc', 'health.desc'],
    ];
    map.forEach(function (pair) {
      var el = $(pair[0]);
      if (el) el.textContent = T(pair[1]);
    });
    $('sub-desc').placeholder = T('sub.descPh');
    document.title = T('app.title');
    renderTopStats();
  }

  window.onVibeLang = function () {
    applyLang();
    if (state.curSub) {
      renderWorkbenchHead();
      engRender(); // 语言切换后刷新引擎卡动态文案 (2026-09-06 审阅轻微项)
      if (wbTab === 'related') renderRelatedPane();
      else renderRecyclePane();
    }
    var hv = $('view-health');
    if (hv && hv.classList.contains('on')) renderHealth();
  };

  // ── 侧栏统计 ─────────────────────────────────────────
  function renderTopStats() {
    var el = $('sideStats');
    if (!el) return;
    if (!state.apiKey) { el.innerHTML = ''; return; }
    var b = state.balance || {};
    // 2026-09-10 计费定稿: 顶部额度格改为"本月领取额度" (claim_quota; 旧 quota 兜底)
    // 2026-09-10 晚 (分币种): 余额格显示**结算币种**钱包 (usd=Creem / cny=微信)
    var cq = b.claim_quota || {};
    var q = b.quota || {};
    var tier = esc(b.tier || 'free');
    var curCode = String(cq.currency || b.settlement_currency || 'usd').toLowerCase();
    var sym = curCode === 'cny' ? '¥' : '$';
    var walletBal = (cq.wallet != null) ? cq.wallet : b.credit_usd;
    var credit = Number(walletBal || 0).toFixed(2);
    var qUsed = cq.month_used != null ? cq.month_used : (q.used != null ? q.used : '–');
    var qLimit = cq.month_limit != null ? cq.month_limit : (q.limit != null ? q.limit : '–');
    var dayUsed = cq.daily_used != null ? cq.daily_used : '–';
    var dayCap = cq.daily_cap != null ? cq.daily_cap : '–';
    el.innerHTML =
      '<div class="side-stat"><div class="lbl">' + esc(T('top.tier')) + '</div><div class="val">' + tier + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('top.balance')) + ' (' + esc(curCode.toUpperCase()) + ')</div><div class="val">' + sym + credit + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('top.quota')) + '</div><div class="val">' + esc(qUsed) + '/' + esc(qLimit) + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('top.daily')) + '</div><div class="val">' + esc(dayUsed) + '/' + esc(dayCap) + '</div></div>';
  }

  // ── 视图切换 ─────────────────────────────────────────
  function showSkeleton(on) {
    var sk = $('skeleton');
    if (sk) sk.classList.toggle('on', !!on);
  }
  function showView(name) {
    ['auth', 'subs', 'wb', 'health'].forEach(function (v) {
      var el = $('view-' + v);
      if (el) el.classList.toggle('on', v === name);
    });
    var auth = name === 'auth';
    var sa = $('sideAuth'), sm = $('sideMain');
    if (sa) sa.style.display = auth ? '' : 'none';
    if (sm) sm.style.display = auth ? 'none' : '';
    // 导航高亮: health 页高亮侧栏「健康」; 其他页清除 (订阅高亮由 openWorkbench 管)
    var sh = $('sideHealth');
    if (sh) sh.classList.toggle('on', name === 'health');
    showSkeleton(false);
  }

  // ── Key 门 / 订阅管理 ────────────────────────────────
  var DASH_CACHE_KEY = 'vibedollar_app_dash';
  var DASH_CACHE_MS = 15000;

  function cachedDash() {
    try {
      var raw = sessionStorage.getItem(DASH_CACHE_KEY);
      if (!raw) return null;
      var c = JSON.parse(raw);
      if (c && c.t && (Date.now() - c.t) < DASH_CACHE_MS && c.subs) return c;
    } catch (e) { /* ignore */ }
    return null;
  }
  function storeDashCache() {
    try {
      sessionStorage.setItem(DASH_CACHE_KEY, JSON.stringify({
        t: Date.now(), balance: state.balance, subs: state.subs }));
    } catch (e) { /* ignore */ }
  }

  function gate() {
    var key = '';
    try { key = sessionStorage.getItem(KEY_STORAGE) || ''; } catch (e) { /* ignore */ }
    state.apiKey = key;
    if (!key) {
      showView('auth');
      applyLang();
      return;
    }
    wbRestore(); // 2026-09-06 B: 会话恢复工作台缓存 (F5 不重拉)
    var cached = cachedDash();
    if (cached) {
      state.balance = cached.balance || null;
      state.subs = cached.subs || [];
      showView('subs');
      applyLang();
      renderSubs();
      renderTopStats();
      refreshDashboard();
    } else {
      showView('auth');
      showSkeleton(true);
      refreshDashboard();
    }
  }

  function refreshDashboard() {
    initMcp().then(function () {
      return Promise.all([
        call('vibe_balance', {}).catch(function () { return null; }),
        call('vibe_list_subs', {}).catch(function () { return null; }),
      ]).then(function (rs) {
        var bal = rs[0], r = rs[1];
        if (bal && bal.ok) state.balance = bal;
        if (r && r.ok) {
          state.subs = (r.data && r.data.subscriptions) || [];
          state.loadError = false;
        } else {
          state.loadError = true;
        }
        storeDashCache();
        showView('subs');
        applyLang();
        renderSubs();
        renderTopStats();
        startSubTimer();
        // 2026-09-07: 登录即加载全局 LLM 引擎配置 (localStorage) + 渲染左栏状态
        engLoadCfg();
        renderSideEng();
      });
    }).catch(function (err) {
      showView('auth');
      applyLang();
      setMsg('auth-msg', T('net.failed') + ' — ' + ((err && err.message) || ''), true);
    });
  }

  function handleAuthSubmit() {
    var key = ($('auth-key') && $('auth-key').value || '').trim();
    if (!key) { setMsg('auth-msg', T('auth.needKey'), true); return; }
    state.apiKey = key;
    try { sessionStorage.setItem(KEY_STORAGE, key); } catch (e) { /* ignore */ }
    showSkeleton(true);
    initMcp().then(function () {
      return call('vibe_balance', {}).then(function (r) {
        if (r && r.ok) {
          state.balance = r;
          applyLang();
          refreshDashboard();
        } else {
          showSkeleton(false);
          setMsg('auth-msg', T('auth.invalid'), true);
          state.apiKey = '';
          try { sessionStorage.removeItem(KEY_STORAGE); } catch (e2) { /* ignore */ }
        }
      });
    }).catch(function (err) {
      showSkeleton(false);
      setMsg('auth-msg', T('net.failed') + ' — ' + ((err && err.message) || ''), true);
    });
  }

  function logout() {
    eng.stopReq = true;
    qStop(); // 2026-09-06 队列: 登出即停
    state.apiKey = '';
    state.subs = [];
    state.curSub = null;
    state.recycled = [];
    // 2026-09-06 A: 换账号须清工作台缓存 (subId 全局唯一但防串号残留)
    state.wbCache = {};
    state.kwCache = {};
    stopSubTimer();
    try {
      sessionStorage.removeItem(KEY_STORAGE);
      sessionStorage.removeItem(DASH_CACHE_KEY);
      // 2026-09-06 B: 清本账号工作台缓存持久化 (前缀 v = vibedollar_wbc_)
      var rem = [];
      for (var i = 0; i < sessionStorage.length; i++) {
        var k = sessionStorage.key(i);
        if (k && k.indexOf('vibedollar_wbc_') === 0) rem.push(k);
      }
      rem.forEach(function (k) { sessionStorage.removeItem(k); });
    } catch (e) { /* ignore */ }
    var ak = $('auth-key');
    if (ak) ak.value = '';
    setMsg('auth-msg', '');
    showView('auth');
    applyLang();
  }

  async function loadSubs(silent) {
    try {
      var r = await call('vibe_list_subs', {});
      if (r && r.ok) {
        state.subs = (r.data && r.data.subscriptions) || [];
        state.loadError = false;
        // 2026-09-06 队列 (Q5): list_subs 库存 → 每订阅 stats 缓存 (开订阅零拉取)
        state.subs.forEach(function (x) {
          if (x.stats) qStoreStats(x.id, x.stats);
        });
        storeDashCache();
        renderSubs();
      } else if (!silent) {
        state.loadError = true;
        renderSubs();
        toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      }
    } catch (e) {
      state.loadError = true;
      renderSubs();
      if (!silent) toast((e && e.message) || T('common.error'), 'err');
    }
  }

  function renderSubs() {
    var list = $('subList');
    if (!list) return;
    var count = state.subs.length;
    var sc = $('sub-subcount');
    if (sc) sc.textContent = count + ' ' + T('sub.count');
    var emptyEl = $('subEmpty');
    if (emptyEl) emptyEl.style.display = count ? 'none' : '';
    if (!count) {
      if (state.loadError) {
        list.innerHTML = '<div class="empty" style="padding:14px"><b>' + esc(T('net.failed')) + '</b>' +
          '<button class="btn sm" style="margin-top:8px" id="sub-retry">' +
          esc(T('common.retry')) + '</button></div>';
        var rb = $('sub-retry');
        if (rb) rb.addEventListener('click', function () {
          state.loadError = false;
          list.innerHTML = '<div class="empty" style="padding:14px"><b>' + esc(T('common.loading')) + '</b></div>';
          loadSubs(true);
        });
      } else {
        list.innerHTML = '<div class="empty" style="padding:14px"><b>' + esc(T('sub.empty')) + '</b></div>';
      }
      return;
    }
    list.innerHTML = state.subs.map(function (s) {
      var st = s.status === 'active' ? 'active' : (s.status === 'cancelled' ? 'cancelled' : 'pending');
      var stTxt = s.status === 'active' ? T('sub.active') : (s.status === 'cancelled' ? T('sub.cancelled') : T('sub.pending'));
      var newLeads = Number(s.new_leads || 0);
      var on = state.curSub && state.curSub.id === s.id ? ' on' : '';
      return '<button class="subnav-item' + on + '" data-sid="' + s.id + '">' +
        // 2026-09-06 布局: 产品名包 .p (CSS 2 行截断 — 长描述不再撑高卡片)
        '<span class="n-name"><span class="p">' + esc(s.product) + '</span>' +
        (newLeads > 0 && s.status === 'active' ? '<span class="n-new">' + newLeads + '</span>' : '') +
        '</span>' +
        '<span class="n-meta">' +
        '<span class="st ' + st + '">' + esc(stTxt) + '</span>' +
        '<span>' + esc(T('sub.newLeads')) + ': <b>' + newLeads + '</b></span>' +
        '</span></button>';
    }).join('');
    list.querySelectorAll('.subnav-item').forEach(function (card) {
      card.addEventListener('click', function () {
        var sid = Number(card.getAttribute('data-sid'));
        openWorkbench(sid);
      });
    });
  }

  function startSubTimer() {
    stopSubTimer();
    state.subTimer = setInterval(function () {
      if (!state.curSub) loadSubs(true);
    }, POLL_SUBS_MS);
  }
  function stopSubTimer() {
    if (state.subTimer) {
      clearInterval(state.subTimer);
      state.subTimer = null;
    }
  }

  async function handleCreateSub() {
    var desc = ($('sub-desc') && $('sub-desc').value || '').trim();
    var cn = (desc.match(/[\u4e00-\u9fff]/g) || []).length;
    var words = (desc.split(/\s+/).filter(function (w) { return /[A-Za-z0-9]/.test(w); })).length;
    if (cn < 20 && words < 20) {
      setMsg('sub-msg', T('sub.descTooShort'), true);
      return;
    }
    // 2026-09-08 F7 (无 key 策略): 评分/供需/词表全走用户 LLM — 无引擎配置
    // 建了订阅也是空转 (无词可搜/无供需可判), 先引导配置引擎
    if (!(eng.cfg && eng.cfg.key)) {
      setMsg('sub-msg', T('sub.needEng'), true);
      return;
    }
    clearMsg('sub-msg');
    var btn = $('sub-create');
    busy(btn, true, T('sub.creating'));
    try {
      var r = await call('vibe_subscribe', {
        product: desc,
        enable_competitor_kw: !!$('sub-comp').checked,
        track_type: 'outreach',
      });
      if (r && r.ok) {
        setMsg('sub-msg', T('sub.created'), false);
        $('sub-desc').value = '';
        await loadSubs(true);
        stopSubTimer();
        state.subTimer = setInterval(function () {
          if (!state.curSub) loadSubs(true);
        }, POLL_ANALYZE_MS);
        // 2026-09-08 F7b: 建好后自动补齐供需/初始词 (编排器 — 缺啥补啥)
        var fresh = null;
        state.subs.forEach(function (x) {
          if (x.id === r.subscription_id) fresh = x;
        });
        if (fresh) {
          toast(T('orch.creating'), 'ok');
          orchestrate(fresh).then(function (o) {
            if (o && (o.sd || o.kw)) {
              toast(T('orch.ready'), 'ok');
            }
          });
        }
      } else {
        var e = (r && r.error) || (r && r.error_en) || T('common.error');
        setMsg('sub-msg', esc(e), true);
        if (r && r.subscription_id) {
          toast(T('sub.dup') + ' (id=' + r.subscription_id + ')', 'err');
        }
      }
    } catch (e2) {
      setMsg('sub-msg', (e2 && e2.message) || T('common.error'), true);
    } finally {
      busy(btn, false);
    }
  }

  // ═══════════════════════════════════════════════════════
  // 评分引擎 (用户自有 LLM key — 2026-09-05, 全自动管道)
  // 设计: key + prompt 只存本浏览器 (sessionStorage); 前端直连用户
  // 自己的 LLM 厂商; 评分结果经 vibe_submit_score 自动回传 —
  //   relevant → delivered (免费) / irrelevant → rejected (回收可恢复)
  //   2026-09-10 计费定稿: 计费点是"领取"(vibe_leads), 评分/判定不产生费用
  // ═══════════════════════════════════════════════════════
  var ENG_KEY = 'vibedollar_eng_cfg';
  var eng = {
    cfg: null,       // {provider,key,model,url,proto,prompt}
    running: false,
    stopReq: false,  // Pause 请求 — 批间检查
  };

  // ── 评分请求组装 (2026-09-06 用户定稿 v3) ────────────
  //   SYS_CORE 固定契约 (代码内, 不可编辑 — 评分标准 + 输出格式与
  //     engHandleResp 解析 / vibe_submit_score 回传绑定)
  //   + [SUPPLY/DEMAND STRUCTURE] 动态注入 (sd_json 供需四段 — 唯一用户编辑面,
  //     工作台配置区四段文本 → vibe_sd_update 存后端)
  // 2026-09-06 (管线质量闭环 — 对齐营销判真 _JUDGE_SYS 语义): 原版把
  // "shows off / actively building / shares experience" 全判相关 → 广告战绩
  // 炫耀帖 ($70k ROAS 实据)、成熟卖家秀、竞品自荐涌入 delivered。改为信号
  // 判定: 只有"正在挣扎/主动求方案"(抱怨痛点/求推荐/找替代/问怎么做) 才算
  // 潜在客户; 纯分享/晒成果/广告/竞品自荐 → 低分 (与 lead_judge_sync 同口径)。
  var ENG_SYS_CORE =
    'You are a customer-research analyst. Given a product\'s supply/demand ' +
    'structure and a Reddit post, judge in three steps:\n' +
    'STEP 1 - Is the AUTHOR actively in the DEMAND-SIDE struggle RIGHT NOW? ' +
    'They are if the post expresses an unsolved need or active search: ' +
    'complaining about the pain, asking how to solve it, asking for ' +
    'recommendations, comparing alternatives, saying they tried things and ' +
    'they failed, or explicitly looking for a tool/service. Being merely ' +
    'IN the demand-side audience is NOT enough — the post must show current ' +
    'struggle or active seeking.\n' +
    'STEP 2 - Can this product\'s supply satisfy that need? Is the author\'s ' +
    'concrete situation exactly the scenario the product serves?\n' +
    'STEP 3 - Score.\n\n' +
    'RELEVANT (author actively struggling/seeking — potential customer), even if ' +
    'the post never mentions the product:\n' +
    '- complaint about the pain the product solves\n' +
    '- asking for advice/recommendations/tools to solve it\n' +
    '- comparing alternatives or saying current solution is too expensive/hard\n' +
    'NOT RELEVANT (mark 0-29 or 30-59):\n' +
    '- pure sharing / show-off: bragging about sales, ROAS, ad spend results, ' +
    'growth numbers ("$70k in sales", "$817k ROAS", "my app passed 3,500 users", ' +
    '"website went 78 to 8018 clicks") — author already has a working system, ' +
    'not an active buyer\n' +
    '- story/experience sharing with no current need (how I got customers, my journey)\n' +
    '- author BUILDING/selling a competing or similar tool (they are a peer, not a buyer)\n' +
    '- advertising, job posts, news, politics, pure entertainment\n' +
    '- tangential audience only (seeking community/emotional support, no need expressed)\n\n' +
    'SCORING (fixed, maps to billing by verdict):\n' +
    '  85-100 = active struggle + concrete need/ask expressed (strong prospect)\n' +
    '  60-84  = clearly in the struggle and seeking, need slightly implicit\n' +
    '  30-59  = borderline/tangential (some fit but no clear active need)\n' +
    '  0-29   = not relevant (sharing/show-off/ads/competitor/tangential)\n\n' +
    'OUTPUT (fixed contract — must not change):\n' +
    'Reply ONLY with a JSON array, one object per post, in the same order:\n' +
    '[{"verdict":"relevant|irrelevant","score":0-100,"reason":"one short line explaining author-prospect fit"}]';

  // ── LLM 引擎全局配置 (2026-09-07 用户: 全局配置放左栏 + 本地持久化) ──
  // key/provider/model 与订阅无关 → 存 localStorage (刷新/重开不丢,
  // 不上传云端); 供需四段仍 per-subscription 存后端。
  // 迁移: 旧 sessionStorage 配置 → localStorage (登录后不再重填)
  function engLoadCfg() {
    var raw = null;
    try {
      raw = localStorage.getItem(ENG_KEY);
      if (!raw) raw = sessionStorage.getItem(ENG_KEY); // 旧会话迁移
    } catch (e) { /* ignore */ }
    try {
      if (raw) eng.cfg = JSON.parse(raw);
    } catch (e) { eng.cfg = null; }
    // prompt 字段废弃 (供需是唯一编辑面) — 清理残留
    if (eng.cfg && eng.cfg.prompt) {
      delete eng.cfg.prompt;
      engSaveCfg(eng.cfg);
    }
    // 迁移后清 sessionStorage 旧键
    try {
      if (sessionStorage.getItem(ENG_KEY)) sessionStorage.removeItem(ENG_KEY);
    } catch (e) { /* ignore */ }
    return eng.cfg;
  }
  function engSaveCfg(c) {
    eng.cfg = c;
    try { localStorage.setItem(ENG_KEY, JSON.stringify(c)); } catch (e) { /* ignore */ }
  }

  // ── 供需四段 (用户唯一编辑面 — 配置区填充/读取) ──────
  function sdCurrent() {
    var sd = {};
    try {
      if (state.curSub && state.curSub.sd_json) sd = JSON.parse(state.curSub.sd_json) || {};
    } catch (e) { sd = {}; }
    return sd;
  }
  function sdFillForm() {
    var sd = sdCurrent();
    var map = { sdSupply: 'supply_side', sdDemand: 'demand_side',
      sdFriction: 'core_friction', sdPain: 'demand_pain' };
    Object.keys(map).forEach(function (id) {
      var el = $(id);
      if (el) el.value = sd[map[id]] || '';
    });
  }
  async function sdSubmit() {
    // 收集四段 → vibe_sd_update (后端持久化, 评分自动用新版)
    var g = function (id) { var el = $(id); return (el && el.value || '').trim(); };
    var payload = {
      supply_side: g('sdSupply'), demand_side: g('sdDemand'),
      core_friction: g('sdFriction'), demand_pain: g('sdPain'),
    };
    if (!state.curSub) return;
    try {
      var r = await call('vibe_sd_update', {
        subscription_id: state.curSub.id,
        supply_side: payload.supply_side, demand_side: payload.demand_side,
        core_friction: payload.core_friction, demand_pain: payload.demand_pain,
      });
      if (r && r.ok) {
        if (state.curSub) state.curSub.sd_json = JSON.stringify(r.sd_json || payload);
        toast(T('eng.sdSaved'), 'ok');
        var st = $('sdStatus');
        if (st) {
          st.textContent = '✓ ' + new Date().toLocaleTimeString();
          st.style.color = 'var(--ok-fg)';
        }
        return true;
      }
      toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      return false;
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
      return false;
    }
  }

  // ── 厂商预设表 (2026-09-05, 源自 pi-ai 厂商图谱 — 单 API key 可浏览器直连) ──
  // proto: openai = chat/completions (Bearer) / anthropic = messages (x-api-key)
  //        google = generateContent (x-goog-api-key)
  var ENG_PROVIDERS = [
    // OpenAI 兼容系 (Bearer, POST {base}/chat/completions)
    { id: 'deepseek', name: 'DeepSeek', proto: 'openai', url: 'https://api.deepseek.com', model: 'deepseek-chat' },
    { id: 'openai', name: 'OpenAI', proto: 'openai', url: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
    { id: 'moonshot', name: 'Moonshot (Kimi)', proto: 'openai', url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-8k' },
    { id: 'qwen', name: 'Qwen (通义千问)', proto: 'openai', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
    { id: 'zai', name: 'Z.ai (智谱 GLM)', proto: 'openai', url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash' },
    { id: 'groq', name: 'Groq', proto: 'openai', url: 'https://api.groq.com/openai/v1', model: 'llama-3.3-70b-versatile' },
    { id: 'openrouter', name: 'OpenRouter (聚合)', proto: 'openai', url: 'https://openrouter.ai/api/v1', model: 'deepseek/deepseek-chat' },
    { id: 'xai', name: 'xAI (Grok)', proto: 'openai', url: 'https://api.x.ai/v1', model: 'grok-beta' },
    { id: 'together', name: 'Together', proto: 'openai', url: 'https://api.together.ai/v1', model: 'meta-llama/Llama-3.3-70B-Instruct-Turbo' },
    { id: 'cerebras', name: 'Cerebras', proto: 'openai', url: 'https://api.cerebras.ai/v1', model: 'llama3.1-8b' },
    { id: 'fireworks', name: 'Fireworks', proto: 'openai', url: 'https://api.fireworks.ai/inference/v1', model: 'accounts/fireworks/models/llama-v3p1-70b-instruct' },
    { id: 'mistral', name: 'Mistral', proto: 'openai', url: 'https://api.mistral.ai/v1', model: 'mistral-small-latest' },
    { id: 'nvidia', name: 'NVIDIA NIM', proto: 'openai', url: 'https://integrate.api.nvidia.com/v1', model: 'meta/llama-3.1-8b-instruct' },
    { id: 'huggingface', name: 'HuggingFace (OpenAI)', proto: 'openai', url: 'https://router.huggingface.co/v1', model: 'meta-llama/Llama-3.3-70B-Instruct' },
    { id: 'xiaomi', name: 'Xiaomi MiMo', proto: 'openai', url: 'https://api.xiaomimimo.com/v1', model: 'MiMo-7B-RL' },
    { id: 'baseten', name: 'Baseten', proto: 'openai', url: 'https://inference.baseten.co/v1', model: 'meta-llama/Llama-3.1-405B-Instruct' },
    { id: 'antling', name: 'Ant Ling', proto: 'openai', url: 'https://api.ant-ling.com/v1', model: 'glm-4.5-air' },
    // Anthropic messages 系 (x-api-key + anthropic-version header)
    { id: 'anthropic', name: 'Anthropic (Claude)', proto: 'anthropic', url: 'https://api.anthropic.com/v1/messages', model: 'claude-3-5-haiku-latest' },
    { id: 'minimax', name: 'MiniMax', proto: 'anthropic', url: 'https://api.minimax.io/anthropic', model: 'MiniMax-M1-80k' },
    { id: 'vercel', name: 'Vercel AI Gateway', proto: 'anthropic', url: 'https://ai-gateway.vercel.sh/v1', model: 'claude-3-5-haiku-latest' },
    // Google (x-goog-api-key)
    { id: 'gemini', name: 'Google Gemini', proto: 'google', url: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.0-flash' },
  ];
  function engProviderById(id) {
    for (var i = 0; i < ENG_PROVIDERS.length; i++) {
      if (ENG_PROVIDERS[i].id === id) return ENG_PROVIDERS[i];
    }
    return ENG_PROVIDERS[0];
  }
  function provIsPreset(id) {
    for (var i = 0; i < ENG_PROVIDERS.length; i++) {
      if (ENG_PROVIDERS[i].id === id) return true;
    }
    return false;
  }
  function engPopulateProviders(selected) {
    var sel = $('engProvider');
    if (!sel) return;
    var groups = [
      ['openai', 'OpenAI-compatible'],
      ['anthropic', 'Anthropic messages'],
      ['google', 'Google'],
    ];
    var html = '';
    for (var g = 0; g < groups.length; g++) {
      var gid = groups[g][0], glbl = groups[g][1];
      var opts = '';
      for (var i = 0; i < ENG_PROVIDERS.length; i++) {
        if (ENG_PROVIDERS[i].proto === gid) {
          opts += '<option value="' + ENG_PROVIDERS[i].id + '">' +
            esc(ENG_PROVIDERS[i].name) + '</option>';
        }
      }
      html += '<optgroup label="' + esc(glbl) + '">' + opts + '</optgroup>';
    }
    html += '<optgroup label="Other"><option value="custom">Custom (OpenAI-compatible, manual URL)</option></optgroup>';
    sel.innerHTML = html;
    var cur = selected || (eng.cfg ? eng.cfg.provider : 'deepseek');
    sel.value = ENG_PROVIDERS.some(function (p) { return p.id === cur; }) || cur === 'custom' ? cur : 'deepseek';
    syncEngFields(sel.value);
  }
  function engProviderMeta(prov) {
    if (prov === 'custom' || prov === 'openai' || prov === 'deepseek') {
      var p = engProviderById(prov === 'custom' ? 'openai' : prov);
      return { id: p.id, url: p.url, model: p.model, proto: p.proto, name: p.name };
    }
    var pp = engProviderById(prov);
    return { id: pp.id, url: pp.url, model: pp.model, proto: pp.proto, name: pp.name };
  }
  function syncEngFields(prov) {
    var isCustom = prov === 'custom';
    var ml = $('engModelLbl'), cl = $('engCustomUrlLbl');
    if (ml) ml.style.display = isCustom ? 'none' : '';
    if (cl) cl.style.display = isCustom ? '' : 'none';
    if (!isCustom) {
      var pm = engProviderMeta(prov);
      var m = $('engModel');
      if (m) m.value = pm.model;
    } else {
      var mc = $('engModel');
      if (mc && !mc.value) mc.value = 'gpt-4o-mini';
    }
  }

  function engLogLine(cls, txt) {
    var el = $('engLog');
    if (!el) return;
    el.style.display = '';
    var d = document.createElement('div');
    d.className = cls || '';
    d.textContent = txt;
    el.appendChild(d);
    el.scrollTop = el.scrollHeight;
  }
  function engLogClear() {
    var el = $('engLog');
    if (el) { el.innerHTML = ''; el.style.display = 'none'; }
  }
  function engSetProg(done, total) {
    var fill = $('engBarFill'), btxt = $('engBarTxt'), prog = $('engProg');
    if (!fill || !btxt) return;
    if (prog) prog.style.display = '';
    var pct = total > 0 ? Math.round(100 * done / total) : 0;
    fill.style.width = pct + '%';
    btxt.textContent = done + ' / ' + total;
  }
  function engHideProg() {
    var prog = $('engProg');
    if (prog) prog.style.display = 'none';
  }

  // 引擎/运行状态 → 顶栏 (2026-09-08: 运行控制在 wbHead; 无独立引擎卡)
  function engRender() {
    refreshWbTopCtl();
    renderSideEng();
  }
  // 2026-09-06: 运行状态/控制已移入侧栏队列块 — 此函数仅收尾 (进度条隐藏)
  function refreshWbTopCtl() {
    var prog = $('engProg');
    if (prog) prog.style.display = 'none';
  }

  // 左栏引擎配置 (2026-09-07): 全局 provider/key/model — localStorage 持久
  function renderSideEng() {
    var st = $('sideEngSt');
    if (!st) return;
    var hasCfg = !!(eng.cfg && eng.cfg.key);
    if (hasCfg) {
      var pn = eng.cfg.provider === 'custom' ? 'Custom · ' + esc(eng.cfg.url)
        : (engProviderById(eng.cfg.provider) || {}).name || eng.cfg.provider;
      st.textContent = '✓ ' + esc(pn) + ' · ' + esc(eng.cfg.model);
      st.className = 'side-eng-st ok';
    } else {
      st.textContent = T('eng.noSideCfg');
      st.className = 'side-eng-st';
    }
    qRender(); // 2026-09-06 队列: 引擎状态变化联动侧栏队列状态
  }
  function toggleSideEng() {
    var f = $('sideEngForm');
    if (!f) return;
    var show = f.style.display !== 'block';
    f.style.display = show ? 'block' : 'none';
    if (show) {
      engPopulateProviders(eng.cfg ? eng.cfg.provider : 'deepseek');
      var k = $('engKey');
      if (k) k.value = '';
      var m = $('engModel');
      if (m) m.value = (eng.cfg && eng.cfg.model) || '';
      engRender();
    }
  }

  function engBind() {
    var pv = $('engProvider');
    if (pv) pv.addEventListener('change', function () { syncEngFields(pv.value); });
    // 左栏: 保存全局 LLM 引擎配置 (localStorage 持久 — 刷新/重开不丢)
    var save = $('engSave');
    if (save) save.addEventListener('click', function () {
      var prov = $('engProvider').value;
      var key = ($('engKey').value || '').trim();
      var model = ($('engModel').value || '').trim();
      if (!key) { toast(T('eng.noKey'), 'err'); return; }
      var pm = engProviderMeta(prov);
      if (prov === 'custom') {
        var cu = ($('engCustomUrl') && $('engCustomUrl').value || '').trim();
        if (!cu) { toast(T('eng.noUrl'), 'err'); return; }
        pm.url = cu;
        pm.id = 'custom';
      }
      engSaveCfg({ provider: pm.id, key: key, model: model || pm.model,
        url: pm.url, proto: pm.proto || 'openai' });
      $('engKey').value = '';
      var f = $('sideEngForm');
      if (f) f.style.display = 'none';
      renderSideEng();
      engRender();
      toast(T('eng.cfgSaved'), 'ok');
    });
    // 左栏 ⚙ 展开/收起
    var tg = $('sideEngToggle');
    if (tg) tg.addEventListener('click', toggleSideEng);
    // 工作台: 保存供需 (per-subscription 判定口径 — 独立于引擎配置)
    var sdSave = $('engSdSave');
    if (sdSave) sdSave.addEventListener('click', function () {
      sdSubmit().then(function (ok) {
        if (state.curSub && state.curSub.sd_json) engRender();
      });
    });
    // 2026-09-06: 队列开始/暂停在侧栏 (账号级) — 旧顶栏 engGo/engPause/engGoSide 绑定移除
  }

  // ── 账号级评分队列 (2026-09-06 路线1 — docs/account-scoring-queue-design-20260906.md) ──
  // 取代"管道绑定打开的工作台"策略: 单一全局调度器按限流预算排程, 跨订阅轮流,
  // 与视图解耦 (UI 读取永不被评分流量抢占窗口)。打开订阅零自动触发。
  var Q_MUTEX_KEY = 'vibedollar_q_mutex';
  var Q_MUTEX_MS = 30000;
  var Q_INV_MIN_MS = 45000;          // 库存刷新最小间隔 (1 list_subs / 45s)
  var q = {
    running: false,
    rr: 0,
    loopBusy: false,
    invAt: 0,
    lastLog: '',
    lastRes: '',
  };

  // 评分预算显示 (实际闸口 = mcpCallOnce 内统一 qGate)
  function qBudget() { return qScoreCap(); }

  // 多标签互斥 (Q3): 30s 内别的标签排程过 → 本标签让位
  function qMutexOwn() {
    try {
      var ts = Number(localStorage.getItem(Q_MUTEX_KEY) || 0);
      var now = Date.now();
      if (now - ts < Q_MUTEX_MS) return false;
      localStorage.setItem(Q_MUTEX_KEY, String(now));
      return true;
    } catch (e) { return true; }
  }

  // 写每订阅统计 (Q5: wbCache[subId].stats — 打开订阅直接用, 零拉取)
  function qStoreStats(sid, st, at) {
    var e = wbEntry(sid);
    e.stats = {
      new: st && st.new != null ? st.new : (e.stats ? e.stats.new : 0),
      sent: st && st.sent != null ? st.sent : (e.stats ? e.stats.sent : 0),
      delivered: st && st.delivered != null ? st.delivered : (e.stats ? e.stats.delivered : 0),
      rejected: st && st.rejected != null ? st.rejected : (e.stats ? e.stats.rejected : 0),
      at: at || Date.now(),
    };
    // 2026-09-07 (缓存失效): 后端全零 (订阅被清理/重建/重置 — 355 多次清空实证:
    // 前端 wbCache 残留旧 delivered/recycled → UI 显示 stale 51 vs 后端 0) →
    // 本地缓存列表非空即视为过期, 清空重拉 (下次打开 loadDelivered/loadRejected
    // 见 dState!=='ok' 强制拉新)。仅后端零 + 本地非空才触发 (正常增量不动)。
    var stSum = (e.stats.new || 0) + (e.stats.sent || 0) +
      (e.stats.delivered || 0) + (e.stats.rejected || 0);
    if (stSum === 0 && ((e.delivered && e.delivered.length) ||
                        (e.recycled && e.recycled.length))) {
      e.delivered = [];
      e.recycled = [];
      e.dState = 'idle';
      e.rState = 'idle';
    }
  }

  // 库存刷新: 节流调 list_subs (≤1/45s) → loadSubs 更新订阅 stats/sd (Q5)
  async function qRefreshInv() {
    if (Date.now() - q.invAt < Q_INV_MIN_MS) return;
    try { await loadSubs(true); } catch (e) { /* 降级用旧库存 */ }
    q.invAt = Date.now();
  }

  // 有货订阅清单 (实时: state.subs + 队列维护 stats — 不依赖库存刷新时机)
  function qClaimableSubs() {
    var out = [];
    state.subs.forEach(function (s) {
      if (!s || s.status !== 'active') return;
      var e = state.wbCache[s.id];
      var st = (e && e.stats) || s.stats || {};
      if (((st.new || 0) + (st.sent || 0)) > 0) out.push(s.id);
    });
    return out;
  }

  // 取下一个有货订阅 (round-robin)
  function qPick() {
    var ready = qClaimableSubs();
    if (!ready.length) return null;
    q.rr = (q.rr + 1) % ready.length;
    return ready[q.rr];
  }

  // 为某订阅跑一批: claim → LLM 分批8 (直连不计窗) → submit (预算闸口在
  // mcpCallOnce 内统一生效 — 本函数不再单独申请)
  async function qScoreOne(sid) {
    var s = null;
    state.subs.forEach(function (x) { if (x.id === sid) s = x; });
    if (!s || !(eng.cfg && eng.cfg.key)) return { ok: false, empty: true };
    var claim = await claimBatch(sid);
    if (!claim) return { ok: false, empty: true };
    if (claim.stats) { qStoreStats(sid, claim.stats); wbPersist(); } // 2026-09-06 B
    var batch = claim.batch || [];
    if (!batch.length) return { ok: true, empty: true, waiting: claim.waiting };
    // 供需注入用该订阅自己的 sd_json (非当前视图也能评)
    var sd = null;
    try { if (s.sd_json) sd = JSON.parse(s.sd_json) || null; } catch (e) { sd = null; }
    var results = [];
    var okSc = true;
    for (var i = 0; i < batch.length && q.running; i += 8) {
      var chunk = batch.slice(i, i + 8);
      try {
        var out = await engCallLLM(chunk, s.product, eng.cfg, sd);
        if (!out) throw new Error('bad LLM response');
        for (var k = 0; k < out.length; k++) results.push(out[k]);
      } catch (e) {
        okSc = false;
        break;
      }
    }
    if (!okSc || !results.length) return { ok: false, empty: false };
    var r = null;
    try {
      r = await call('vibe_submit_score', { scores: results });
    } catch (e) {
      r = { ok: false, error: (e && e.message) || '' };
    }
    if (!r || !r.ok) return { ok: false, empty: false };
    var relN = r.passed != null ? r.passed : 0;
    var irrN = r.rejected != null ? r.rejected : 0;
    var hasErr = r.errors && r.errors.length;
    if (relN + irrN > 0) {
      recordRecycle(sid, batch, results, r.errors);       // 缓存无条件写
      if (relN > 0) appendDeliveredLocal(sid, batch, results);
      // 队列维护 stats (Q5) — 视图仅当前订阅时同步
      var e2 = wbEntry(sid);
      var st2 = e2.stats || { new: 0, sent: 0, delivered: 0, rejected: 0 };
      st2.sent = Math.max(0, (st2.sent || 0) - (relN + irrN));
      st2.delivered = (st2.delivered || 0) + relN;
      st2.rejected = (st2.rejected || 0) + irrN;
      st2.at = Date.now();
      e2.stats = st2;
      if (state.curSub && state.curSub.id === sid) {
        if (state.curStats) {
          state.curStats.sent = Math.max(0, (state.curStats.sent || 0) - (relN + irrN));
          state.curStats.delivered = (state.curStats.delivered || 0) + relN;
          state.curStats.rejected = (state.curStats.rejected || 0) + irrN;
        }
        renderWorkbenchHead();
      }
      q.lastRes = T('q.batchRes', { rel: relN, irr: irrN });
      q.lastLog = q.lastRes;
    } else {
      q.lastLog = (hasErr ? T('q.partial') : T('q.noRes'));
    }
    return { ok: true, empty: false, hasErr: !!hasErr };
  }

  // 调度循环: 预算内持续跨订阅吸; 无货 → 低频待命; 暂停/无 key → 退出
  async function qWorkerLoop() {
    if (q.loopBusy) return;
    q.loopBusy = true;
    try {
      while (q.running) {
        if (!(eng.cfg && eng.cfg.key)) { q.lastLog = T('q.noCfg'); q.running = false; break; }
        await qRefreshInv();                 // ≤1 list_subs / 45s (UI 预算内)
        var sid = qPick();
        if (sid == null) {
          // 无货待命 — 不写互斥 (避免空转标签锁死其他标签)
          q.lastLog = T('q.idle');
          qRender();
          await sleep(20000);
          continue;
        }
        if (!qMutexOwn()) { await sleep(20000); continue; }   // 别标签在跑
        var res = await qScoreOne(sid);
        if (q.running) qRender();
        // 批间节奏 (预算闸口在 mcpCallOnce 内已保证 ≤ 档位/60s — 无需再等窗)
        await sleep(res && res.hasErr ? 15000 : 1200);
      }
    } catch (e) {
      q.lastLog = T('q.err') + ' — ' + ((e && e.message) || '');
    } finally {
      q.loopBusy = false;
      if (q.running) setTimeout(function () { qWorkerLoop(); }, 1000);
    }
  }

  function qStart() {
    if (!(eng.cfg && eng.cfg.key)) {
      toast(T('sub.needEng'), 'err');
      q.lastLog = T('q.noCfg');
      qRender();
      return;
    }
    q.running = true;
    eng.running = true;
    eng.stopReq = false;
    q.lastLog = T('q.started');
    qRender();
    qWorkerLoop();
  }
  function qStop() {
    q.running = false;
    eng.running = false;
    q.lastLog = T('q.paused');
    qRender();
  }
  function qToggle() {
    if (q.running) qStop(); else qStart();
  }

  // 侧栏 + 头部状态渲染 (P1b)
  function qRender() {
    var tg = $('qToggle');
    if (tg) {
      tg.textContent = q.running ? T('q.pause') : T('q.start');
      tg.classList.toggle('on', !!q.running);
    }
    var st = $('qStatus');
    if (st) {
      var ready = qClaimableSubs();
      var n = 0;
      ready.forEach(function (id) {
        var e = state.wbCache[id];
        var st2 = (e && e.stats) || {};
        n += (st2.new || 0) + (st2.sent || 0);
      });
      if (q.running) {
        st.innerHTML = '<span class="qdot on"></span> ' + esc(T('q.running')) +
          ' · ' + esc(ready.length + ' ' + T('q.subs')) + ' · ' + esc(T('q.need', { n: n })) +
          ' · ' + esc(qBudget() + '/60s');
      } else {
        st.innerHTML = '<span class="qdot"></span> ' + esc(T('q.paused')) +
          ' · ' + esc(T('q.need', { n: n }));
      }
    }
    var lg = $('qRecent');
    if (lg) lg.textContent = q.lastLog || '';
    refreshWbTopCtl(); // 只刷新顶栏运行控制 (勿调 engRender — 防与 renderSideEng 互递归)
  }

  // 新订阅/供需缺失时的轻量 setup (仅 sd 缺才调 LLM; 词表由 create 流程已补)
  // 2026-09-06 (管线质量闭环): sd 补完若词表仍空 → 自动 kwInit — 修复
  // 队列改版 (Q1/G1: 打开零自动编排) 后清理重建/词表耗尽永不自愈的断点
  // (355 重建实证: sd 生成后词表 0, 无任何代码调 kwInit — orchestrate
  // 只在 createSub 路径跑一次)。
  async function qSetupIfNeeded(s) {
    if (!s || !eng.cfg || !eng.cfg.key) return;
    // ① 供需缺失 → 生成 (原逻辑)
    if (!s.sd_json) {
      try {
        var tpl = orchPrompts();
        var p = tpl.sdGen(s.product);
        var sdObj = await engChatJson(p.sys, p.user, eng.cfg, 1200);
        if (sdObj && (sdObj.demand_side || sdObj.demand_pain)) {
          var u = await call('vibe_sd_update', {
            subscription_id: s.id,
            supply_side: String(sdObj.supply_side || '').slice(0, 800),
            demand_side: String(sdObj.demand_side || '').slice(0, 800),
            core_friction: String(sdObj.core_friction || '').slice(0, 800),
            demand_pain: String(sdObj.demand_pain || '').slice(0, 800),
          });
          if (u && u.ok) {
            if (state.curSub && state.curSub.id === s.id) {
              state.curSub.sd_json = JSON.stringify(u.sd_json || {});
              sdFillForm();
              engRender();
            }
            s.sd_json = JSON.stringify(u.sd_json || {});
          }
        }
      } catch (e) { /* setup 失败不阻塞 */ }
    }
    // ② 词表空 → 自动 kwInit (无条件检查 — 清理重建/词表耗尽自愈)
    // 对齐 orchestrate ②: 需 sd 上下文可用 (缺 sd 且生成失败 → 等下次打开)
    // 词表状态优先读 kwCache (renderKwMgr 已拉过则零 MCP), 未命中才 call
    var sd2 = null;
    try { if (s.sd_json) sd2 = JSON.parse(s.sd_json) || null; } catch (e) { sd2 = null; }
    if (sd2 && (sd2.demand_side || sd2.demand_pain)) {
      try {
        var kwR2 = null;
        var ce2 = state.kwCache && state.kwCache[s.id];
        if (ce2 && ce2.ok) kwR2 = ce2.kw;
        if (!kwR2) {
          kwR2 = await call('vibe_keywords', { subscription_id: s.id, status: 'all' })
            .catch(function () { return null; });
        }
        var kwRows = (kwR2 && kwR2.ok && kwR2.data && kwR2.data.keywords) || [];
        var activeKw = kwRows.filter(function (r) { return r.status === 'active'; });
        if (!activeKw.length) {
          var tpl2 = orchPrompts();
          var pk = tpl2.kwInit(s.product, sd2);
          var kwObj = await engChatJson(pk.sys, pk.user, eng.cfg, 1600);
          var kws = (kwObj.keywords || []).filter(function (k) {
            return k && String(k.kw || '').trim();
          }).slice(0, 14);
          var kwPayload = kws.map(function (k) {
            var kt2 = k.kw_type;
            if (['entity', 'tail', 'competitor', 'comment'].indexOf(kt2) === -1) kt2 = 'tail';
            return { kw: String(k.kw).trim().slice(0, 120), kw_type: kt2 };
          });
          var addedKw = 0;
          if (kwPayload.length) {
            var br = await call('vibe_keyword_add_batch', {
              subscription_id: s.id, keywords: kwPayload, source: 'auto',
            }).catch(function () { return null; });
            if (br && br.ok) addedKw = br.added != null ? br.added : 0;
          }
          if (addedKw > 0) {
            kwCacheDrop(s.id);
            if (state.curSub && state.curSub.id === s.id) {
              if (wbTab === 'kw') renderKwMgr();
            }
          }
        }
      } catch (e2) { /* kwInit 失败不阻塞 (下次打开重试) */ }
    }
  }


  // 批内本地补 delivered (relevant 提交后即时上屏)
  // 2026-09-06 队列: 缓存**无条件**写入 (后台为任意订阅补行), 视图仅当前订阅才刷新
  function appendDeliveredLocal(sid, batch, results) {
    var byId = {};
    batch.forEach(function (l) { byId[l.id] = l; });
    var entry = wbEntry(sid);
    var isCur = state.curSub && state.curSub.id === sid;
    var addedAny = false;
    results.forEach(function (o) {
      if (o.verdict !== 'relevant') return;
      var src = byId[o.id] || {};
      var dup = entry.delivered.some(function (d) { return d.id === o.id; });
      if (dup) return;
      var row = {
        id: o.id, url: src.url || '', title: src.title || '(untitled)',
        subreddit: src.subreddit || '?', delivered_at: '',
        outcome: null, body: src.body || '', kw: src.kw || '',
        kw_type: src.kw_type || 'tail', reason: o.reason || '',
        score: o.score != null ? o.score : null,
      };
      entry.delivered.unshift(row); // 缓存 (总是) — 切过去即是新
      if (isCur) state.deliveredHist.unshift(row);
      addedAny = true;
    });
    if (addedAny && isCur) {
      if (wbTab === 'related') renderRelatedPane();
      updateWbTabCounts();
    }
    if (addedAny) wbPersist(); // 2026-09-06 B
  }

  // 领取一批: 返回 {batch:[lead…], stats, locked, waiting} | null
  async function claimBatch(subId) {
    try {
      var r = await call('vibe_leads', { subscription_id: subId, limit: LEADS_PAGE });
      if (!r || !r.ok) {
        var errTxt = (r && (r.error || r.error_en)) || T('common.error');
        engLogLine('err', T('eng.claimFailed') + ' — ' + errTxt);
        return null;
      }
      var d = r.data || {};
      var posts = d.posts || [];
      var pending = d.pending || [];
      var src = d.source_status || '';
      if (posts.length) {
        return { batch: posts, stats: d.stats, locked: false, waiting: false };
      }
      if (pending.length) {
        return { batch: pending, stats: d.stats, locked: true, waiting: false };
      }
      return { batch: [], stats: d.stats, locked: false,
        waiting: src === 'waiting' || src === 'ok',   // 池真空, 等后台搜索
        exhausted: src === 'exhausted' };             // 池已清空 (本轮完成)
    } catch (e) {
      engLogLine('err', T('eng.claimFailed') + ' — ' + ((e && e.message) || ''));
      return null;
    }
  }

  // 判 irrelevant 的候选 → 回收列表 (含复核信息), 供 vibe_recover_lead
  // errIds (可选): 后端拒绝的条目不录入 — 它们仍是 sent, recover 无效
  // 2026-09-06 队列: 缓存无条件写入, 视图仅当前订阅刷新
  function recordRecycle(sid, batch, results, errs) {
    var skip = {};
    (errs || []).forEach(function (e) { skip[e.id] = true; });
    var byId = {};
    batch.forEach(function (l) { byId[l.id] = l; });
    var entry = wbEntry(sid);
    var isCur = state.curSub && state.curSub.id === sid;
    var addedAny = false;
    results.forEach(function (o) {
      if (o.verdict !== 'irrelevant') return;
      if (skip[o.id]) return;
      var src = byId[o.id] || {};
      var row = {
        id: o.id, title: src.title || '(untitled)', url: src.url || '',
        subreddit: src.subreddit || '?', body: src.body || '',
        reason: o.reason || '', score: o.score != null ? o.score : 0,
        found_at: src.found_at || '', kw_type: src.kw_type || 'tail',
        recovered_at: null,
      };
      entry.recycled.unshift(row); // 缓存 (总是)
      if (isCur) state.recycled.unshift(row);
      addedAny = true;
    });
    if (addedAny && isCur) renderRecyclePane();
    if (addedAny) wbPersist(); // 2026-09-06 B
  }

  async function recoverLead(id) {
    try {
      var r = await call('vibe_recover_lead', { lead_ids: [id] });
      if (r && r.ok && r.recovered && r.recovered.length) {
        state.recycled = state.recycled.filter(function (x) { return x.id !== id; });
        // 2026-09-06 A: 缓存镜像同步 (切走切回不重现已恢复行)
        if (state.curSub) {
          var ce = wbEntry(state.curSub.id);
          ce.recycled = ce.recycled.filter(function (x) { return x.id !== id; });
          // 库存徽章同步: rejected→sent (恢复后进入待评分闸门)
          if (state.curStats) {
            state.curStats.rejected = Math.max(0, (state.curStats.rejected || 0) - 1);
            state.curStats.sent = (state.curStats.sent || 0) + 1;
          }
        }
        toast(T('recycle.recovered'), 'ok');
        renderRecyclePane();
        renderWorkbenchHead();
        wbPersist(); // 2026-09-06 B
        // 恢复后重新进入闸门 (sent) — 有引擎配置则自动续评
        if (eng.cfg && eng.cfg.key && !eng.running) qStart();
      } else {
        var sk = (r && r.skipped && r.skipped[0] && r.skipped[0].err) || '';
        toast(esc(sk || (r && (r.error || r.error_en)) || T('recycle.recoverFail')), 'err');
        if (sk) {
          state.recycled = state.recycled.filter(function (x) { return x.id !== id; });
          if (state.curSub) {
            var ce2 = wbEntry(state.curSub.id);
            ce2.recycled = ce2.recycled.filter(function (x) { return x.id !== id; });
          }
        }
      }
    } catch (e) {
      toast((e && e.message) || T('recycle.recoverFail'), 'err');
    }
  }

  // LLM fetch 带超时 (2026-09-06 审阅 S2: 厂商挂起 → eng.running 永久 true
  // 锁死工作台 — 30s 后 AbortController 中断, 走错误分支恢复可操作)
  var LLM_TIMEOUT_MS = 30000;
  function engFetch(url, opts) {
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, LLM_TIMEOUT_MS);
    opts = opts || {};
    opts.signal = ctl.signal;
    return fetch(url, opts).then(function (r) {
      clearTimeout(timer);
      return r;
    }).catch(function (e) {
      clearTimeout(timer);
      if (e && e.name === 'AbortError') {
        throw new Error('LLM timeout (' + (LLM_TIMEOUT_MS / 1000) + 's)');
      }
      throw e;
    });
  }

  // ── 通用文本 LLM 调用 (2026-09-08 编排器 — 复用引擎三协议链路) ──
  // 返回纯文本 content (非评分 JSON 数组 — 不绑 ENG_SYS_CORE/engHandleResp)。
  // 用于 供需生成 / 初始词 / 扩词优化 (F6: SD_GEN/KW_INIT/KW_OPT 模板)。
  async function engChatText(system, user, cfg, maxTokens) {
    if (!cfg || !cfg.key) throw new Error('no engine cfg');
    var prov = engProviderById(cfg.provider) || { proto: 'openai', url: cfg.url, model: cfg.model, name: cfg.provider };
    var model = cfg.model || prov.model || 'deepseek-chat';
    var url = (cfg.url && !provIsPreset(cfg.provider)) ? cfg.url : prov.url;
    var mt = maxTokens || 1600;
    var proto = prov.proto || 'openai';
    var content = '';
    if (proto === 'anthropic') {
      var respA = await engFetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-api-key': cfg.key,
          'anthropic-version': '2023-06-01',
        },
        body: JSON.stringify({
          model: model, max_tokens: mt, temperature: 0.2,
          system: system,
          messages: [{ role: 'user', content: user }],
        }),
      });
      if (!respA.ok) {
        var etA = await respA.text().catch(function () { return ''; });
        throw new Error('LLM HTTP ' + respA.status + ' ' + etA.slice(0, 120));
      }
      var jA = await respA.json();
      content = (jA.content && jA.content[0] && jA.content[0].text) || '';
    } else if (proto === 'google') {
      var respG = await engFetch(url + '/models/' + model + ':generateContent', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-goog-api-key': cfg.key },
        body: JSON.stringify({
          contents: [{ parts: [{ text: user }] }],
          systemInstruction: { parts: [{ text: system }] },
          generationConfig: { temperature: 0.2, maxOutputTokens: mt },
        }),
      });
      if (!respG.ok) {
        var etG = await respG.text().catch(function () { return ''; });
        throw new Error('LLM HTTP ' + respG.status + ' ' + etG.slice(0, 120));
      }
      var jG = await respG.json();
      content = (jG.candidates && jG.candidates[0] && jG.candidates[0].content &&
        jG.candidates[0].content.parts && jG.candidates[0].content.parts[0] &&
        jG.candidates[0].content.parts[0].text) || '';
    } else {
      var resp = await engFetch((url.endsWith('/chat/completions') ? url : url + '/chat/completions'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + cfg.key },
        body: JSON.stringify({
          model: model, temperature: 0.2, max_tokens: mt,
          messages: [
            { role: 'system', content: system },
            { role: 'user', content: user },
          ],
        }),
      });
      if (!resp.ok) {
        var et = await resp.text().catch(function () { return ''; });
        throw new Error('LLM HTTP ' + resp.status + ' ' + et.slice(0, 120));
      }
      var j = await resp.json();
      content = (j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content) || '';
    }
    return String(content || '').trim();
  }
  // JSON 对象/数组提取 (宽松: 去 ```json 围栏, 取首个 {…} 或 […])
  function engParseAny(txt) {
    txt = String(txt || '').trim().replace(/```json|```/g, '').trim();
    var m = txt.match(/\{[\s\S]*\}/);
    if (m) {
      try { return JSON.parse(m[0]); } catch (e) { /* fallthrough */ }
    }
    var a = txt.match(/\[[\s\S]*\]/);
    if (a) {
      try { return JSON.parse(a[0]); } catch (e2) { /* fallthrough */ }
    }
    return null;
  }
  // 尽力取回文本中的 JSON — 模板要求 LLM 只回 JSON, 兜底容忍前后缀
  function engChatJson(system, user, cfg) {
    return engChatText(system, user, cfg).then(function (txt) {
      var obj = engParseAny(txt);
      if (obj === null) throw new Error('bad LLM JSON: ' + String(txt).slice(0, 140));
      return obj;
    });
  }

  // ── LLM 调用 (2026-09-06 v2: 三段组装 — SYS_CORE + 供需注入 + 用户要点) ──
  async function engCallLLM(batch, product, cfg, sdArg) {
    if (!cfg) return null;
    var prov = engProviderById(cfg.provider) || { proto: 'openai', url: cfg.url, model: cfg.model, name: cfg.provider };
    var model = cfg.model || prov.model || 'deepseek-chat';
    var url = (cfg.url && !provIsPreset(cfg.provider)) ? cfg.url : prov.url;
    // ① 固定契约 (评分标准 + 输出格式 — 不可编辑)
    var sys = ENG_SYS_CORE;
    // ② 供需背景 — 2026-09-06 队列: 显式 sdArg (该订阅自己的 sd_json —
    // 后台为未打开订阅评分时不能用 curSub); 缺省读 curSub (兼容旧调用)
    var sd = sdArg !== undefined ? sdArg : null;
    if (sd === null) {
      try {
        if (state.curSub && state.curSub.sd_json) sd = JSON.parse(state.curSub.sd_json) || null;
      } catch (e) { sd = null; }
    }
    if (sd && (sd.demand_side || sd.demand_pain || sd.supply_side)) {
      sys += '\n\n[SUPPLY/DEMAND STRUCTURE]\nproduct: ' + product +
        '\nsupply side: ' + (sd.supply_side || '') +
        '\ndemand side (target audience): ' + (sd.demand_side || '') +
        '\ncore friction: ' + (sd.core_friction || '') +
        '\ndemand pain (first person): ' + (sd.demand_pain || '');
    } else {
      sys += '\n\n[PRODUCT]\n' + product;
    }
    var user = 'POSTS:\n' + batch.map(function (b, i) {
      return (i + 1) + '. title: ' + b.title + '\n   body: ' + (b.body || '(no body)');
    }).join('\n\n');
    var proto = prov.proto || 'openai';
    if (proto === 'anthropic') {
      var respA = await engFetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-api-key': cfg.key,
          'anthropic-version': '2023-06-01',
        },
        body: JSON.stringify({
          model: model, max_tokens: 2000, temperature: 0.1,
          system: sys,
          messages: [{ role: 'user', content: user }],
        }),
      });
      return engHandleResp(respA, batch, 'anthropic');
    }
    if (proto === 'google') {
      var bodyG = {
        contents: [{ parts: [{ text: user }] }],
        systemInstruction: { parts: [{ text: sys }] },
        generationConfig: { temperature: 0.1, maxOutputTokens: 2000 },
      };
      var respG = await engFetch(url + '/models/' + model + ':generateContent', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-goog-api-key': cfg.key },
        body: JSON.stringify(bodyG),
      });
      return engHandleResp(respG, batch, 'google');
    }
    var resp = await engFetch((url.endsWith('/chat/completions') ? url : url + '/chat/completions'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + cfg.key },
      body: JSON.stringify({
        model: model, temperature: 0.1, max_tokens: 2000,
        messages: [
          { role: 'system', content: sys },
          { role: 'user', content: user },
        ],
      }),
    });
    return engHandleResp(resp, batch, 'openai');
  }
  async function engHandleResp(resp, batch, proto) {
    if (!resp.ok) {
      var etxt = await resp.text().catch(function () { return ''; });
      throw new Error('LLM HTTP ' + resp.status + ' ' + etxt.slice(0, 120));
    }
    var j = await resp.json();
    var content = '';
    if (proto === 'anthropic') {
      content = (j.content && j.content[0] && j.content[0].text) || '';
    } else if (proto === 'google') {
      content = (j.candidates && j.candidates[0] && j.candidates[0].content &&
        j.candidates[0].content.parts && j.candidates[0].content.parts[0] &&
        j.candidates[0].content.parts[0].text) || '';
    } else {
      content = (j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content) || '';
    }
    var arr = engParseJson(content);
    if (!arr) throw new Error('bad LLM JSON');
    // 2026-09-06 审阅[中]: LLM 返回条数不足/顺序错 → 抛错整批重评
    // (sent 未提交不重复计费) — 不默认判 irrelevant 误杀真实需求
    if (arr.length < batch.length) {
      throw new Error('LLM JSON incomplete (' + arr.length + '/' + batch.length + ')');
    }
    var out = [];
    for (var i = 0; i < batch.length; i++) {
      var o = arr[i] || {};
      var verdict = String(o.verdict || '').toLowerCase();
      out.push({
        id: batch[i].id,
        verdict: verdict === 'relevant' ? 'relevant' : 'irrelevant',
        score: Math.max(0, Math.min(100, parseInt(o.score, 10) || (verdict === 'relevant' ? 80 : 10))),
        reason: String(o.reason || '').slice(0, 200),
      });
    }
    return out;
  }
  function engParseJson(txt) {
    txt = String(txt || '').trim();
    var m = txt.match(/\[[\s\S]*\]/);
    if (!m) return null;
    try { return JSON.parse(m[0]); } catch (e) {
      var m2 = txt.replace(/```json|```/g, '').trim().match(/\[[\s\S]*\]/);
      if (!m2) return null;
      try { return JSON.parse(m2[0]); } catch (e2) { return null; }
    }
  }

  // ── 前端编排器 (2026-09-08 F5/F6: 需求分析/扩词/词表优化全前端化 —
  //  用户 LLM key; 后端只做数据服务。承诺缺口驱动扩词, 非时间节流) ──
  // 编排器进度: engLog 行 + toast; 任一步失败 → 停该步 (不阻塞评分管道)
  var ORCH_KEY = 'vibedollar_orch_';   // localStorage 前缀 (防抖/每日次数)
  var ORCH_DAILY_MAX = 6;              // §3.3: 每订阅每日 ≤6 次扩词

  // F6 — LLM 模板 (product 描述 → 结构化, 语言跟随产品语言)
  function orchPrompts() {
    return {
      sdGen: function (product) {
        return {
          // 2026-09-06 (管线质量闭环): demand_pain 必须是"正在挣扎求方案"的
          // 第一人称具体场景 (营销 sd 同款: "I'm drowning in manual Reddit
          // searches..."), 不是第三人称宽画像 — 评分/扩词都以它为判据。
          // 画像必须排除"已有成熟营销体系的人"($70k ROAS 卖家实据 — 炫耀
          // 业绩≠潜在客户; 成熟卖家不买获客工具)。
          // 2026-09-06 (few-shot 固化): 355 验证 — 第一人称+竞品锚点的 sd
          // → 词表产出 competitor 词 (gummysearch alternative 实据) + 评分
          // 正确拒绝炫耀帖。LLM 倾向输出第三人称 (They spend hours...) —
          // 硬约束 + 完整示例压制。
          sys: 'You are a customer-research analyst. Given a product description, ' +
            'derive its supply/demand structure so a downstream scorer can judge ' +
            'whether a Reddit post author is an ACTIVE BUYER right now.\n' +
            'demand_side = people CURRENTLY struggling with the problem the ' +
            'product solves — NOT everyone who could benefit, NOT companies that ' +
            'already have a mature/working marketing system (they are not buyers).\n' +
            'demand_pain = MUST be written in FIRST PERSON (I/me/my) as that ' +
            'struggling person, with a CONCRETE scenario: what they tried, why it ' +
            'failed, tools they compared (name real competitors/alternatives they ' +
            'would actually evaluate), and what they are looking for. ' +
            'NEVER write demand_pain in third person (no "They spend hours...", no ' +
            '"Users struggle...", no "Businesses need...").\n' +
            'demand_pain is the judgement anchor for BOTH scoring and keyword ' +
            'generation — competitor names in it let the keyword step produce ' +
            'competitor words (high-intent comparison threads). Make it specific ' +
            'enough that a real Reddit post can be matched to it.\n' +
            'EXAMPLE OUTPUT (a tool that finds customers on Reddit):\n' +
            '{"supply_side": "watches Reddit for people already asking for the kind ' +
            'of product you sell and surfaces them as ranked leads", ' +
            '"demand_side": "Indie founders and first-time SaaS/app builders who ' +
            'have a product and are looking for their first customers on Reddit — ' +
            'early-stage, no big ad budget, no sales team. Not: established ' +
            'companies with working acquisition systems", ' +
            '"core_friction": "manually searching Reddit for people who want what ' +
            'I built is slow and noisy — most threads off-target, the few ' +
            'high-intent ones get buried", ' +
            '"demand_pain": "I spent a weekend manually scrolling r/startups and ' +
            'r/SaaS looking for anyone asking for a tool like mine — mostly noise. ' +
            'I looked at GummySearch and Syften but they are too expensive before ' +
            'I have revenue. I want something that watches Reddit for me and ' +
            'surfaces only the threads where someone is actually asking for what ' +
            'I built"}\n' +
            'Reply ONLY with a JSON object (no markdown), keys exactly: ' +
            'supply_side, demand_side, core_friction, demand_pain. Values are ' +
            'concise plain-text (no bullets). Use the same language as the product ' +
            'description (English if the description is English, Chinese if Chinese).',
          user: 'PRODUCT:\n' + product,
        };
      },
      kwInit: function (product, sd) {
        return {
          // 2026-09-06 (实体词来源修正): 关键词必须从供需分析推导, 产品介绍只是
          // 参考语境 (产品文是营销口径 — 易产出"aso tools/app marketing"类伞词)。
          // 买家搜索语言在 demand_side/demand_pain/friction — 词要能命中"正在
          // 挣扎/找方案"的真实需求帖, 不是命中品类闲聊。
          // 2026-09-06 (管线质量闭环): 词必须是 Reddit 帖子里真实会出现的
          // 客户原话/场景/品牌 — 禁止产品功能名式词 ("reddit lead scoring" —
          // 没人这么发帖), 禁止泛词组合 ("reddit+名词")。
          sys: 'You are a keyword strategist for Reddit demand discovery. Derive ' +
            'search keywords ONLY from the SUPPLY/DEMAND structure below — the ' +
            'demand-side profile, pain and friction are the buyer language; the ' +
            'PRODUCT line is only reference context, never a keyword source.\n' +
            'RULES:\n' +
            '- entity = a noun phrase the DEMAND-SIDE people themselves say when ' +
            'talking about their problem (taken from the sd fields), NOT a product ' +
            'category or industry umbrella term.\n' +
            '- BAN umbrella/generic terms (e.g. "aso tools", "app marketing", ' +
            '"app store optimization" alone, product-category words that match ' +
            'general chatter or competitor ads instead of the demand profile).\n' +
            '- BAN product-feature words nobody posts about: the product\'s own ' +
            'features or generic "find customers on reddit" style phrases — real ' +
            'Redditors describe their PROBLEM, not the solution category.\n' +
            '- tail = concrete 2-5 word long-tail need phrases the author would type ' +
            'while struggling (from pain/friction).\n' +
            '- competitor/comment: if the demand_pain names tools the person tried ' +
            'or compared, add 2-4 competitor words (e.g. "gummysearch", "syften ' +
            'alternative") — comparison threads are high-intent buyers.\n' +
            'ENTITY words MUST be what a real Redditor would type in their own ' +
            'post title/body while describing their situation — noun phrases about ' +
            'the thing they are doing/wanting. NOT descriptions of the post type ' +
            'you are hunting for.\n' +
            'GOOD entity (customers describing their situation): "first customers", ' +
            '"beta users", "product launch", "gumroad sales", "cold outreach" — ' +
            'words a post author actually uses.\n' +
            'BAD entity (meta-descriptions of the thread you want — do not use): ' +
            '"high intent reddit threads", "reddit threads where people ask for ' +
            'product", "reddit conversations where people want my product" — nobody ' +
            'writes those words in a post; they are search-target descriptions, not ' +
            'customer language, and they FTS-match anything.\n' +
            'Reply ONLY with a JSON object: {"keywords": ' +
            '[{"kw":"...","kw_type":"entity|tail|competitor|comment"}]}. ' +
            '8-14 keywords, concrete and specific to THIS demand profile ' +
            '(not generic). Same language as the sd/product.',
          user: 'SUPPLY: ' + (sd.supply_side || '') +
            '\nDEMAND (target audience): ' + (sd.demand_side || '') +
            '\nFRICTION: ' + (sd.core_friction || '') +
            '\nPAIN (first person): ' + (sd.demand_pain || '') +
            '\n\nPRODUCT (reference only):\n' + product,
        };
      },
      kwOpt: function (product, sd, rows) {
        // rows: [{kw, kw_type, status, source, query_count, hit_count, n_pooled,
        //        avg_score, n_delivered, n_invalid, n_rejected, invalid_sample}]
        // F1.5 (2026-09-06 误判反馈闭环 ③): 词级无效率+典型评语进上下文 —
        // 扩词学习"坏词形状": 无效多的词型不再生成。
        var list = rows.map(function (r) {
          var smp = String(r.invalid_sample || '').replace(/\n/g, ' ').slice(0, 90);
          var line = r.kw + ' | type=' + (r.kw_type || '') +
            ' | query=' + (r.query_count || 0) +
            ' | hit=' + (r.hit_count || 0) +
            ' | pooled=' + (r.n_pooled || 0) +
            ' | avgScore=' + (r.avg_score || 0) +
            ' | delivered=' + (r.n_delivered || 0) +
            ' | invalid=' + (r.n_invalid || 0) +
            ' | rejected=' + (r.n_rejected || 0);
          if (smp) line += ' | invalidSample="' + smp + '"';
          return line;
        }).join('\n');
        return {
          // 2026-09-06 (实体词来源修正): 扩词同样以供需为准 — "add" 的新词必须
          // 是需求侧语言; 伞词/品类泛词即便有命中也在"weak"里点出 (交由
          // 编排器按 source/n_pooled 守卫决定停用)。
          // 2026-09-06 (F1.5): delivered/invalid/rejected = 该词的交付/标无效/
          // 判不相关计数, invalidSample = 最近一条典型无效评语 — 高无效率词型
          // (尤其评语重复出现同一形状) 说明词面与真实需求错位 → 不要仿写。
          sys: 'You are a keyword optimizer for Reddit demand discovery. Given a ' +
            'product, its supply/demand structure (demand-side profile/pain are ' +
            'the buyer language), and the current keyword list with hit stats ' +
            '(query=searches, hit=posts matched, pooled=leads pooled, ' +
            'avgScore=downweight, delivered=delivered leads, invalid=leads ' +
            'marked invalid after delivery, rejected=leads judged irrelevant at ' +
            'scoring, invalidSample=typical invalid reason), propose:\n' +
            '"add" = new keywords that would catch DEMAND the list misses — ' +
            'derive ONLY from the sd fields; BAN umbrella/generic category terms ' +
            '(e.g. "aso tools", "app marketing") that match general chatter or ' +
            'competitor ads instead of the demand profile. Words whose shape ' +
            'matches the high-invalid or high-rejected patterns (same words, ' +
            'same wording style, same type) are ALSO banned — learn from the ' +
            'invalidSample reasons why those failed.\n' +
            '"weak" = CURRENT keywords that are clearly underperforming: near-zero ' +
            'hits/pooled, OR umbrella/category words that mostly pool generic ' +
            'chatter unrelated to the demand profile (even if pooled>0, flag them ' +
            'as weak when their wording is a category umbrella, not the pain ' +
            'language), OR words whose delivered leads are mostly marked invalid ' +
            'or rejected.\n' +
            'Reply ONLY with a JSON object: {"add":[{"kw":"...","kw_type":' +
            '"entity|tail|competitor|comment"}], "weak":["kw1","kw2"]}. ' +
            'max 5 add, max 3 weak. Same language as the sd/product.',
          user: 'SUPPLY: ' + (sd.supply_side || '') +
            '\nDEMAND (target audience): ' + (sd.demand_side || '') +
            '\nPAIN (first person): ' + (sd.demand_pain || '') +
            '\n\nPRODUCT (reference only):\n' + product +
            '\n\nCURRENT KEYWORDS:\n' + (list || '(empty)'),
        };
      },
    };
  }

  // 编排器主入口: 打开订阅时 (openWorkbench 内调) — 只补齐缺的, 一次性
  // ① sd 空且引擎配置 → 自动生成供需 (一次 LLM → vibe_sd_update)
  // ② 词表空 → 自动生成初始词 (一次 LLM → 批量 vibe_keyword_add)
  // ③ 健康缺口 (gap && collecting_ok) → 自动扩词 (≤6/日; kwOpt → add+weak
  //    retire → vibe_opt_log) — 返回 {sd:bool, kw:bool, opt:bool|null}
  async function orchestrate(sub) {
    var out = { sd: false, kw: false, opt: null, skipped: false };
    if (!sub) return out;
    var s = sub;
    // 引擎未配置 → 跳过 LLM 步 (数据采集不受影响; 配好 key 打开即自动补齐)
    if (!eng.cfg || !eng.cfg.key) {
      engLogLine('', T('orch.noCfg'));
      out.skipped = true;
      return out;
    }
    // 仅 active 订阅编排 (cancelled/pending 跳过)
    if (s.status !== 'active') return out;
    var tpl = orchPrompts();
    var hasCfg = !!(eng.cfg && eng.cfg.key);
    if (!hasCfg) return out;
    try {
      // ① 供需缺失 → 自动生成
      var sd = {};
      try { if (s.sd_json) sd = JSON.parse(s.sd_json) || {}; } catch (e) { sd = {}; }
      var sdReady = !!(sd.supply_side && sd.demand_side && sd.demand_pain);
      if (!sdReady) {
        engLogLine('', T('orch.sdGen'));
        try {
          var p = tpl.sdGen(s.product);
          var sdObj = await engChatJson(p.sys, p.user, eng.cfg, 1200);
          var sdClean = {
            supply_side: String(sdObj.supply_side || sd.supply_side || '').slice(0, 800),
            demand_side: String(sdObj.demand_side || sd.demand_side || '').slice(0, 800),
            core_friction: String(sdObj.core_friction || sd.core_friction || '').slice(0, 800),
            demand_pain: String(sdObj.demand_pain || sd.demand_pain || '').slice(0, 800),
          };
          if (sdClean.demand_side && sdClean.demand_pain) {
            var u = await call('vibe_sd_update', {
              subscription_id: s.id,
              supply_side: sdClean.supply_side, demand_side: sdClean.demand_side,
              core_friction: sdClean.core_friction, demand_pain: sdClean.demand_pain,
            });
            if (u && u.ok) {
              if (state.curSub && state.curSub.id === s.id) {
                state.curSub.sd_json = JSON.stringify(u.sd_json || sdClean);
                sdFillForm();
                engRender();
              }
              s.sd_json = JSON.stringify(sdClean);
              sd = sdClean;
              out.sd = true;
              engLogLine('ok', T('orch.sdOk'));
            } else {
              engLogLine('err', T('orch.sdFail') + ' — ' + ((u && u.error) || ''));
            }
          } else {
            engLogLine('err', T('orch.sdEmpty'));
          }
        } catch (e2) {
          engLogLine('err', T('orch.sdFail') + ' — ' + ((e2 && e2.message) || ''));
        }
      }
      // ② 词表空 → 自动生成初始词 (依赖 product_id>0)
      var kwR = await call('vibe_keywords', { subscription_id: s.id, status: 'all' })
        .catch(function () { return null; });
      var rows = (kwR && kwR.ok && kwR.data && kwR.data.keywords) || [];
      var activeRows = rows.filter(function (r) { return r.status === 'active'; });
      if (!activeRows.length) {
        engLogLine('', T('orch.kwInit'));
        try {
          var pk = tpl.kwInit(s.product, sd);
          var kwObj = await engChatJson(pk.sys, pk.user, eng.cfg, 1600);
          var kws = (kwObj.keywords || []).filter(function (k) {
            return k && String(k.kw || '').trim();
          }).slice(0, 14);
          // 2026-09-06 A: 批量工具 — 初始词 1 次调用 (不再逐词占限流窗)
          var kwPayload = kws.map(function (k) {
            var kt2 = k.kw_type;
            if (['entity', 'tail', 'competitor', 'comment'].indexOf(kt2) === -1) kt2 = 'tail';
            return { kw: String(k.kw).trim().slice(0, 120), kw_type: kt2 };
          });
          var added = 0;
          if (kwPayload.length) {
            var br = await call('vibe_keyword_add_batch', {
              subscription_id: s.id, keywords: kwPayload, source: 'auto',
            }).catch(function () { return null; });
            if (br && br.ok) added = br.added != null ? br.added : 0;
          }
          if (added > 0) {
            out.kw = true;
            engLogLine('ok', T('orch.kwInitOk', { n: added }));
            kwCacheDrop(s.id); // 词表变更 → 缓存失效
            if (wbTab === 'kw') renderKwMgr();
          } else {
            engLogLine('err', T('orch.kwInitFail'));
          }
        } catch (e3) {
          engLogLine('err', T('orch.kwInitFail') + ' — ' + ((e3 && e3.message) || ''));
        }
        return out; // 初始词刚建, 尚无命中统计 → 本轮不扩词
      }
      // ③ 承诺缺口 → 自动扩词 (每日 ≤6 次, localStorage 防抖)
      if (!s.id) return out;
      var h = await call('vibe_sub_health', { subscription_id: s.id })
        .catch(function () { return null; });
      var health = (h && h.ok && h.data) || null;
      var today = new Date();
      var dayKey = today.getFullYear() + '-' + String(today.getMonth() + 1).padStart(2, '0') +
        '-' + String(today.getDate()).padStart(2, '0');
      var cnt = 0;
      try {
        var raw = localStorage.getItem(ORCH_KEY + s.id);
        if (raw) {
          var rec = JSON.parse(raw);
          if (rec.d === dayKey) cnt = Number(rec.n) || 0;
        }
      } catch (e4) { cnt = 0; }
      if (health && health.gap && health.collecting_ok && cnt < ORCH_DAILY_MAX) {
        engLogLine('', T('orch.gap'));
        try {
          var po = tpl.kwOpt(s.product, sd, activeRows);
          var optObj = await engChatJson(po.sys, po.user, eng.cfg, 1600);
          var addList = (optObj.add || []).filter(function (k) {
            return k && String(k.kw || '').trim();
          }).slice(0, 5);
          var weakList = (optObj.weak || []).map(function (w) {
            return String(w || '').trim().toLowerCase();
          }).filter(Boolean).slice(0, 3);
          // 保护: manual 词不自动停 (用户自己管); 有 pooled 的词不停
          // 2026-09-06 (病词可停): auto 词, 且 (无池化) 或 (avg_score 深负 ≤-6 —
          // 大量 irrelevant 反馈降权) 才可停; manual 始终受保护
          var weakSafe = activeRows.filter(function (r) {
            return r.source !== 'manual' &&
              ((r.n_pooled || 0) === 0 || (r.avg_score || 0) <= -6) &&
              weakList.indexOf(String(r.kw).toLowerCase()) !== -1;
          }).slice(0, 3).map(function (r) { return r.kw; });
          // 新词不得与现词重复
          var have = {};
          activeRows.forEach(function (r) { have[String(r.kw).toLowerCase()] = 1; });
          var addNew = addList.filter(function (k) {
            return !have[String(k.kw).toLowerCase()];
          });
          var nAdd = 0, nRet = 0;
          // 2026-09-06 A: 批量工具 — 缺口扩词 1 次调用
          var addPayload = addNew.map(function (k) {
            var kt3 = k.kw_type;
            if (['entity', 'tail', 'competitor', 'comment'].indexOf(kt3) === -1) kt3 = 'tail';
            return { kw: String(k.kw).trim().slice(0, 120), kw_type: kt3 };
          });
          if (addPayload.length) {
            var br2 = await call('vibe_keyword_add_batch', {
              subscription_id: s.id, keywords: addPayload, source: 'auto',
            }).catch(function () { return null; });
            if (br2 && br2.ok) nAdd = br2.added != null ? br2.added : 0;
          }
          for (var r2 = 0; r2 < weakSafe.length; r2++) {
            var rr = await call('vibe_keyword_remove', {
              subscription_id: s.id, kw: weakSafe[r2], force: true,
            }).catch(function () { return null; });
            if (rr && rr.ok) nRet++;
          }
          // 优化事件落点 (B2) — 即使 add=0 也记录 (缺口仍在, 防空转可见)
          await call('vibe_opt_log', {
            subscription_id: s.id,
            outcome: nAdd > 0 || nRet > 0 ? 'optimized' : 'skipped',
            reason: '+' + nAdd + '词/-' + nRet + '词',
            n_new_kw: nAdd, n_replaced: nRet,
          }).catch(function () { return null; });
          cnt += 1;
          try {
            localStorage.setItem(ORCH_KEY + s.id, JSON.stringify({ d: dayKey, n: cnt }));
          } catch (e5) { /* ignore */ }
          if (nAdd > 0 || nRet > 0) {
            out.opt = { add: nAdd, ret: nRet };
            engLogLine('ok', T('orch.gapOk', { add: nAdd, ret: nRet }));
            kwCacheDrop(s.id); // 词表变更 → 缓存失效
            if (wbTab === 'kw') renderKwMgr();
          } else {
            engLogLine('', T('orch.gapNoChange'));
          }
        } catch (e6) {
          engLogLine('err', T('orch.gapFail') + ' — ' + ((e6 && e6.message) || ''));
        }
      } else if (health && !health.collecting_ok) {
        engLogLine('', T('orch.nocollect'));
      }
    } catch (e7) {
      engLogLine('err', T('orch.err') + ' — ' + ((e7 && e7.message) || ''));
    }
    return out;
  }

  // ── F8 手动入口 (仅补充 — 平时自动; 想强制重跑时用) ──
  // 手动「AI 重生成」供需: 忽略已有 sd, 用你的 LLM 重新推导四段并覆盖保存
  async function sdRegenNow() {
    var s = state.curSub;
    if (!s) return;
    if (!eng.cfg || !eng.cfg.key) {
      toast(T('sub.needEng'), 'err');
      return;
    }
    var btn = $('sdRegen');
    if (btn) busy(btn, true, '…');
    try {
      var tpl = orchPrompts();
      var p = tpl.sdGen(s.product);
      engLogLine('', T('orch.sdRegen'));
      var sdObj = await engChatJson(p.sys, p.user, eng.cfg, 1200);
      var sdClean = {
        supply_side: String(sdObj.supply_side || '').slice(0, 600),
        demand_side: String(sdObj.demand_side || '').slice(0, 600),
        core_friction: String(sdObj.core_friction || '').slice(0, 600),
        demand_pain: String(sdObj.demand_pain || '').slice(0, 600),
      };
      if (!sdClean.demand_side || !sdClean.demand_pain) {
        toast(T('orch.sdEmpty'), 'err');
        return;
      }
      var u = await call('vibe_sd_update', {
        subscription_id: s.id,
        supply_side: sdClean.supply_side, demand_side: sdClean.demand_side,
        core_friction: sdClean.core_friction, demand_pain: sdClean.demand_pain,
      });
      if (u && u.ok) {
        if (state.curSub && state.curSub.id === s.id) {
          state.curSub.sd_json = JSON.stringify(u.sd_json || sdClean);
          sdFillForm();
          engRender();
        }
        toast(T('orch.sdRegenOk'), 'ok');
      } else {
        toast((u && (u.error || u.error_en)) || T('common.error'), 'err');
      }
    } catch (e) {
      engLogLine('err', T('orch.sdFail') + ' — ' + ((e && e.message) || ''));
      toast(T('orch.sdFail'), 'err');
    } finally {
      if (btn) busy(btn, false);
    }
  }
  // 手动「立即优化」: 忽略 gap, 强制跑一轮 kwOpt (仍守 manual/有入池保护)
  async function kwOptNow() {
    var s = state.curSub;
    if (!s) return;
    if (!eng.cfg || !eng.cfg.key) {
      toast(T('sub.needEng'), 'err');
      return;
    }
    var btn = $('kwmgr-opt');
    if (btn) busy(btn, true, '…');
    try {
      var kwR = await call('vibe_keywords', { subscription_id: s.id, status: 'all' })
        .catch(function () { return null; });
      var rows = (kwR && kwR.ok && kwR.data && kwR.data.keywords) || [];
      var activeRows = rows.filter(function (r) { return r.status === 'active'; });
      if (!activeRows.length) {
        // 词表空 → 无优化目标; 先提示 (初始词由 openWorkbench 编排补)
        toast(T('orch.noKwToOpt'), 'err');
        return;
      }
      var sd = {};
      try { if (s.sd_json) sd = JSON.parse(s.sd_json) || {}; } catch (e0) { sd = {}; }
      var tpl = orchPrompts();
      var po = tpl.kwOpt(s.product, sd, activeRows);
      engLogLine('', T('orch.optNow'));
      var optObj = await engChatJson(po.sys, po.user, eng.cfg, 1600);
      var addList = (optObj.add || []).filter(function (k) {
        return k && String(k.kw || '').trim();
      }).slice(0, 5);
      var weakList = (optObj.weak || []).map(function (w) {
        return String(w || '').trim().toLowerCase();
      }).filter(Boolean).slice(0, 3);
      var weakSafe = activeRows.filter(function (r) {
        return r.source !== 'manual' &&
          ((r.n_pooled || 0) === 0 || (r.avg_score || 0) <= -6) &&
          weakList.indexOf(String(r.kw).toLowerCase()) !== -1;
      }).slice(0, 3).map(function (r) { return r.kw; });
      var have = {};
      activeRows.forEach(function (r) { have[String(r.kw).toLowerCase()] = 1; });
      var addNew = addList.filter(function (k) {
        return !have[String(k.kw).toLowerCase()];
      });
      var nAdd = 0, nRet = 0;
      // 2026-09-06 A: 批量工具 — 手动立即优化 1 次调用
      var optPayload = addNew.map(function (k) {
        var kt4 = k.kw_type;
        if (['entity', 'tail', 'competitor', 'comment'].indexOf(kt4) === -1) kt4 = 'tail';
        return { kw: String(k.kw).trim().slice(0, 120), kw_type: kt4 };
      });
      if (optPayload.length) {
        var br3 = await call('vibe_keyword_add_batch', {
          subscription_id: s.id, keywords: optPayload, source: 'auto',
        }).catch(function () { return null; });
        if (br3 && br3.ok) nAdd = br3.added != null ? br3.added : 0;
      }
      for (var r2 = 0; r2 < weakSafe.length; r2++) {
        var rr = await call('vibe_keyword_remove', {
          subscription_id: s.id, kw: weakSafe[r2], force: true,
        }).catch(function () { return null; });
        if (rr && rr.ok) nRet++;
      }
      await call('vibe_opt_log', {
        subscription_id: s.id,
        outcome: nAdd > 0 || nRet > 0 ? 'optimized' : 'skipped',
        reason: '+manual ' + nAdd + '词/-' + nRet + '词',
        n_new_kw: nAdd, n_replaced: nRet,
      }).catch(function () { return null; });
      if (nAdd > 0 || nRet > 0) {
        toast(T('orch.gapOk', { add: nAdd, ret: nRet }), 'ok');
        engLogLine('ok', T('orch.gapOk', { add: nAdd, ret: nRet }));
        kwCacheDrop(s.id); // 词表变更 → 缓存失效
        renderKwMgr();
      } else {
        toast(T('orch.gapNoChange'), 'ok');
      }
    } catch (e) {
      engLogLine('err', T('orch.gapFail') + ' — ' + ((e && e.message) || ''));
      toast(T('orch.gapFail'), 'err');
    } finally {
      if (btn) busy(btn, false);
    }
  }

  // ── 线索工作台 (2026-09-06: 相关线索 / 回收 双 tab) ──
  async function openWorkbench(sid) {
    var s = null;
    state.subs.forEach(function (x) { if (x.id === sid) s = x; });
    if (!s) { await loadSubs(true); state.subs.forEach(function (x) { if (x.id === sid) s = x; }); }
    if (!s) return;
    state.curSub = s;
    // 2026-09-06 A (缓存设计 docs/frontend-workbench-refresh-design-20260906.md §3 A):
    // 切订阅零重拉 — 从每订阅缓存恢复即时渲染; 仅首次 (idle)/上次失败 (err) 才拉
    var entry = wbEntry(sid);
    state.deliveredHist = entry.delivered.slice();
    state.recycled = entry.recycled.slice();
    state.wbDelState = entry.dState === 'ok' ? 'ok' : (entry.dState === 'err' ? 'err' : 'loading');
    state.wbRecState = entry.rState === 'ok' ? 'ok' : (entry.rState === 'err' ? 'err' : 'loading');
    // 2026-09-06 队列 (docs/account-scoring-queue-design-20260906.md — Q1/Q5):
    // 打开订阅 = 纯视图: 统计用队列/loadSubs 维护的每订阅新鲜 stats (零拉取);
    // 不再自动 orchestrate/评分 — 仅新订阅首开做一次性 setup 编排 (词/供需)
    var est = entry.stats;
    if (est && est.at && (Date.now() - est.at < 120000)) {
      state.curStats = { new: est.new || 0, sent: est.sent || 0,
        delivered: est.delivered || 0, rejected: est.rejected || 0 };
    } else if (s.stats) {
      state.curStats = {
        new: s.stats.new != null ? s.stats.new : (Number(s.new_leads || 0)),
        sent: s.stats.sent != null ? s.stats.sent : 0,
        delivered: s.stats.delivered != null ? s.stats.delivered : 0,
        rejected: s.stats.rejected != null ? s.stats.rejected : 0,
      };
    } else {
      state.curStats = null;
    }
    showSkeleton(true);
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle('on', Number(items[i].getAttribute('data-sid')) === sid);
    }
    showView('wb');
    engLoadCfg();
    applyLang();
    renderWorkbenchHead();
    engLogClear();
    setWbTab('related');
    engRender();
    // 数据拉取 (A): 无缓存/上次失败才拉 — 缓存命中零 MCP、零空窗
    if (entry.dState !== 'ok') loadDelivered(sid);
    if (entry.rState !== 'ok') loadRejected(sid);
    // 2026-09-08: 切订阅后若停留在 kw/sd tab → 按新订阅重渲 (数据随订阅变)
    if (wbTab === 'kw') renderKwMgr();
    else if (wbTab === 'sd') renderSdPane();
    showSkeleton(false);
    // 队列模式: 打开零自动评分/零自动编排 (Q1/G1); 新订阅仅首开 setup
    if (eng.cfg && eng.cfg.key) qSetupIfNeeded(s);
  }

  function renderWorkbenchHead() {
    var s = state.curSub;
    if (!s) return;
    var head = $('wbHead');
    var st = s.status === 'active' ? 'active' : (s.status === 'cancelled' ? 'cancelled' : 'pending');
    var stTxt = s.status === 'active' ? T('sub.active') : (s.status === 'cancelled' ? T('sub.cancelled') : T('sub.pending'));
    var st0 = state.curStats || s.stats || {};
    var nNew = st0.new != null ? st0.new : (Number(s.new_leads || 0));
    var nSent = st0.sent != null ? st0.sent : 0;
    var nDel = st0.delivered != null ? st0.delivered : 0;
    var nRej = st0.rejected != null ? st0.rejected : 0;
    // 顶栏: 产品身份 | 库存统计 | 订阅操作 — 运行状态/控制归侧栏队列块 (账号级)
    head.innerHTML =
      '<div class="wbtop">' +
      '<div class="wbtop-l">' +
      '<div class="product">' + esc(s.product) + '</div>' +
      '<div style="margin-top:3px;color:var(--muted);font-size:12px">' +
      '<span class="st ' + st + '">' + esc(stTxt) + '</span>' +
      ' · id ' + s.id + '</div>' +
      '</div>' +
      '<div class="mini-stats wbtop-stats">' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.inPool')) + '</div><div class="num">' + nNew + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.todo')) + '</div><div class="num todo">' + nSent + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.relevant')) + '</div><div class="num rel">' + nDel + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.irrelevant')) + '</div><div class="num irr">' + nRej + '</div></div>' +
      '</div>' +
      '</div>' +
      '<div class="wbtop-ops">' +
      '<button class="btn ghost sm" id="wb-refresh">' + esc(T('wb.refresh')) + '</button>' +
      '<button class="btn ghost danger sm" id="wb-cancel">' + esc(T('sub.cancel')) + '</button>' +
      '</div>';
    var rf = $('wb-refresh');
    if (rf) rf.addEventListener('click', refreshCurrentSub);
    var cb = $('wb-cancel');
    if (cb) cb.addEventListener('click', handleCancelSub);
    updateWbTabCounts();
    qRender(); // 2026-09-06: 运行状态/控制只在侧栏队列块
  }

  // ── 词表 / Sub 命中管理 (2026-09-08: tab 内容 — 无弹卡) ──
  // 2026-09-06 A: 词表缓存失效 (增删词/扩词后调用 — 下次渲染重拉)
  function kwCacheDrop(sid) {
    if (sid && state.kwCache) delete state.kwCache[sid];
  }

  async function renderKwMgr() {
    var s = state.curSub;
    if (!s) return;
    // 2026-09-06 A: 词表 tab 缓存命中即渲染 (零 MCP — 不再每次激活拉 2 次);
    // 首次/缓存失效/手动刷新才拉
    var ce = state.kwCache && state.kwCache[s.id];
    if (ce && ce.ok) {
      renderKwList(ce.kw);
      renderSubList(ce.subs);
      return;
    }
    // 并行拉词表 + sub 命中 (串行链排队)
    var kwP = call('vibe_keywords', { subscription_id: s.id, status: 'all' });
    var subP = call('vibe_subs', { subscription_id: s.id });
    var kwR = await kwP.catch(function () { return null; });
    var subR = await subP.catch(function () { return null; });
    if (!state.curSub || state.curSub.id !== s.id) return; // 订阅切换守卫
    if (kwR && kwR.ok) {
      state.kwCache[s.id] = { kw: kwR, subs: subR, ok: true, at: Date.now() };
    }
    renderKwList(kwR);
    renderSubList(subR);
  }
  function renderKwList(r) {
    var el = $('kwmgrKwList');
    if (!el) return;
    var t = $('kwmgrKwTitle');
    if (!r || !r.ok) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('common.error')) + '</div>';
      return;
    }
    var rows = (r.data && r.data.keywords) || [];
    if (t) {
      var prod = state.curSub ? String(state.curSub.product).slice(0, 24) : '';
      t.textContent = (prod ? '[' + prod + '…] ' : '') +
        T('kwmgr.kwTitle') + ' (' + rows.length + ')';
    }
    if (!rows.length) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('kwmgr.kwEmpty')) + '</div>';
      return;
    }
    var typLbl = { tail: T('lead.kwTail'), competitor: T('lead.kwCompetitor'),
      comment: T('lead.kwComment'), entity: 'entity' };
    el.innerHTML = '<table class="kwmgr-table"><thead><tr>' +
      '<th>' + esc(T('kwmgr.kw')) + '</th><th>' + esc(T('kwmgr.type')) + '</th>' +
      '<th>' + esc(T('kwmgr.status')) + '</th><th>' + esc(T('kwmgr.source')) + '</th>' +
      '<th>query</th><th>hit</th><th>pooled</th><th>avg</th>' +
      '<th title="delivered">deliv</th><th title="invalid marks">inv</th><th></th>' +
      '</tr></thead><tbody>' + rows.map(function (k) {
        var st = k.status || 'active';
        var src = k.source === 'manual';
        var canRemove = src;
        var avgTxt = (k.avg_score != null && k.avg_score !== 0)
          ? (k.avg_score < 0 ? '<span class="avg-neg">' + k.avg_score + '</span>' : k.avg_score)
          : '0';
        var smp = String(k.invalid_sample || '').replace(/\n/g, ' ').slice(0, 80);
        return '<tr data-kw="' + esc(k.kw) + '">' +
          '<td class="kw-txt"><span class="kw-t" data-kw="' + esc(k.kw) + '"' +
          (smp ? ' title="' + esc(T('kwmgr.invSample') + ': ' + smp) + '"' : '') + '>' +
          esc(k.kw) + '</span></td>' +
          '<td>' + esc(typLbl[k.kw_type] || k.kw_type || '') + '</td>' +
          '<td><span class="st-kw ' + esc(st) + '">' + esc(st) + '</span></td>' +
          '<td>' + (src ? '<span class="src-manual">manual</span>'
            : '<span class="src-auto">auto</span>') + '</td>' +
          '<td class="num">' + (k.query_count != null ? k.query_count : 0) + '</td>' +
          '<td class="num">' + (k.hit_count != null ? k.hit_count : 0) + '</td>' +
          '<td class="num">' + (k.n_pooled != null ? k.n_pooled : 0) + '</td>' +
          '<td class="num">' + avgTxt + '</td>' +
          '<td class="num">' + (k.n_delivered != null ? k.n_delivered : 0) + '</td>' +
          '<td class="num' + ((k.n_invalid || 0) > 0 ? ' avg-neg' : '') + '">' +
          (k.n_invalid != null ? k.n_invalid : 0) + '</td>' +
          '<td>' + (canRemove
            ? '<button class="btn ghost danger sm kwmgr-del" data-kw="' + esc(k.kw) + '">✕</button>'
            : '') + '</td>' +
          '</tr>';
      }).join('') + '</tbody></table>';
    // 词点击 → 展示详情? 简单提示 (手动覆盖 auto 由 add 同词实现)
    el.querySelectorAll('.kwmgr-del').forEach(function (b) {
      b.addEventListener('click', function () {
        var kw = b.getAttribute('data-kw');
        removeKw(safeKw(kw));
      });
    });
  }
  function renderSubList(r) {
    var el = $('kwmgrSubList');
    if (!el) return;
    var t = $('kwmgrSubTitle');
    if (!r || !r.ok) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('common.error')) + '</div>';
      return;
    }
    var rows = (r.data && r.data.subs) || [];
    if (t) {
      var prod2 = state.curSub ? String(state.curSub.product).slice(0, 24) : '';
      t.textContent = (prod2 ? '[' + prod2 + '…] ' : '') +
        T('kwmgr.subTitle') + ' (' + rows.length + ')';
    }
    if (!rows.length) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('kwmgr.subEmpty')) + '</div>';
      return;
    }
    el.innerHTML = '<table class="kwmgr-table"><thead><tr>' +
      '<th>subreddit</th><th>' + esc(T('lead.inPool')) + '</th><th>new</th>' +
      '<th>sent</th><th>' + esc(T('lead.relevant')) + '</th>' +
      '<th>' + esc(T('lead.irrelevant')) + '</th></tr></thead><tbody>' +
      rows.map(function (s) {
        return '<tr><td>r/' + esc(s.sub) + '</td>' +
          '<td class="num">' + s.pooled + '</td>' +
          '<td class="num">' + s.new + '</td>' +
          '<td class="num">' + s.sent + '</td>' +
          '<td class="num">' + s.delivered + '</td>' +
          '<td class="num">' + s.rejected + '</td></tr>';
      }).join('') + '</tbody></table>';
  }
  function safeKw(kw) {
    return String(kw || '').trim();
  }
  async function removeKw(kw) {
    var s = state.curSub;
    if (!s || !kw) return;
    if (!window.confirm(T('kwmgr.delConfirm') + ' 「' + kw + '」')) return;
    try {
      var r = await call('vibe_keyword_remove', { subscription_id: s.id, kw: kw });
      if (r && r.ok) {
        toast(T('kwmgr.delOk'), 'ok');
        kwCacheDrop(s.id); // 变更 → 缓存失效
        renderKwMgr();
      } else {
        toast((r && (r.error || r.error_en)) || T('kwmgr.delFail'), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('kwmgr.delFail'), 'err');
    }
  }
  async function addKw() {
    var s = state.curSub;
    var inp = $('kwmgr-add-kw');
    if (!s || !inp) return;
    var kw = safeKw(inp.value);
    if (!kw) { toast(T('kwmgr.addNeed'), 'err'); return; }
    var typ = ($('kwmgr-add-type') && $('kwmgr-add-type').value) || 'tail';
    var btn = $('kwmgr-add-btn');
    busy(btn, true, '…');
    try {
      var r = await call('vibe_keyword_add', { subscription_id: s.id, kw: kw, kw_type: typ });
      if (r && r.ok) {
        inp.value = '';
        toast(T('kwmgr.addOk') + '「' + kw + '」', 'ok');
        kwCacheDrop(s.id); // 变更 → 缓存失效
        renderKwMgr();
      } else {
        toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    } finally {
      busy(btn, false);
    }
  }

  function backToSubs() {
    eng.stopReq = true;
    state.curSub = null;
    state.recycled = [];
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) items[i].classList.remove('on');
    showView('subs');
    loadSubs(true);
    renderTopStats();
    startSubTimer();
  }

  // ── 健康仪表 (2026-09-08 F3/F4: 承诺交付管理 — 侧栏「健康」入口) ──
  // 徽章语义: 采集不足 (collecting_ok=false) > 欠产 (gap) > 正常
  function healthBadge(h) {
    var t = h.tier || 'free';
    if (!t || t === 'free') return { cls: 'ok', txt: T('health.free') };
    if (!h.collecting_ok) return { cls: 'err', txt: T('health.nocollect') };
    if (!h.gap) return { cls: 'ok', txt: T('health.ok') };
    if (h.gap_reason === 'stock_low') return { cls: 'warn', txt: T('health.stockLow') };
    return { cls: 'warn', txt: T('health.underLine') };
  }
  function openHealth() {
    eng.stopReq = true;
    state.curSub = null;
    state.recycled = [];
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) items[i].classList.remove('on');
    showView('health');
    applyLang();
    // 刷新订阅列表 (健康数据基于最新状态 — 新建/取消即时反映)
    loadSubs(true).then(function () { renderHealth(); });
  }
  function renderHealthBadge(n) {
    var b = $('sideHealthBadge');
    if (b) {
      if (n > 0) { b.style.display = ''; b.textContent = n; }
      else { b.style.display = 'none'; b.textContent = ''; }
    }
  }
  function renderHealth() {
    var list = $('healthList'), sum = $('healthSum'), note = $('healthNote');
    if (!list) return;
    if (!state.subs || !state.subs.length) {
      list.innerHTML = '<div class="empty"><div class="empty-ico">♥</div><b>' +
        esc(T('health.noSub')) + '</b></div>';
      if (sum) sum.innerHTML = '';
      renderHealthBadge(0);
      return;
    }
    list.innerHTML = '<div class="empty"><b>' + esc(T('common.loading')) + '</b></div>';
    if (sum) sum.innerHTML = '';
    var active = state.subs.filter(function (s) { return s.status === 'active'; });
    // 逐个取健康 — 后端纯查询零 LLM; 串行避免限流噪音
    var results = [];
    (function next(i) {
      if (i >= active.length) { renderHealthDone(active, results, list, sum, note); return; }
      call('vibe_sub_health', { subscription_id: active[i].id })
        .then(function (r) {
          results.push({ sub: active[i], h: (r && r.ok && r.data) || null, err: !(r && r.ok) });
          next(i + 1);
        })
        .catch(function () {
          results.push({ sub: active[i], h: null, err: true });
          next(i + 1);
        });
    })(0);
  }
  function renderHealthDone(active, results, list, sum, note) {
    var nGap = 0, nNoCollect = 0, nOk = 0, nFree = 0;
    var html = results.map(function (row) {
      var h = row.h;
      if (!h) return healthRow(row.sub, null);
      if (!h.tier || h.tier === 'free') { nFree++; return healthRow(row.sub, h); }
      if (!h.collecting_ok) nNoCollect++;
      else if (h.gap) nGap++;
      else nOk++;
      return healthRow(row.sub, h);
    }).join('');
    list.innerHTML = html || '<div class="empty">' + esc(T('health.noActive')) + '</div>';
    // 卡片点击 → 打开订阅工作台
    list.querySelectorAll('.health-card').forEach(function (card) {
      card.addEventListener('click', function () {
        var sid = Number(card.getAttribute('data-sid'));
        if (sid) openWorkbench(sid);
      });
    });
    if (sum) {
      var b = state.balance || {};
      var cq = b.claim_quota || {};
      var q = b.quota || {};
      var qUsed = cq.month_used != null ? cq.month_used : (q.used != null ? q.used : '–');
      var qLimit = cq.month_limit != null ? cq.month_limit : (q.limit != null ? q.limit : '–');
      sum.innerHTML =
        '<div class="mini-stat"><div class="lbl">' + esc(T('top.tier')) + '</div><div class="num">' +
        esc(b.tier || 'free') + '</div></div>' +
        '<div class="mini-stat"><div class="lbl">' + esc(T('top.quota')) + '</div><div class="num">' +
        esc(qUsed) + '/' + esc(qLimit) + '</div></div>' +
        '<div class="mini-stat"><div class="lbl">' + esc(T('health.okN')) + '</div><div class="num ok">' +
        nOk + '</div></div>' +
        '<div class="mini-stat"><div class="lbl">' + esc(T('health.gapN')) + '</div><div class="num' +
        (nGap ? ' warn' : '') + '">' + nGap + (nNoCollect ? ' +' + nNoCollect : '') + '</div></div>';
    }
    if (note) {
      note.textContent = T('health.note');
    }
    renderHealthBadge(nGap + nNoCollect);
  }
  function healthRow(sub, h) {
    var st = sub.status === 'active' ? 'active' : (sub.status === 'cancelled' ? 'cancelled' : 'pending');
    var stTxt = sub.status === 'active' ? T('sub.active') : (sub.status === 'cancelled' ? T('sub.cancelled') : T('sub.pending'));
    var badge = h ? healthBadge(h) : { cls: 'warn', txt: T('health.loadFail') };
    var lineTxt = '–', poolTxt = '–', stockTxt = '–', lastTxt = T('health.noOpt');
    if (h) {
      lineTxt = h.tier && h.tier !== 'free' ? String(h.line) : '–';
      poolTxt = String(h.pooled_today);
      stockTxt = String(h.stock);
      if (h.last_opt && h.last_opt.ts) {
        lastTxt = String(h.last_opt.ts).slice(5, 16).replace('T', ' ') +
          (h.last_opt.n_new ? ' +' + h.last_opt.n_new : '') +
          (h.last_opt.n_replaced ? ' −' + h.last_opt.n_replaced : '');
      }
    }
    var quotaTxt = h && h.tier && h.tier !== 'free' ? esc(String(h.tier)) : 'free';
    return '<div class="health-card" data-sid="' + sub.id + '" role="button" tabindex="0">' +
      '<div class="hc-prod"><div class="p">' + esc(sub.product) + '</div>' +
      '<div class="m"><span class="st ' + st + '">' + esc(stTxt) + '</span>' +
      ' · id ' + sub.id + ' · ' + quotaTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.line')) + '</div><div class="num">' + lineTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.pooled')) + '</div><div class="num">' + poolTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.stock')) + '</div><div class="num">' + stockTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.lastOpt')) + '</div><div class="num" style="font-size:12px">' + esc(lastTxt) + '</div></div>' +
      '<div><span class="hb ' + badge.cls + '">' + esc(badge.txt) + '</span></div>' +
      '</div>';
  }

  // 工作台 tab (2026-09-08 四 tab 平级: related/recycle/kw/sd)
  var wbTab = 'related';
  var WB_TABS = ['related', 'recycle', 'kw', 'sd'];
  var WB_PANES = {
    related: 'related-pane', recycle: 'recycle-pane',
    kw: 'kw-pane', sd: 'sd-pane',
  };
  function setWbTab(tab) {
    var on = WB_TABS.indexOf(tab) !== -1 ? tab : 'related';
    wbTab = on;
    WB_TABS.forEach(function (t) {
      var btn = $('wbTab' + (t === 'related' ? 'Related' : t === 'recycle' ? 'Recycle' : t === 'kw' ? 'Kw' : 'Sd'));
      if (btn) {
        btn.classList.toggle('on', t === on);
        btn.setAttribute('aria-selected', t === on ? 'true' : 'false');
      }
      var pane = $(WB_PANES[t]);
      if (pane) pane.classList.toggle('on', t === on);
    });
    // 激活时按需渲染 (首次或数据缺失才拉)
    if (on === 'related') renderRelatedPane();
    else if (on === 'recycle') renderRecyclePane();
    else if (on === 'kw') renderKwPane();
    else if (on === 'sd') renderSdPane();
  }
  // 词表/Sub tab 内容 (2026-09-08: 从弹卡改 tab — 无重拉缓存: 每次激活刷新成本低,
  // 但列表数据变化少 → 仅激活时拉一次, 保留上次结果)
  function renderKwPane() {
    renderKwMgr();
  }
  // 供需 tab 内容
  function renderSdPane() {
    sdFillForm();
    var t3 = $('sdPaneTitle');
    if (t3) t3.textContent = '[' + String((state.curSub && state.curSub.product) || '').slice(0, 24) + '…] supply / demand — judgement scope';
    // 2026-09-06 C: 供需 tab 顶部常驻完整产品描述 (截断后的唯一工作台内入口)
    var pt = $('sdProdTxt');
    if (pt) pt.textContent = (state.curSub && state.curSub.product) || '';
    var st = $('sdStatus');
    if (st) st.textContent = '';
  }
  // 2026-09-06 A: 每订阅工作台缓存条目 (视图数组 + 加载状态)
  function wbEntry(sid) {
    if (!state.wbCache[sid]) {
      state.wbCache[sid] = { delivered: [], recycled: [], dState: 'idle', rState: 'idle', at: 0 };
    }
    return state.wbCache[sid];
  }

  // ── 2026-09-06 B: 工作台缓存会话持久化 (F5/重开不重拉) ──
  // sessionStorage per account — 关标签清 (每标签会话); 持久化去掉 body
  // (详情按需取), 保留 preview/stats。
  var WBC_KEY_PREFIX = 'vibedollar_wbc_';
  function wbPersist() {
    try {
      if (!state.apiKey) return;
      var out = {};
      Object.keys(state.wbCache).forEach(function (sid) {
        var e = state.wbCache[sid];
        if (!e) return;
        var strip = function (arr) {
          return (arr || []).map(function (r) {
            var o = {};
            Object.keys(r).forEach(function (k) { if (k !== 'body') o[k] = r[k]; });
            return o;
          });
        };
        out[sid] = {
          delivered: strip(e.delivered), recycled: strip(e.recycled),
          dState: e.dState === 'ok' ? 'ok' : 'idle',
          rState: e.rState === 'ok' ? 'ok' : 'idle',
          at: e.at || 0,
        };
        if (e.stats) out[sid].stats = e.stats;
      });
      sessionStorage.setItem(WBC_KEY_PREFIX + state.apiKey, JSON.stringify(out));
    } catch (e) { /* 存储满等忽略 */ }
  }
  function wbRestore() {
    try {
      if (!state.apiKey) return;
      var raw = sessionStorage.getItem(WBC_KEY_PREFIX + state.apiKey);
      if (!raw) return;
      var c = JSON.parse(raw) || {};
      Object.keys(c).forEach(function (sid) {
        var e = c[sid];
        if (!e || !Array.isArray(e.delivered) || !Array.isArray(e.recycled)) return;
        e.dState = e.dState === 'ok' ? 'ok' : 'idle';
        e.rState = e.rState === 'ok' ? 'ok' : 'idle';
        state.wbCache[sid] = e;
      });
    } catch (e) { /* 坏数据忽略 */ }
  }

  // 手动刷新: 强制重拉当前订阅两列表 (缓存覆盖)
  function refreshCurrentSub() {
    var s = state.curSub;
    if (!s) return;
    loadDelivered(s.id);
    loadRejected(s.id);
  }

  function updateWbTabCounts() {
    var nr = $('wbTabRelatedN'), nc = $('wbTabRecycleN');
    // 徽章取后端权威库存 (curStats — list_subs stats; 管道批内实时更新;
    // 列表拉取成功后按返回 total 校正 — §2.3)
    var st0 = state.curStats || (state.curSub && state.curSub.stats) || {};
    var nDel = st0.delivered != null ? st0.delivered : state.deliveredHist.length;
    var nRej = st0.rejected != null ? st0.rejected : state.recycled.length;
    if (nr) nr.textContent = nDel;
    if (nc) nc.textContent = nRej;
  }

  // 回收列表 = 后端 rejected 历史 — 2026-09-06 A: 按 sid 写缓存,
  // 仅当仍是当前订阅才更新视图; 失败自动重试一次后仍败 → err 态 (不伪空)
  async function loadRejected(sid, tryAgain) {
    sid = sid || (state.curSub && state.curSub.id) || 0;
    if (!sid) return;
    if (state.curSub && state.curSub.id === sid) state.wbRecState = 'loading';
    try {
      // 2026-09-06 A: 列表不带全文 (include_body=false) — 详情正文按需取
      var r = await call('vibe_rejected', { subscription_id: sid, limit: 500, include_body: false });
      if (!r || !r.ok) { throw new Error((r && (r.error || r.error_en)) || 'bad resp'); }
      var rows = (r.data && r.data.rejected) || [];
      var entry = wbEntry(sid);
      entry.recycled = rows.map(function (x) {
        return {
          id: x.id, title: x.title || '(untitled)', url: x.url || '',
          subreddit: x.subreddit || '?', body: x.body || '',
          body_preview: x.body_preview || '',
          reason: x.reason || '', score: x.score != null ? x.score : 0,
          found_at: x.rejected_at || '', kw_type: x.kw_type || 'tail',
          kw: x.kw || '', recovered_at: null,
        };
      });
      entry.rState = 'ok';
      entry.at = Date.now();
      if (state.curSub && state.curSub.id === sid) {
        state.recycled = entry.recycled.slice();
        state.wbRecState = 'ok';
        renderRecyclePane();
        updateWbTabCounts();
      }
      wbPersist(); // 2026-09-06 B: 会话持久化 (F5 不重拉)
    } catch (e) {
      wbEntry(sid).rState = 'err';
      if (state.curSub && state.curSub.id === sid) {
        state.wbRecState = 'err';
        renderRecyclePane();
      }
      if (!tryAgain) {
        await sleep(900);
        if (state.curSub) loadRejected(sid, true);
      }
    }
  }

  // 相关线索 pane = 后端已交付 (自动提交的相关 + outcome 追踪)
  // 2026-09-06 A: 同 loadRejected — 按 sid 写缓存; total 校正 delivered 徽章
  async function loadDelivered(sid, tryAgain) {
    sid = sid || (state.curSub && state.curSub.id) || 0;
    if (!sid) return;
    if (state.curSub && state.curSub.id === sid) state.wbDelState = 'loading';
    try {
      var r = await call('vibe_delivered', { limit: 100, subscription_id: sid });
      if (!r || !r.ok) { throw new Error((r && (r.error || r.error_en)) || 'bad resp'); }
      var entry = wbEntry(sid);
      entry.delivered = (r.data && r.data.delivered) || [];
      entry.dState = 'ok';
      entry.at = Date.now();
      if (state.curSub && state.curSub.id === sid) {
        state.deliveredHist = entry.delivered.slice();
        state.wbDelState = 'ok';
        // §2.3 徽章同源: 列表返回权威 total → 校正 delivered 徽章
        if (r.data && r.data.total != null && state.curStats) {
          state.curStats.delivered = r.data.total;
        }
        renderRelatedPane();
        renderWorkbenchHead();
        updateWbTabCounts();
      }
      wbPersist(); // 2026-09-06 B: 会话持久化 (F5 不重拉)
    } catch (e) {
      wbEntry(sid).dState = 'err';
      if (state.curSub && state.curSub.id === sid) {
        state.wbDelState = 'err';
        renderRelatedPane();
      }
      if (!tryAgain) {
        await sleep(900);
        if (state.curSub) loadDelivered(sid, true);
      }
    }
  }

  function renderRelatedPane() {
    var pane = $('related-pane');
    if (!pane) return;
    // 2026-09-06 A (§2.2): 加载中/失败态 — 不伪装成"空"
    if (state.wbDelState === 'loading') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loading')) + '</b></div>';
      return;
    }
    if (state.wbDelState === 'err') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loadErr')) + '</b>' +
        '<div style="margin-top:8px"><button class="btn ghost sm" id="wb-retry-del">' +
        esc(T('wb.retry')) + '</button></div></div>';
      var rb1 = $('wb-retry-del');
      if (rb1) rb1.addEventListener('click', function () {
        var s2 = state.curSub;
        if (s2) loadDelivered(s2.id);
      });
      return;
    }
    var all = state.deliveredHist;
    // 2026-09-06: 标记状态筛选视图 (全部/有效/已触达/无效/未处理)
    // outcome 归一: null/undefined/空白/字面 "''"(历史迁移默认值 bug) → 未处理
    var ocv = function (d) {
      var v = d.outcome;
      if (v == null) return '';
      v = String(v).trim();
      if (v === "''" || v === '' || v === 'null' || v === 'undefined') return '';
      return v;
    };
    var flt = state.relFilter || 'all';
    var cnt = function (v) {
      return all.filter(function (d) {
        if (v === 'un') return ocv(d) === '';
        if (v === 'all') return true;
        return ocv(d) === v;
      }).length;
    };
    var chips = [
      ['all', T('rel.fAll')], ['valid', T('rel.fValid')],
      ['contacted', T('lead.outcomeContacted')], ['invalid', T('lead.outcomeInvalid')],
      ['un', T('rel.fUn')],
    ];
    var bar = '<div class="flt" id="relFlt">' + chips.map(function (c) {
      return '<button class="flt-btn' + (flt === c[0] ? ' on' : '') + '" data-f="' + c[0] + '">' +
        esc(c[1]) + ' <i>' + cnt(c[0]) + '</i></button>';
    }).join('') + '</div>';
    if (!all.length) {
      pane.innerHTML = bar + '<div class="empty"><div class="empty-ico">✓</div><b>' +
        esc(T('lead.deliveredEmpty')) + '</b>' +
        '<div style="font-size:12px;margin-top:4px">' + esc(T('recycle.relHint')) + '</div></div>';
      bindRelFilter(pane);
      updateWbTabCounts();
      return;
    }
    var rows = all.filter(function (d) {
      if (flt === 'un') return ocv(d) === '';
      if (flt === 'all') return true;
      return ocv(d) === flt;
    });
    if (!rows.length) {
      pane.innerHTML = bar + '<div class="empty"><b>' + esc(T('rel.filterEmpty')) + '</b></div>';
      bindRelFilter(pane);
      updateWbTabCounts();
      return;
    }
    pane.innerHTML = bar + rows.map(function (d) {
      var oc = ocv(d);
      var ocTag = oc === 'valid' ? '<span class="st active">' + esc(T('lead.outcomeValid')) + '</span>'
        : oc === 'invalid' ? '<span class="st cancelled">' + esc(T('lead.outcomeInvalid')) + '</span>'
        : oc === 'contacted' ? '<span class="st pending">' + esc(T('lead.outcomeContacted')) + '</span>'
        : '';
      var reason = d.reason || '';
      var kwType = d.kw_type || 'tail';
      var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
      var kwDotCls = kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail');
      var bodyPreview = d.body ? String(d.body).slice(0, 200) : '';
      var sc = d.score != null ? Number(d.score) : null;
      return '<div class="lead" style="opacity:.94" data-id="' + d.id + '">' +
        '<div class="lead-main">' +
        '<div class="lead-top">' +
        '<span class="lead-sub">r/' + esc(d.subreddit || '?') + '</span>' +
        (ocTag ? '<span style="margin-left:auto">' + ocTag + '</span>' : '') +
        '</div>' +
        '<div class="lt" data-id="' + d.id + '">' + esc(d.title || '(untitled)') + '</div>' +
        (reason ? '<div style="margin-top:6px;font-size:12px;color:var(--muted)"><b>' + esc(T('lead.reason')) + ':</b> ' + esc(reason) + '</div>' : '') +
        (bodyPreview ? '<p class="lead-body" style="margin-top:5px">' + esc(bodyPreview) + '</p>' : '') +
        '<div class="lead-meta">' +
        '<span class="mi meta-kw"><span class="kwdot ' + kwDotCls + '"></span>' + esc(kwLbl) + '</span>' +
        (d.kw ? '<span class="mi meta-kw">' + esc(T('kwmgr.kw')) + ': <b>' + esc(d.kw) + '</b></span>' : '') +
        (sc != null ? '<span class="mi">' + esc(T('lead.score')) + ': <b>' + sc + '</b></span>' : '') +
        (d.delivered_at ? '<span class="mi">' + esc(T('lead.delivered')) + ': <b>' + esc(fmt(d.delivered_at)) + '</b></span>' : '') +
        (d.url ? '<span class="mi"><a href="' + esc(normUrl(d.url)) + '" target="_blank" rel="noopener">' + esc(T('lead.openReddit')) + '</a></span>' : '') +
        '</div>' +
        '</div>' +
        '<div class="lead-side">' +
        '<button class="btn ok sm oc-valid" data-id="' + d.id + '"' + (oc === 'valid' ? ' disabled' : '') + '>' + esc(T('lead.markValid')) + '</button>' +
        '<button class="btn warn sm oc-contact" data-id="' + d.id + '"' + (oc === 'contacted' ? ' disabled' : '') + '>' + esc(T('lead.markContacted')) + '</button>' +
        '<button class="btn danger sm oc-invalid" data-id="' + d.id + '"' + (oc === 'invalid' ? ' disabled' : '') + '>' + esc(T('lead.markInvalid')) + '</button>' +
        '</div></div>';
    }).join('');
    pane.querySelectorAll('.oc-valid').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'valid'); });
    });
    pane.querySelectorAll('.oc-contact').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'contacted'); });
    });
    pane.querySelectorAll('.oc-invalid').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'invalid'); });
    });
    // 标题/正文点击 → 详情抽屉 (body 来自 lead_pool, 展示完整)
    pane.querySelectorAll('.lt').forEach(function (n) {
      n.addEventListener('click', function () {
        var id = Number(n.getAttribute('data-id'));
        var found = null;
        state.deliveredHist.forEach(function (x) { if (x.id === id) found = x; });
        if (found) openDeliveredDetail(found);
      });
    });
    bindRelFilter(pane);
    updateWbTabCounts();
  }

  // 2026-09-06: 标记状态筛选条绑定 (全部/有效/已触达/无效/未处理)
  function bindRelFilter(pane) {
    if (!pane) return;
    var btns = pane.querySelectorAll('#relFlt .flt-btn');
    for (var i = 0; i < btns.length; i++) {
      (function (b) {
        b.addEventListener('click', function () {
          state.relFilter = b.getAttribute('data-f') || 'all';
          renderRelatedPane();
        });
      })(btns[i]);
    }
  }

  function openDeliveredDetail(d) {
    var kwType = d.kw_type || 'tail';
    var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
    $('dTitle').textContent = d.title || '(untitled)';
    var ocTxt = d.outcome === 'valid' ? T('lead.outcomeValid')
      : d.outcome === 'invalid' ? T('lead.outcomeInvalid')
      : d.outcome === 'contacted' ? T('lead.outcomeContacted') : '';
    $('dBody').innerHTML =
      '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">' +
      '<span class="tag sub">r/' + esc(d.subreddit || '?') + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      (d.kw ? '<span class="tag sub">' + esc(T('kwmgr.kw')) + ': ' + esc(d.kw) + '</span>' : '') +
      (d.score != null ? '<span class="tag sub">' + esc(T('lead.score')) + ' ' + esc(d.score) + '</span>' : '') +
      (d.delivered_at ? '<span class="tag sub">' + esc(fmt(d.delivered_at)) + '</span>' : '') +
      (ocTxt ? '<span class="tag sub">' + esc(ocTxt) + '</span>' : '') +
      '</div>' +
      (d.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(d.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(d.url)) + '</a></div>' : '') +
      (d.reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body" style="color:var(--muted);font-size:12.5px">' + esc(d.reason) + '</pre>' : '') +
      '<div class="fld">' + esc(T('lead.body')) + '</div><pre class="body" id="dDelBody">' +
      (d.body ? esc(d.body) : esc(T('wb.loading'))) + '</pre>';
    openDrawer();
    // 2026-09-06: 列表不带全文 → 详情按需取 (vibe_get_delivered; 顺带记回访)
    if (!d.body && d.id) {
      call('vibe_get_delivered', { lead_id: d.id }).then(function (r) {
        var el = $('dDelBody');
        if (!el) return; // 抽屉已关
        var bd = (r && r.ok && r.data && r.data.body) || '';
        el.textContent = bd || T('lead.noBody');
        if (bd) { d.body = bd; } // 供本次会话后续直接展示
      }).catch(function () {
        var el = $('dDelBody');
        if (el) el.textContent = T('lead.noBody');
      });
    }
  }

  // 标记结果 — 2026-09-06 B (乐观 UI): 点击立即上屏 + 按钮禁用 (网络 ~1.2s
  // 后台飞), 失败回滚 + 提示 — 感知延迟趋零
  async function markDelivered(did, outcome) {
    var s = state.curSub;
    var prev = null;
    var setOut = function (arr, v) {
      arr.forEach(function (d) { if (d.id === did) d.outcome = v; });
    };
    state.deliveredHist.forEach(function (d) { if (d.id === did) prev = d.outcome; });
    // 乐观: 先上屏 (render 后按钮即禁用 — 防连点)
    setOut(state.deliveredHist, outcome);
    if (s) setOut(wbEntry(s.id).delivered, outcome);
    renderRelatedPane();
    try {
      var r = await call('vibe_mark_leads', { lead_ids: [did], outcome: outcome });
      if (r && r.ok) {
        // F1 (2026-09-06): invalid → 源词降权信号已入队 (feedback_queued>0) —
        // 下次每日回灌 (consume_feedback) 落 avg_score
        toast(outcome === 'invalid' && (r.feedback_queued || 0) > 0
          ? T('lead.outcomeInvalidFb') : T('lead.outcomeOk'), 'ok');
        wbPersist(); // 2026-09-06 B
      } else {
        throw new Error((r && (r.error || r.error_en)) || 'bad resp');
      }
    } catch (e) {
      // 失败回滚 — 仅当仍是同一订阅才回滚视图; 缓存镜像始终回滚 (原订阅)
      if (s && state.curSub && state.curSub.id === s.id) {
        setOut(state.deliveredHist, prev);
        renderRelatedPane();
      }
      if (s) setOut(wbEntry(s.id).delivered, prev);
      toast((e && e.message) || T('common.error'), 'err');
    }
  }

  // 回收 pane: 引擎判不相关 (本会话) — 可一键恢复重评
  function renderRecyclePane() {
    var pane = $('recycle-pane');
    if (!pane) return;
    // 2026-09-06 A (§2.2): 加载中/失败态 — 不伪装成"空"
    if (state.wbRecState === 'loading') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loading')) + '</b></div>';
      return;
    }
    if (state.wbRecState === 'err') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loadErr')) + '</b>' +
        '<div style="margin-top:8px"><button class="btn ghost sm" id="wb-retry-rec">' +
        esc(T('wb.retry')) + '</button></div></div>';
      var rb2 = $('wb-retry-rec');
      if (rb2) rb2.addEventListener('click', function () {
        var s3 = state.curSub;
        if (s3) loadRejected(s3.id);
      });
      return;
    }
    var rows = state.recycled;
    if (!rows.length) {
      pane.innerHTML = '<div class="empty"><div class="empty-ico">♻</div><b>' +
        esc(T('recycle.empty')) + '</b>' +
        '<div style="font-size:12px;margin-top:4px">' + esc(T('recycle.hint')) + '</div></div>';
      updateWbTabCounts();
      return;
    }
    pane.innerHTML = '<div class="deliv-hd" style="text-transform:none;font-weight:600;letter-spacing:0">' +
      esc(T('recycle.head')) + ' — <span style="opacity:.7">' + esc(T('recycle.headNote')) + '</span></div>' +
      rows.map(function (l) {
        var kwType = l.kw_type || 'tail';
        var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
        var kwDotCls = kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail');
        var reason = l.reason || '';
        // 2026-09-06 A: 列表无全文 — 卡预览用后端 body_preview (220) 或本会话全文
        var bodyPreview = (l.body_preview || l.body || '').slice(0, 200);
        return '<div class="lead" data-id="' + l.id + '">' +
          '<div class="lead-main">' +
          '<div class="lead-top">' +
          '<span class="lead-sub">r/' + esc(l.subreddit || '?') + '</span>' +
          '<span class="lead-raw" style="margin-left:auto">✗ ' + esc(T('lead.irrelevant')) + ' · ' + l.score + '</span>' +
          '</div>' +
          '<div class="lt" data-id="' + l.id + '">' + esc(l.title || '(untitled)') + '</div>' +
          (reason ? '<div style="margin-top:6px;font-size:12px;color:var(--muted)"><b>' + esc(T('lead.reason')) + ':</b> ' + esc(reason) + '</div>' : '') +
          (bodyPreview ? '<p class="lead-body" style="margin-top:5px">' + esc(bodyPreview) + '</p>' : '') +
          '<div class="lead-meta">' +
          '<span class="mi meta-kw"><span class="kwdot ' + kwDotCls + '"></span>' + esc(kwLbl) + '</span>' +
          (l.kw ? '<span class="mi meta-kw">' + esc(T('kwmgr.kw')) + ': <b>' + esc(l.kw) + '</b></span>' : '') +
          (l.found_at ? '<span class="mi">' + esc(T('lead.foundAt')) + ': <b>' + esc(fmt(l.found_at)) + '</b></span>' : '') +
          '</div>' +
          '</div>' +
          '<div class="lead-side">' +
          '<button class="btn warn sm act-recover" data-id="' + l.id + '">↺ ' + esc(T('recycle.recover')) + '</button>' +
          '<button class="btn ghost sm act-detail" data-id="' + l.id + '">' + esc(T('lead.detail')) + '</button>' +
          (l.url ? '<a class="btn ghost sm" href="' + esc(normUrl(l.url)) + '" target="_blank" rel="noopener">' + esc(T('lead.openReddit')) + '</a>' : '') +
          '</div></div>';
      }).join('');
    pane.querySelectorAll('.act-recover').forEach(function (b) {
      b.addEventListener('click', function () { recoverLead(Number(b.getAttribute('data-id'))); });
    });
    pane.querySelectorAll('.lt, .act-detail').forEach(function (n) {
      n.addEventListener('click', function () {
        var id = Number(n.getAttribute('data-id'));
        var found = null;
        state.recycled.forEach(function (x) { if (x.id === id) found = x; });
        if (found) openRecycleDetail(found);
      });
    });
    updateWbTabCounts();
  }

  function openRecycleDetail(lead) {
    var kwType = lead.kw_type || 'tail';
    var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
    $('dTitle').textContent = lead.title || '(untitled)';
    var hasBody = !!lead.body;
    $('dBody').innerHTML =
      '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">' +
      '<span class="tag sub">r/' + esc(lead.subreddit || '?') + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      '<span class="tag sub">✗ ' + esc(T('lead.irrelevant')) + '</span>' +
      '<span class="tag sub">' + esc(T('lead.score')) + ' ' + esc(lead.score) + '</span>' +
      (lead.found_at ? '<span class="tag sub">' + esc(fmt(lead.found_at)) + '</span>' : '') +
      '</div>' +
      (lead.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(lead.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(lead.url)) + '</a></div>' : '') +
      (lead.reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body" style="color:var(--muted);font-size:12.5px">' + esc(lead.reason) + '</pre>' : '') +
      '<div class="fld">' + esc(T('lead.body')) + '</div><pre class="body" id="dRecBody">' +
      (hasBody ? esc(lead.body) : esc(T('wb.loading'))) + '</pre>' +
      '<div class="row"><button class="btn warn sm" id="d-recover">↺ ' + esc(T('recycle.recover')) + '</button></div>';
    var rb = $('d-recover');
    if (rb) rb.addEventListener('click', function () {
      closeDrawer();
      recoverLead(lead.id);
    });
    openDrawer();
    // 2026-09-06 A: 列表无全文 → 详情按需取 (vibe_rejected_body)
    if (!hasBody && lead.id) {
      call('vibe_rejected_body', { lead_id: lead.id }).then(function (r) {
        var el = $('dRecBody');
        if (!el) return; // 抽屉已关
        if (r && r.ok) {
          el.textContent = r.body || T('lead.noBody');
        } else {
          el.textContent = T('lead.noBody');
        }
      }).catch(function () {
        var el = $('dRecBody');
        if (el) el.textContent = T('lead.noBody');
      });
    }
  }

  // ── 取消订阅 ─────────────────────────────────────────
  function handleCancelSub() {
    var s = state.curSub;
    if (!s) return;
    if (!window.confirm(T('sub.cancelConfirm'))) return;
    call('vibe_unsubscribe', { subscription_id: s.id }).then(function (r) {
      if (r && r.ok) {
        toast(T('sub.cancelledOk'), 'ok');
        backToSubs();
      } else {
        toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      }
    });
  }

  // ── 抽屉 ─────────────────────────────────────────────
  var _drawerLastFocus = null;
  function openDrawer() {
    _drawerLastFocus = document.activeElement;
    var ov = $('overlay'), dr = $('drawer');
    if (ov) ov.classList.add('on');
    if (dr) dr.classList.add('on');
    var c = $('dClose');
    if (c) { try { c.focus(); } catch (e) {} }
  }
  function closeDrawer() {
    var ov = $('overlay'), dr = $('drawer');
    if (ov) ov.classList.remove('on');
    if (dr) dr.classList.remove('on');
    if (_drawerLastFocus && document.contains(_drawerLastFocus)) {
      try { _drawerLastFocus.focus(); } catch (e) {}
    }
    _drawerLastFocus = null;
  }

  // ── 余额轻刷新 ───────────────────────────────────────
  async function loadBalanceLight() {
    try {
      var r = await call('vibe_balance', {});
      if (r && r.ok) {
        state.balance = r;
        renderTopStats();
      }
    } catch (e) { /* ignore */ }
  }

  // ── 绑定 ─────────────────────────────────────────────
  function bindEvents() {
    var as = $('auth-submit');
    if (as) as.addEventListener('click', handleAuthSubmit);
    var ak = $('auth-key');
    if (ak) ak.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') handleAuthSubmit();
    });
    var sc = $('sub-create');
    if (sc) sc.addEventListener('click', handleCreateSub);
    var dc = $('dClose');
    if (dc) dc.addEventListener('click', closeDrawer);
    var ov = $('overlay');
    if (ov) ov.addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeDrawer();
    });
    // 工作台四 tab (静态 DOM, 绑一次 — 2026-09-08)
    var tabDefs = [
      ['wbTabRelated', 'related'], ['wbTabRecycle', 'recycle'],
      ['wbTabKw', 'kw'], ['wbTabSd', 'sd'],
    ];
    tabDefs.forEach(function (d) {
      var el = $(d[0]);
      if (el) el.addEventListener('click', function () { setWbTab(d[1]); });
    });
    // 词表 tab 内容控件
    var kr = $('kwmgr-refresh');
    if (kr) kr.addEventListener('click', function () {
      if (state.curSub) kwCacheDrop(state.curSub.id); // 手动刷新 → 强制重拉
      renderKwMgr();
    });
    var kb = $('kwmgr-add-btn');
    if (kb) kb.addEventListener('click', addKw);
    var ki = $('kwmgr-add-kw');
    if (ki) ki.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') addKw();
    });
    var kt = $('kwmgr-add-type');
    if (kt) kt.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') addKw();
    });
    // 2026-09-08 F8: 手动「立即优化」 (强制跑扩词 — 平时靠承诺缺口自动)
    var kwOptBtn = $('kwmgr-opt');
    if (kwOptBtn) kwOptBtn.addEventListener('click', kwOptNow);
    // F8: 手动「AI 重生成」供需 (覆盖当前判定口径 — 用你的 LLM 重新推导)
    var sdRegenBtn = $('sdRegen');
    if (sdRegenBtn) sdRegenBtn.addEventListener('click', sdRegenNow);
    engBind();
    var sn = $('sideNew');
    if (sn) sn.addEventListener('click', function () {
      backToSubs();
      var d = $('sub-desc');
      if (d) d.focus();
    });
    var sl = $('sideLogout');
    if (sl) sl.addEventListener('click', logout);
    // 2026-09-06 队列: 侧栏开关 (账号级)
    var qt = $('qToggle');
    if (qt) qt.addEventListener('click', qToggle);
    // 健康仪表 (2026-09-08 F1: 侧栏「健康」入口 → view-health)
    var sh = $('sideHealth');
    if (sh) sh.addEventListener('click', openHealth);
    var hr = $('healthRefresh');
    if (hr) hr.addEventListener('click', renderHealth);
  }

  function init() {
    bindEvents();
    if (!window.McpClient) {
      showView('auth');
      var m = $('authNeedKey');
      if (m) m.textContent = 'Client library failed to load. Please reload.';
      return;
    }
    if (!window.VibeLang) {
      window.VibeLang = { get: function () { return 'en'; }, t: function (k) { return k; } };
    }
    applyLang();
    gate();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
