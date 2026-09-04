/**
 * vibedollar App — 产品描述 → 客户线索 可视化工作台。
 *
 * 架构（设计文档 docs/leads-workbench-ui-design-20260903.md）:
 *   纯前端零后端改动 — 直连 MCP (mcp.vibedollar.net/mcp) —
 *   复用 site/js/mcp-client.js 与 account 的 key 安全约定。
 *
 * 流程: key 门 → 订阅管理(vibe_subscribe/list_subs) → 线索工作台
 *   (vibe_leads 领取 → 卡片列表 → 详情抽屉 → vibe_submit_score 评分:
 *   相关/不相关/批量 → 成交 vibe_mark_leads)。
 *
 * 关键语义 (后端契约 — UI 必须呈现):
 *   - vibe_leads 领取 = sent (待评分) — 未评分会锁下一批 (locked+pending)。
 *   - 评分 relevant → 计配额(free 30/月 demo, 超额 $0.05/条钱包)。
 *   - source_status: locked(有待评) / waiting(池空) / exhausted(清空等下次)。
 *   - 双语: vibe 语言系统 (js/lang.js + js/app-texts.js — 全站统一切换)。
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
    curSub: null,        // 当前工作台订阅 {id, product, ...}
    leads: [],           // 待评分线索 (sent, 无 verdict) — 评分后移出
    delivered: [],       // 已交付线索 (delivered_log — 含 outcome)
    curStats: null,      // 当前订阅真实库存 {new,sent,delivered,rejected} (后端)
    loadError: false,    // 订阅首载网络错误 (2026-09-03)
    fetching: false,
  };

  var els = {};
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
  /** ES5 对象拷贝 (兼容性: 避免 {...obj} 对象展开 — 老浏览器解析崩溃空白) */
  function copyObj(obj) {
    var out = {};
    if (obj) Object.keys(obj).forEach(function (k) { out[k] = obj[k]; });
    return out;
  }
  /**
   * URL 归一化: 兼容 delivered_log 历史脏数据 'reddit:{post_id}' (v1 深挖
   * _norm_url 去重键误存 — 440 条) → https://www.reddit.com/comments/{post_id}
   * 2026-09-03 用户: 点"在 Reddit 打开原文"跳到 reddit:1xxx 错误页.
   */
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
  function maskKey(k) {
    k = String(k || '');
    return k.length <= 8 ? k : k.slice(0, 8) + '…';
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
    // 复用账户页无 toast — 用顶部 msg 风格: 显示在 sub-msg (轻量)
    var el = $('sub-msg');
    if (el) {
      el.textContent = text || '';
      el.className = 'msg ' + (kind === 'err' ? 'err' : 'ok');
      setTimeout(function () { el.className = 'msg'; }, 4000);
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

  // ── MCP 调用封装 ─────────────────────────────────────
  // 网络抖动 (ERR_NETWORK_CHANGED / 瞬时断连) 自动重试 —
  // 2026-09-03 用户: 网络切换后 MCP init 失败页面空白.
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
      console.warn('[app] MCP init failed (attempt ' + attempt + '):',
        err && err.message ? err.message : err);
      if (attempt < 3) {
        // 递增退避: 1.5s / 3s — 网络抖动恢复窗口
        return sleep(1500 * attempt).then(function () { return initMcp(attempt + 1); });
      }
      throw err; // 耗尽重试 — 交调用方显性处理
    });
  }
  async function call(name, args, _retried) {
    try {
      if (!mcp) await initMcp();
      var res = await mcp.callTool(name, args || {});
      return res || {};
    } catch (e) {
      // 传输错误 (网络抖动) 自动重试一次; 业务错误 ({ok:false}) 不重试
      var msg = (e && e.message) || '';
      var isNet = e && (e.name === 'McpTransportError' || /Failed to fetch|network|Network/i.test(msg));
      if (isNet && !_retried) {
        await sleep(1200);
        return call(name, args, true);
      }
      throw e;
    }
  }

  // ── 评分引擎 (2026-09-05: 用户自带 LLM key 前端评分 — 评完才显示) ──
  var ENG_KEY = 'vibedollar_eng_cfg';
  var eng = { cfg: null, running: false };
  function engLoadCfg() {
    try {
      var raw = sessionStorage.getItem(ENG_KEY);
      if (raw) eng.cfg = JSON.parse(raw);
    } catch (e) { eng.cfg = null; }
  }
  function engSaveCfg(c) {
    eng.cfg = c;
    try { sessionStorage.setItem(ENG_KEY, JSON.stringify(c)); } catch (e) { /* ignore */ }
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
  function engPopulateProviders() {
    var sel = $('engProvider');
    if (!sel) return;
    // 分组: OpenAI 兼容 / Anthropic / Google + Custom
    var groups = [
      ['openai', 'OpenAI-compatible'],
      ['anthropic', 'Anthropic messages'],
      ['google', 'Google'],
    ];
    var html = '';
    for (var g = 0; g < groups.length; g++) {
      var gid = groups[g][0], glbl = groups[g][1];
      var opts = '';
      var first = null;
      for (var i = 0; i < ENG_PROVIDERS.length; i++) {
        if (ENG_PROVIDERS[i].proto === gid) {
          if (!first) first = ENG_PROVIDERS[i].id;
          opts += '<option value="' + ENG_PROVIDERS[i].id + '">' +
            esc(ENG_PROVIDERS[i].name) + '</option>';
        }
      }
      html += '<optgroup label="' + esc(glbl) + '">' + opts + '</optgroup>';
    }
    html += '<optgroup label="Other"><option value="custom">Custom (OpenAI-compatible, manual URL)</option></optgroup>';
    sel.innerHTML = html;
    // 默认 DeepSeek
    var cur = eng.cfg ? eng.cfg.provider : 'deepseek';
    sel.value = cur;
    var isCustom = cur === 'custom';
    var ml = $('engModelLbl'), cl = $('engCustomUrlLbl');
    if (ml) ml.style.display = isCustom ? '' : 'none';
    if (cl) cl.style.display = isCustom ? '' : 'none';
    var pm = engProviderMeta(isCustom ? 'openai' : cur);
    var mEl = $('engModel');
    if (mEl && !isCustom) mEl.value = pm.model;
    if (mEl && isCustom) mEl.value = mEl.value || 'gpt-4o-mini';
  }
  function engProviderMeta(prov) {
    // 兼容旧 custom 值
    if (prov === 'custom' || prov === 'openai' || prov === 'deepseek') {
      var p = engProviderById(prov === 'custom' ? 'openai' : prov);
      return { id: p.id, url: p.url, model: p.model, proto: p.proto, name: p.name };
    }
    var pp = engProviderById(prov);
    return { id: pp.id, url: pp.url, model: pp.model, proto: pp.proto, name: pp.name };
  }
  function engUnscored() {
    // 待评分候选里 intent 未预评分 (unknown/空) 的 — 需要评分引擎
    return state.leads.filter(function (l) {
      if (l.verdict) return false;
      var lv = (l.intent && l.intent.level) || '';
      return !(lv === 'strong' || lv === 'medium' || lv === 'weak');
    });
  }
  function engRender() {
    var card = $('engCard');
    if (!card || !state.curSub) return;
    var todo = engUnscored();
    var n = todo.length;
    var setup = $('engSetup'), run = $('engRun'), prog = $('engProg'), logEl = $('engLog');
    var status = $('engStatus');
    if (!n) {
      card.style.display = 'none';
      return;
    }
    card.style.display = '';
    var isWb = $('view-wb') && $('view-wb').classList.contains('on');
    var onTodo = wbTab === 'todo';
    if (!isWb || !onTodo) { card.style.display = 'none'; return; }
    if (eng.running) {
      if (setup) setup.style.display = 'none';
      if (run) run.style.display = 'none';
      return;
    }
    if (status) {
      status.textContent = n + ' ' + T('eng.unscoredCount');
    }
    if (eng.cfg && eng.cfg.key) {
      if (setup) setup.style.display = 'none';
      if (run) run.style.display = '';
      if (prog) prog.style.display = 'none';
      var meta = $('engMeta');
      if (meta) {
        var pn = eng.cfg.provider === 'custom' ? 'Custom' :
          (engProviderById(eng.cfg.provider) || {}).name || eng.cfg.provider;
        meta.innerHTML = '<b>' + esc(pn) + '</b> · <b>' + esc(eng.cfg.model) + '</b> — ' +
          esc(T('eng.readyHint'));
      }
    } else {
      if (setup) setup.style.display = '';
      if (run) run.style.display = 'none';
      if (prog) prog.style.display = 'none';
      engPopulateProviders();
    }
    if (logEl) logEl.style.display = 'none';
  }
  function engBind() {
    var pv = $('engProvider');
    if (pv) pv.addEventListener('change', function () {
      var pm = engProviderMeta(pv.value);
      var isCustom = pv.value === 'custom';
      var ml = $('engModelLbl'), cl = $('engCustomUrlLbl');
      if (ml) ml.style.display = isCustom ? '' : 'none';
      if (cl) cl.style.display = isCustom ? '' : 'none';
      var m = $('engModel');
      if (m && !isCustom) m.value = pm.model;
    });
    var save = $('engSave');
    if (save) save.addEventListener('click', function () {
      var prov = $('engProvider').value;
      var key = ($('engKey').value || '').trim();
      var model = ($('engModel').value || '').trim();
      if (!key) { toast(T('eng.noKey'), 'err'); return; }
      var pm = engProviderMeta(prov);
      if (prov === 'custom') {
        var cu = ($('engCustomUrl') && $('engCustomUrl').value || '').trim();
        if (!cu) { toast('Custom provider needs a base URL', 'err'); return; }
        pm.url = cu;
        pm.id = 'custom';
      }
      engSaveCfg({ provider: pm.id, key: key, model: model || pm.model, url: pm.url, proto: pm.proto || 'openai' });
      $('engKey').value = '';
      engRender();
    });
    var go = $('engGo');
    if (go) go.addEventListener('click', function () { runScoring(); });
    var rc = $('engReconfig');
    if (rc) rc.addEventListener('click', function () {
      eng.cfg = null;
      try { sessionStorage.removeItem(ENG_KEY); } catch (e) { /* ignore */ }
      engRender();
    });
    var manual = $('engManual');
    if (manual) manual.addEventListener('click', function () {
      // 跳过引擎: 未预评分候选直接铺开 (手动逐条评)
      state._engSkipped = true;
      var card = $('engCard');
      if (card) card.style.display = 'none';
      renderLeadList();
    });
  }
  function engLogLine(cls, txt) {
    var el = $('engLog');
    if (!el) return;
    el.style.display = '';
    var d = document.createElement('div');
    d.className = cls || '';
    d.textContent = txt;
    el.appendChild(d);
  }
  async function runScoring() {
    var todo = engUnscored();
    if (!todo.length || eng.running) return;
    if (!eng.cfg || !eng.cfg.key) return;
    eng.running = true;
    var setup = $('engSetup'), run = $('engRun'), prog = $('engProg');
    if (setup) setup.style.display = 'none';
    if (run) run.style.display = 'none';
    if (prog) prog.style.display = '';
    engLogLine('', T('eng.starting'));
    var product = (state.curSub && state.curSub.product) || '';
    var total = todo.length, done = 0, rel = 0, irr = 0, errs = 0;
    var batch = [];
    var results = [];
    try {
      for (var i = 0; i < total; i++) {
        var l = todo[i];
        batch.push({ id: l.id, title: l.title || '', body: (l.body || '').slice(0, 2000) });
        // 每 8 条一批调用 (控制单次 prompt 长度)
        if (batch.length >= 8 || i === total - 1) {
          var out = await engCallLLM(batch, product);
          if (out) {
            for (var k = 0; k < out.length; k++) results.push(out[k]);
          }
          done += batch.length;
          if (done > total) done = total;
          var fill = $('engBarFill'), btxt = $('engBarTxt');
          if (fill) fill.style.width = Math.round(100 * done / total) + '%';
          if (btxt) btxt.textContent = done + ' / ' + total;
          batch = [];
        }
      }
      // 结果 → 自动 vibe_submit_score
      if (results.length) {
        engLogLine('', T('eng.submitting') + ' ' + results.length + '…');
        var r = await call('vibe_submit_score', { scores: results });
        if (r && r.ok) {
          rel = r.passed || 0; irr = r.rejected || 0;
          engLogLine('ok', T('eng.done', { rel: rel, irr: irr }));
        } else {
          errs = results.length;
          engLogLine('err', ((r && (r.error || r.error_en)) || T('common.error')));
        }
      }
    } catch (e) {
      errs = 1;
      engLogLine('err', (e && e.message) || T('common.error'));
    }
    eng.running = false;
    var fill = $('engBarFill');
    if (fill) fill.style.width = '100%';
    var progTxt = $('engBarTxt');
    if (progTxt) progTxt.textContent = T('eng.finish', { rel: rel, irr: irr });
    setTimeout(function () {
      // 评分已回传 — 刷新工作台 (relevant 进交付 / irrelevant 消失)
      state.leads = [];
      renderWorkbench();
      loadDelivered();
      fetchLeads();
      var card = $('engCard');
      if (card) card.style.display = 'none';
    }, 800);
  }
  async function engCallLLM(batch, product) {
    var cfg = eng.cfg;
    if (!cfg) return null;
    var prov = engProviderById(cfg.provider) || { proto: 'openai', url: cfg.url, model: cfg.model, name: cfg.provider };
    var model = cfg.model || prov.model || 'deepseek-chat';
    var url = (cfg.url && !provIsPreset(cfg.provider)) ? cfg.url : prov.url;
    // 统一评分指令 (英文 prompt — 用户定稿)
    var sys = 'You are a demand-discovery relevance scorer for an indie product.\n' +
      'Product to find demand for:\n' + product + '\n\n' +
      'For each Reddit post, decide: relevant = the author describes a problem/need this product could serve, ' +
      'or is actively looking for something like it. irrelevant = anything else (off-topic, casual mention, ' +
      'different meaning of a word, or no real need).\n' +
      'Reply ONLY with a JSON array, one object per post, in the same order:\n' +
      '[{"verdict":"relevant|irrelevant","score":0-100,"reason":"one short line"}]';
    var user = batch.map(function (b, i) {
      return (i + 1) + '. title: ' + b.title + '\n   body: ' + (b.body || '(no body)');
    }).join('\n\n');

    var proto = prov.proto || 'openai';
    if (proto === 'anthropic') {
      var respA = await fetch(url, {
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
      // Gemini: {contents:[{parts:[{text}]}]}, systemInstruction 支持
      var bodyG = {
        contents: [{ parts: [{ text: user }] }],
        systemInstruction: { parts: [{ text: sys }] },
        generationConfig: { temperature: 0.1, maxOutputTokens: 2000 },
      };
      var respG = await fetch(url + '/models/' + model + ':generateContent', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'x-goog-api-key': cfg.key },
        body: JSON.stringify(bodyG),
      });
      return engHandleResp(respG, batch, 'google');
    }
    // openai 兼容
    var resp = await fetch((url.endsWith('/chat/completions') ? url : url + '/chat/completions'), {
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
  function provIsPreset(id) {
    for (var i = 0; i < ENG_PROVIDERS.length; i++) {
      if (ENG_PROVIDERS[i].id === id) return true;
    }
    return false;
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
      // 容错: 去 ```json 围栏
      var m2 = txt.replace(/```json|```/g, '').trim().match(/\[[\s\S]*\]/);
      if (!m2) return null;
      try { return JSON.parse(m2[0]); } catch (e2) { return null; }
    }
  }

  // ── 语言 (vibe 统一: lang.js 管理切换, 本文件只响应) ──────────
  function applyLang() {
    if (!window.VibeLang) return;
    var map = [
      ['pgTitle', 'app.title'], ['pgTag', 'app.tagline'],
      ['authNeedKey', 'auth.needKey'], ['authDesc', 'auth.needKey'],
      ['authPasteLbl', 'auth.pasteKey'], ['auth-submit', 'auth.submitKey'],
      ['auth-register', 'auth.register'], ['subNewTitle', 'sub.new'],
      ['subNewDesc', 'sub.new'], ['subDescLbl', 'sub.descLabel'],
      ['sub-desc-hint', 'sub.descHint'], ['sub-comp-lbl', 'sub.competitorKw'],
      ['sub-create', 'sub.create'], ['sideEyebrow', 'side.eyebrow'],
      ['sideNew', 'side.new'], ['sideLogout', 'top.logout'],
      ['subEmptyTitle', 'sub.empty'], ['wbTabTodoLbl', 'wb.tabTodo'],
      ['wbTabDelivLbl', 'wb.tabDeliv'],
    ];
    map.forEach(function (pair) {
      var el = $(pair[0]);
      if (el) el.textContent = T(pair[1]);
    });
    $('sub-desc').placeholder = T('sub.descPh');
    document.title = T('app.title');
    renderTopStats();
  }

  // 语言切换 (lang.js set → apply → onVibeLang): 按当前视图重渲动态区
  window.onVibeLang = function () {
    applyLang();
    if (state.curSub) renderWorkbench();
    else if ($('view-subs') && $('view-subs').classList.contains('on')) renderSubs();
  };

  // ── 侧栏统计 (余额/配额 — 左栏) ─────────────────────
  function renderTopStats() {
    var el = $('sideStats');
    if (!el) return;
    if (!state.apiKey) { el.innerHTML = ''; return; }
    var b = state.balance || {};
    var q = b.quota || {};
    var tier = esc(b.tier || 'free');
    var credit = Number(b.credit_usd || 0).toFixed(2);
    var qUsed = q.used != null ? q.used : '–';
    var qLimit = q.limit != null ? q.limit : '–';
    var out =
      '<div class="side-stat"><div class="lbl">' + esc(T('top.tier')) + '</div><div class="val">' + tier + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('top.balance')) + '</div><div class="val">$' + credit + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('top.quota')) + '</div><div class="val">' + esc(qUsed) + '/' + esc(qLimit) + '</div></div>' +
      '<div class="side-stat"><div class="lbl">' + esc(T('quota.wallet')) + '</div><div class="val">' + (q.wallet != null ? esc(q.wallet) : '–') + '</div></div>';
    el.innerHTML = out;
  }

  // ── 视图切换 (auth/subs/wb + 左右栏 + 骨架屏) ───────
  function showSkeleton(on) {
    var sk = $('skeleton');
    if (sk) sk.classList.toggle('on', !!on);
  }
  function showView(name) {
    ['auth', 'subs', 'wb'].forEach(function (v) {
      var el = $('view-' + v);
      if (el) el.classList.toggle('on', v === name);
    });
    // 左右栏: auth 显示引导 / 登录后显示订阅导航
    var auth = name === 'auth';
    var sa = $('sideAuth'), sm = $('sideMain');
    if (sa) sa.style.display = auth ? '' : 'none';
    if (sm) sm.style.display = auth ? 'none' : '';
    showSkeleton(false);
  }

  // ── Key 门 ───────────────────────────────────────────
  var DASH_CACHE_KEY = 'vibedollar_app_dash';
  var DASH_CACHE_MS = 15000; // 15s — 打开/切回时先用缓存渲染再刷新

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
    // 有缓存先渲染 (秒开), 后台刷新; 无缓存显示骨架屏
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
      // 并发: balance + subs 同时请求 (原串行 ~2x 等待)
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
      });
    }).catch(function (err) {
      // MCP 连接失败 — 有缓存则提示重试条, 无缓存回 auth 显性错误
      showView('auth');
      applyLang();
      setMsg('auth-msg',
        T('net.failed') + ' — ' + ((err && err.message) || ''),
        true);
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
          // key 无效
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
    state.apiKey = '';
    state.subs = [];
    state.curSub = null;
    state.leads = [];
    stopSubTimer();
    try {
      sessionStorage.removeItem(KEY_STORAGE);
      sessionStorage.removeItem(DASH_CACHE_KEY);
    } catch (e) { /* ignore */ }
    $('auth-key').value = '';
    setMsg('auth-msg', '');
    showView('auth');
    applyLang();
  }

  // ── 订阅管理 ─────────────────────────────────────────
  async function loadSubs(silent) {
    try {
      var r = await call('vibe_list_subs', {});
      if (r && r.ok) {
        state.subs = (r.data && r.data.subscriptions) || [];
        state.loadError = false;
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

  // 左栏订阅导航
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
        '<span class="n-name">' + esc(s.product) +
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
        // 新订阅分析中 — 延长轮询 (60s)
        stopSubTimer();
        state.subTimer = setInterval(function () {
          if (!state.curSub) loadSubs(true);
        }, POLL_ANALYZE_MS);
      } else {
        var e = (r && r.error) || (r && r.error_en) || T('common.error');
        setMsg('sub-msg', esc(e), true);
        if (r && r.subscription_id) {
          // 重复订阅 — 给跳转
          toast(T('sub.dup') + ' (id=' + r.subscription_id + ')', 'err');
        }
      }
    } catch (e2) {
      setMsg('sub-msg', (e2 && e2.message) || T('common.error'), true);
    } finally {
      busy(btn, false);
    }
  }

  // ── 线索工作台 ───────────────────────────────────────
  async function openWorkbench(sid) {
    var s = null;
    state.subs.forEach(function (x) { if (x.id === sid) s = x; });
    if (!s) { await loadSubs(true); state.subs.forEach(function (x) { if (x.id === sid) s = x; }); }
    if (!s) return;
    state.curSub = s;
    state.leads = [];
    state.curStats = s.stats ? {
      new: s.stats.new != null ? s.stats.new : (Number(s.new_leads || 0)),
      sent: s.stats.sent != null ? s.stats.sent : 0,
      delivered: s.stats.delivered != null ? s.stats.delivered : 0,
      rejected: s.stats.rejected != null ? s.stats.rejected : 0,
    } : null;
    showSkeleton(true);
    // 左侧导航高亮当前订阅
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle('on', Number(items[i].getAttribute('data-sid')) === sid);
    }
    showView('wb');
    setWbTab('todo');
    state._engSkipped = false;
    engLoadCfg();
    applyLang();
    renderWorkbench();
    loadDelivered();
    await fetchLeads();
    showSkeleton(false);
  }

  function renderWorkbench() {
    var s = state.curSub;
    if (!s) return;
    var head = $('wbHead');
    var st = s.status === 'active' ? 'active' : (s.status === 'cancelled' ? 'cancelled' : 'pending');
    var stTxt = s.status === 'active' ? T('sub.active') : (s.status === 'cancelled' ? T('sub.cancelled') : T('sub.pending'));
    // 真实库存 (后端 stats — 2026-09-03 状态模型修复; 兜底 s.stats/s.new_leads)
    var st0 = state.curStats || s.stats || {};
    var nNew = st0.new != null ? st0.new : (Number(s.new_leads || 0));
    var nSent = st0.sent != null ? st0.sent : state.leads.filter(function (l) { return !l.verdict; }).length;
    var nDel = st0.delivered != null ? st0.delivered : state.delivered.length;
    var nRej = st0.rejected != null ? st0.rejected : 0;
    var pendingN = state.leads.filter(function (l) { return !l.verdict; }).length;
    // 来源分布 (待评分线索的 kw_type — 轻量可视化)
    var nTail = 0, nComp = 0, nComm = 0;
    state.leads.forEach(function (l) {
      var t = l.kw_type || 'tail';
      if (t === 'competitor') nComp++;
      else if (t === 'comment') nComm++;
      else nTail++;
    });
    var srcTotal = Math.max(1, state.leads.length);
    var srcBar = function (n, cls) {
      return '<div style="flex:1;min-width:70px"><div style="display:flex;justify-content:space-between;font-size:11px;color:var(--muted)"><span>' + esc(cls === 'tail' ? T('lead.kwTail') : (cls === 'competitor' ? T('lead.kwCompetitor') : T('lead.kwComment'))) + '</span><b style="color:var(--fg);font-family:ui-monospace,Consolas,monospace">' + n + '</b></div>' +
        '<div class="scbar" style="width:100%;margin-top:3px"><i class="' + cls + '" style="width:' + Math.round(100 * n / srcTotal) + '%;background:' + (cls === 'tail' ? 'var(--blue)' : cls === 'competitor' ? 'var(--amber)' : 'var(--teal)') + '"></i></div></div>';
    };
    head.innerHTML =
      '<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:flex-start">' +
      '<div><div class="product">' + esc(s.product) + '</div>' +
      '<div style="margin-top:4px;color:var(--muted);font-size:12.5px">' +
      '<span class="st ' + st + '">' + esc(stTxt) + '</span>' +
      ' · id ' + s.id + ' · ' + esc(T('sub.createdAt')) + ' ' + esc(fmt(s.created_at)) +
      '</div></div>' +
      '<div style="display:flex;gap:8px;flex-wrap:wrap">' +
      '<button class="btn sm" id="wb-back">' + esc(T('lead.back')) + '</button>' +
      (s.status === 'active' ? '<button class="btn ok sm" id="wb-fetch">' + esc(T('lead.fetch')) + '</button>' : '') +
      '<button class="btn ghost danger sm" id="wb-cancel">' + esc(T('sub.cancel')) + '</button>' +
      '</div></div>' +
      '<div class="mini-stats">' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.inPool')) + '</div><div class="num">' + nNew + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.todo')) + '</div><div class="num todo">' + nSent + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.relevant')) + '</div><div class="num rel">' + nDel + '</div></div>' +
      '<div class="mini-stat"><div class="lbl">' + esc(T('lead.irrelevant')) + '</div><div class="num irr">' + nRej + '</div></div>' +
      '</div>' +
      (state.leads.length ? '<div style="display:flex;gap:16px;margin-top:10px;padding-top:10px;border-top:1px solid var(--border)">' +
        '<div style="font-size:11px;color:var(--muted);align-self:center">' + esc(T('lead.source')) + ':</div>' +
        srcBar(nTail, 'tail') + srcBar(nComp, 'competitor') + srcBar(nComm, 'comment') +
        '</div>' : '');
    $('wb-back').addEventListener('click', function () { backToSubs(); });
    var fetchBtn = $('wb-fetch');
    if (fetchBtn) fetchBtn.addEventListener('click', function () { fetchLeads(); });
    var cancelBtn = $('wb-cancel');
    if (cancelBtn) cancelBtn.addEventListener('click', handleCancelSub);
    dispatchLeadsRender();
  }

  // 2026-09-05: 统一列表渲染决策 — 未预评分候选先进引擎队列 (评完才显示);
  // 跳过引擎或全为已预评分时铺卡片
  function dispatchLeadsRender() {
    if (state._engSkipped) { renderLeadList(); return; }
    if (engUnscored().length) {
      engRender();
      renderLeadListFiltered();
    } else {
      renderLeadList();
    }
  }

  function backToSubs() {
    state.curSub = null;
    state.leads = [];
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) items[i].classList.remove('on');
    showView('subs');
    loadSubs(true);
    renderTopStats();
    startSubTimer();
  }

  async function fetchLeads() {
    var s = state.curSub;
    if (!s || state.fetching) return;
    state.fetching = true;
    var btn = $('wb-fetch');
    if (btn) busy(btn, true, T('lead.fetching'));
    try {
      var r = await call('vibe_leads', { subscription_id: s.id, limit: LEADS_PAGE });
      if (r && r.ok) {
        var d = r.data || {};
        var fresh = d.posts || [];
        var pending = d.pending || [];
        // 后端真实库存 (2026-09-03 状态模型)
        if (d.stats) state.curStats = d.stats;
        // 新领取 → 待评分列表 (无 verdict)
        fresh.forEach(function (p) {
          var dup = state.leads.some(function (x) { return x.id === p.id; });
          if (!dup) {
            var rec = copyObj(p);
            rec.verdict = null;
            state.leads.push(rec);
          }
        });
        // locked → 已领待评分 (后端找回) — 补进待评分
        if (d.source_status === 'locked') {
          pending.forEach(function (p) {
            var dup = state.leads.some(function (x) { return x.id === p.id; });
            if (!dup) {
              var rec2 = copyObj(p);
              rec2.verdict = null;
              state.leads.push(rec2);
            }
          });
          if (pending.length) {
            toast(T('lead.pending', { n: pending.length }), 'err');
          }
        }
        renderWorkbench();
        // 2026-09-05: 未预评分候选 → 引擎队列 (评完才显示)
        dispatchLeadsRender();
        if (!fresh.length && !pending.length) {
          toast(d.source_status === 'ok' || d.source_status === 'waiting' || d.source_status === 'exhausted'
            ? T('lead.noNew') : T('lead.noNew'), 'err');
        }
      } else {
        toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    } finally {
      state.fetching = false;
      if (btn) busy(btn, false);
    }
  }

  // 2026-09-05: 只渲染已预评分候选 (未预评分在评分引擎队列 — 评完才显示)
  function renderLeadListFiltered() {
    var list = $('lead-list');
    if (!list) return;
    var todo = engUnscored();
    var prescored = state.leads.filter(function (l) {
      if (l.verdict) return false;
      var lv = (l.intent && l.intent.level) || '';
      return lv === 'strong' || lv === 'medium' || lv === 'weak';
    });
    if (prescored.length) {
      // 临时替换 leads 渲染已预评分部分
      var saved = state.leads;
      state.leads = prescored;
      renderLeadList();
      state.leads = saved;
      return;
    }
    // 无已预评分 → 空提示指向评分引擎
    list.innerHTML = '<div class="empty"><div class="empty-ico">◎</div><b>' +
      esc(T('eng.queueTitle', { n: todo.length })) + '</b>' +
      '<div style="font-size:12px;margin-top:4px">' + esc(T('eng.queueHint')) + '</div></div>';
    renderBatchBar();
    updateWbTabCounts();
  }

  function renderLeadList() {
    var list = $('lead-list');
    if (!list) return;
    // 只渲染待评分 (sent, 无 verdict) — 已评移出 (2026-09-03 状态模型)
    var leads = state.leads.filter(function (l) { return !l.verdict; });
    if (!leads.length) {
      // 空态文案与顶部统计对齐 (2026-09-05 修复: 统计来自后端 curStats,
      //   leads 为本池拉取 — 不一致时不再误报"还没有线索")
      var st0 = state.curStats || {};
      var nNew = st0.new != null ? st0.new : 0;          // 待领池
      var nSent = st0.sent != null ? st0.sent : 0;       // 已领取待评分
      var emptyTitle = '', emptyHint = '', extraBtn = '';
      if (nSent > 0) {
        // 后端说已领取 N 条待评分, 但本池为空 (拉取失败/未领) — 给领取按钮
        emptyTitle = T('lead.statsPending', { n: nSent });
        emptyHint = T('lead.emptyHint');
        extraBtn = '<button class="btn sm" style="margin-top:12px" id="lead-reload">' +
          esc(T('lead.fetch')) + '</button>';
      } else if (nNew > 0) {
        emptyTitle = T('lead.fetchPrompt');
        emptyHint = T('lead.emptyHint');
        extraBtn = '<button class="btn sm" style="margin-top:12px" id="lead-reload">' +
          esc(T('lead.fetch')) + '</button>';
      } else {
        emptyTitle = T('lead.empty');
        emptyHint = T('lead.emptyHint');
      }
      list.innerHTML = '<div class="empty"><div class="empty-ico">◎</div><b>' + esc(emptyTitle) + '</b>' +
        (emptyHint ? '<div style="font-size:12px;margin-top:4px">' + esc(emptyHint) + '</div>' : '') +
        (extraBtn || '') + '</div>';
      var rb = $('lead-reload');
      if (rb) rb.addEventListener('click', function () { fetchLeads(); });
      renderBatchBar();
      updateWbTabCounts();
      return;
    }
    list.innerHTML = leads.map(function (l) {
      var kwType = l.kw_type || 'tail';
      var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
      var kwDotCls = kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail');
      // 候选状态 (2026-09-05): intent.level ∈ strong/medium/weak = 系统已预评分;
      // unknown/空 = 未预评分 raw 候选 (score 仅为 Reddit 热度, 不放大误导)
      var level = (l.intent && l.intent.level) || '';
      var pre = (level === 'strong' || level === 'medium' || level === 'weak');
      var heatN = (l.heat_score != null) ? Number(l.heat_score) : (l.score != null ? Number(l.score) : 0);
      var intentTxt = pre
        ? '<span class="mi">' + esc(T('lead.intent')) + ': <b>' + esc(level) + '</b></span>' : '';
      var heatTxt = pre && (l.heat_score != null)
        ? '<span class="mi">' + esc(T('lead.heat')) + ': <b>' + esc(l.heat_score) + '</b>' +
          (l.heat_comments ? ' <b>💬' + esc(l.heat_comments) + '</b>' : '') + '</span>' : '';
      var foundTxt = l.found_at ? '<span class="mi">' + esc(T('lead.foundAt')) + ': <b>' + esc(fmt(l.found_at)) + '</b></span>' : '';
      var bodyPreview = l.body ? String(l.body).slice(0, 220) : '';
      var sc = pre && (l.score != null) ? Number(l.score) : null;
      var scCls = sc >= 70 ? 'hi' : (sc >= 40 ? 'mid' : 'lo');
      // 主位标记: 预评分 → 相关分大字; 未预评分 → muted 标签 (不放大热度)
      var scoreBadge = pre
        ? '<span class="lead-score" title="' + esc(T('lead.score')) + ' ' + sc + '">' +
          '<b>' + sc + '</b><span class="sb"><i class="' + scCls + '" style="width:' + Math.min(100, sc) + '%"></i></span></span>'
        : '<span class="lead-raw">' + esc(T('lead.unscored')) + '</span>';
      return '<div class="lead" data-id="' + l.id + '">' +
        '<div class="lead-main">' +
        '<div class="lead-top">' +
        '<span class="sel"><input type="checkbox" data-id="' + l.id + '" aria-label="select"></span>' +
        '<span class="lead-sub">r/' + esc(l.subreddit || '?') + '</span>' +
        scoreBadge +
        '</div>' +
        '<div class="lt" data-id="' + l.id + '">' + esc(l.title || '(untitled)') + '</div>' +
        (bodyPreview ? '<p class="lead-body">' + esc(bodyPreview) + '</p>' : '') +
        '<div class="lead-meta">' +
        '<span class="mi meta-kw"><span class="kwdot ' + kwDotCls + '"></span>' + esc(kwLbl) + '</span>' +
        (pre ? '' : '<span class="mi">' + esc(T('lead.heat')) + ': <b>' + esc(heatN) + '</b></span>') +
        intentTxt + heatTxt + foundTxt +
        '</div>' +
        '</div>' +
        '<div class="lead-side">' +
        '<button class="btn ok sm act-rel" data-id="' + l.id + '">✓ ' + esc(T('lead.relevant')) + '</button>' +
        '<button class="btn danger sm act-irr" data-id="' + l.id + '">✗ ' + esc(T('lead.irrelevant')) + '</button>' +
        '<button class="btn ghost sm act-detail" data-id="' + l.id + '">' + esc(T('lead.detail')) + '</button>' +
        (l.url ? '<a class="btn ghost sm" href="' + esc(normUrl(l.url)) + '" target="_blank" rel="noopener">' + esc(T('lead.openReddit')) + '</a>' : '') +
        '</div></div>';
    }).join('');
    // 事件
    list.querySelectorAll('.lt, .act-detail').forEach(function (n) {
      n.addEventListener('click', function () { openDetail(Number(n.getAttribute('data-id'))); });
    });
    list.querySelectorAll('.act-rel').forEach(function (b) {
      b.addEventListener('click', function () { scoreLead(Number(b.getAttribute('data-id')), 'relevant'); });
    });
    list.querySelectorAll('.act-irr').forEach(function (b) {
      b.addEventListener('click', function () { scoreLead(Number(b.getAttribute('data-id')), 'irrelevant'); });
    });
    list.querySelectorAll('.sel input').forEach(function (cb) {
      cb.addEventListener('change', renderBatchBar);
    });
    renderBatchBar();
    updateWbTabCounts();
  }

  // ── 已交付线索 (vibe_mark_leads outcome — 北极星) ───
  async function loadDelivered() {
    try {
      var sid = state.curSub ? state.curSub.id : 0;
      // 2026-09-03 (用户: 已交付区混入无关订阅记录): 按当前订阅过滤
      var r = await call('vibe_delivered', { limit: 100, subscription_id: sid });
      if (r && r.ok) {
        state.delivered = (r.data && r.data.delivered) || [];
        renderDelivered();
      }
    } catch (e) { /* ignore */ }
  }

  // ── 工作台 Tab: 待评分 / 已交付 (2026-09-05 分离) ───
  var wbTab = 'todo';
  function setWbTab(tab) {
    wbTab = (tab === 'delivered') ? 'delivered' : 'todo';
    var pt = $('wbTabTodo'), pd = $('wbTabDeliv');
    if (pt) pt.classList.toggle('on', wbTab === 'todo');
    if (pd) pd.classList.toggle('on', wbTab === 'delivered');
    if (pt) pt.setAttribute('aria-selected', wbTab === 'todo' ? 'true' : 'false');
    if (pd) pd.setAttribute('aria-selected', wbTab === 'delivered' ? 'true' : 'false');
    var lp = $('lead-list'), dp = $('delivered-pane');
    if (lp) lp.classList.toggle('on', wbTab === 'todo');
    if (dp) dp.classList.toggle('on', wbTab === 'delivered');
    var bar = $('batchBar');
    if (bar && wbTab !== 'todo') bar.classList.remove('on'); // 批量只属于待评分
    engRender();
  }
  function updateWbTabCounts() {
    var nTodo = state.leads.filter(function (l) { return !l.verdict; }).length;
    var nt = $('wbTabTodoN'), nd = $('wbTabDelivN');
    if (nt) nt.textContent = nTodo;
    if (nd) nd.textContent = state.delivered.length;
  }

  function renderDelivered() {
    var pane = $('delivered-pane');
    if (!pane) return;
    var rows = state.delivered;
    if (!rows.length) {
      pane.innerHTML = '<div class="empty"><div class="empty-ico">✓</div><b>' +
        esc(T('lead.deliveredEmpty')) + '</b>' +
        '<div style="font-size:12px;margin-top:4px">' + esc(T('lead.emptyHint')) + '</div></div>';
      updateWbTabCounts();
      return;
    }
    pane.innerHTML =
      rows.map(function (d) {
        var oc = d.outcome;
        var ocTag = oc === 'valid' ? '<span class="st active">' + esc(T('lead.outcomeValid')) + '</span>'
          : oc === 'invalid' ? '<span class="st cancelled">' + esc(T('lead.outcomeInvalid')) + '</span>'
          : oc === 'contacted' ? '<span class="st pending">' + esc(T('lead.outcomeContacted')) + '</span>'
          : '';
        return '<div class="lead" style="opacity:.92">' +
          '<div class="lead-main">' +
          '<div class="lead-top">' +
          '<span class="lead-sub">r/' + esc(d.subreddit || '?') + '</span>' +
          (ocTag ? '<span class="st" style="margin-left:auto">' + ocTag + '</span>' : '') +
          '</div>' +
          '<div class="lt" style="cursor:default">' + esc(d.title || '(untitled)') + '</div>' +
          '<div class="lead-meta">' +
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
    updateWbTabCounts();
  }

  async function markDelivered(did, outcome) {
    try {
      var r = await call('vibe_mark_leads', { lead_ids: [did], outcome: outcome });
      if (r && r.ok) {
        state.delivered.forEach(function (d) { if (d.id === did) d.outcome = outcome; });
        toast(T('lead.outcomeOk'), 'ok');
        renderDelivered();
      } else {
        toast((r && (r.error || r.error_en)) || T('common.error'), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    }
  }

  // ── 批量评分 ─────────────────────────────────────────
  function selectedIds() {
    var ids = [];
    document.querySelectorAll('#lead-list .sel input:checked').forEach(function (cb) {
      ids.push(Number(cb.getAttribute('data-id')));
    });
    return ids;
  }
  function renderBatchBar() {
    var bar = $('batchBar');
    if (!bar) return;
    var ids = selectedIds();
    var info = $('batchInfo');
    if (!ids.length) {
      bar.classList.remove('on');
      return;
    }
    bar.classList.add('on');
    info.textContent = T('batch.selected', { n: ids.length });
    $('batch-rel').onclick = function () { batchScore('relevant'); };
    $('batch-irr').onclick = function () { batchScore('irrelevant'); };
    $('batch-clear').onclick = function () {
      document.querySelectorAll('#lead-list .sel input:checked').forEach(function (cb) { cb.checked = false; });
      renderBatchBar();
    };
  }
  async function batchScore(verdict) {
    var ids = selectedIds();
    if (!ids.length) return;
    await submitScores(ids.map(function (id) {
      return { id: id, verdict: verdict, score: verdict === 'relevant' ? 90 : 10, reason: verdict === 'relevant' ? 'batch relevant' : 'batch irrelevant' };
    }));
  }

  // ── 单条评分 ────────────────────────────────────────
  async function scoreLead(id, verdict) {
    await submitScores([{
      id: id, verdict: verdict,
      score: verdict === 'relevant' ? 90 : 10,
      reason: verdict === 'relevant' ? 'relevant on web' : 'irrelevant on web',
    }]);
  }

  async function submitScores(scores) {
    try {
      var r = await call('vibe_submit_score', { scores: scores });
      if (r && r.ok) {
        // 评分成功 → 从待评分列表移除 (2026-09-03 状态模型: 已评不留列表)
        var scoredIds = {};
        scores.forEach(function (sc) { scoredIds[sc.id] = sc.verdict; });
        state.leads = state.leads.filter(function (l) { return !scoredIds[l.id]; });
        // 本地统计同步 (后端为准 — 保守加减)
        if (state.curStats) {
          scores.forEach(function (sc) {
            if (sc.verdict === 'relevant') {
              state.curStats.sent = Math.max(0, (state.curStats.sent || 0) - 1);
              state.curStats.delivered = (state.curStats.delivered || 0) + 1;
            } else {
              state.curStats.sent = Math.max(0, (state.curStats.sent || 0) - 1);
              state.curStats.rejected = (state.curStats.rejected || 0) + 1;
            }
          });
        }
        toast(T('lead.scoredOk'), 'ok');
        renderWorkbench();
        await loadBalanceLight();
        // relevant → 进交付列表 — 刷新已交付区供 outcome 标记
        if (scores.some(function (sc) { return sc.verdict === 'relevant'; })) {
          await loadDelivered();
        } else {
          renderDelivered();
        }
      } else {
        var err = (r && r.error) || (r && r.error_en) || T('common.error');
        // 配额相关错误保留后端语义
        toast(esc(err), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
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

  // ── 详情抽屉 ─────────────────────────────────────────
  async function openDetail(id) {
    var lead = null;
    state.leads.forEach(function (l) { if (l.id === id) lead = l; });
    if (!lead) return;
    var body = lead.body || T('lead.noBody');
    var reason = lead.reason || '';
    var kwType = lead.kw_type || 'tail';
    var kwLbl = kwType === 'competitor' ? T('lead.kwCompetitor') : (kwType === 'comment' ? T('lead.kwComment') : T('lead.kwTail'));
    $('dTitle').textContent = lead.title || '(untitled)';
    $('dBody').innerHTML =
      '<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px">' +
      '<span class="tag sub">r/' + esc(lead.subreddit || '?') + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      (lead.score != null ? '<span class="tag sub">' + esc(T('lead.score')) + ' ' + esc(lead.score) + '</span>' : '') +
      (lead.found_at ? '<span class="tag sub">' + esc(fmt(lead.found_at)) + '</span>' : '') +
      '</div>' +
      (lead.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(lead.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(lead.url)) + '</a></div>' : '') +
      (reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body" style="color:var(--muted);font-size:12.5px">' + esc(reason) + '</pre>' : '') +
      '<div class="fld">' + esc(T('lead.body')) + '</div><pre class="body">' + esc(body) + '</pre>';
    openDrawer();
  }

  // ── 抽屉 ─────────────────────────────────────────────
  // 2026-09-04 UI/UX review B3: 焦点管理 + Esc 关闭 (dialog 语义)
  var _drawerLastFocus = null;
  function openDrawer() {
    _drawerLastFocus = document.activeElement;
    $('overlay').classList.add('on');
    $('drawer').classList.add('on');
    var c = $('dClose');
    if (c) { try { c.focus(); } catch (e) {} }
  }
  function closeDrawer() {
    $('overlay').classList.remove('on');
    $('drawer').classList.remove('on');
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
    $('auth-submit').addEventListener('click', handleAuthSubmit);
    $('auth-key').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') handleAuthSubmit();
    });
    $('sub-create').addEventListener('click', handleCreateSub);
    $('dClose').addEventListener('click', closeDrawer);
    $('overlay').addEventListener('click', closeDrawer);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeDrawer();
    });
    // 工作台 tab (静态 DOM, 绑一次)
    var t1 = $('wbTabTodo'), t2 = $('wbTabDeliv');
    if (t1) t1.addEventListener('click', function () { setWbTab('todo'); engRender(); });
    if (t2) t2.addEventListener('click', function () { setWbTab('delivered'); });
    engBind();
    var sn = $('sideNew');
    if (sn) sn.addEventListener('click', function () {
      // 左栏"新建" → 切到 subs 视图并聚焦描述框
      backToSubs();
      var d = $('sub-desc');
      if (d) d.focus();
    });
    var sl = $('sideLogout');
    if (sl) sl.addEventListener('click', logout);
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
      // lang.js 缺失 — 兜底 en
      window.VibeLang = { get: function () { return 'en'; }, t: function (k) { return k; } };
    }
    // 初始无 key 时直接显示 auth (sideMain 隐藏由 showView 管)
    applyLang();
    gate();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
