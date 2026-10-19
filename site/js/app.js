/**
 * vibedollar App — 数据 UI + 人工判定/调整 (2026-09-11 定位重构)。
 *
 * 架构: 数据层 + agent 服务。**app 端零 LLM、零编排** —
 *   候选由服务端持续积累 (lead_pool); 判定者有两种, 走同一套契约与同一把闸门:
 *     agent(LLM): vibe_leads → 自己的判据评分 → vibe_score
 *     人(app):    vibe_leads → 看正文点相关/无关 → vibe_score (60 / 1)
 *   谁先领谁判, 服务端保证不重复领取/不重复评分 (见 docs/app-data-ui-refactor-design-20260911.md §4)。
 *
 * app 端职责: ① 展示产出 (交付/回收/词表命中/健康/优化历史/余额)
 *            ② 人工判定 (待评分 tab: 领取 → 标记 → 提交)
 *            ③ 人工调整口径 (供需四段 / 词表) 与结果标记 (valid/invalid/contacted / 退回重评)
 *            ④ 接入引导 (装 skill + 填好 key 的 MCP 配置)
 *
 * 计费: 领取即计费 (vibe_leads, 按首次领取条目); 评分/标记免费。
 *   领取后 7 天未判 → 后端置 expired (不退款、不再重发) → UI 常驻提示剩余天数。
 */
(function () {
  'use strict';

  var MCP_ENDPOINT = 'https://mcp.vibedollar.net/mcp';
  // ── 2026-09-25 (§3.45 owner 定调) 交付表: 渲染 vibe_delivery 的 JSON ──────────────
  //   JSON 是唯一真源, 这张表与 CSV 都只是它的渲染 (字段名只在服务端定义一次)。
  //   刷新**纯手动**: 打开面板时拉一次 + [刷新] 按钮; 无定时轮询, 后台标签页不请求。
  //   增量: 第二次起带 since=<上次 updated_through>, 只回改动过的条目 (按 id 合并, 不整表重画)。
  var DELIVERY = { items: [], wm: '', at: 0, busy: false, err: '', scope: 0,
                   skipped: 0, safety: null,
                   // 2026-09-25: 每列筛选 + 表头排序 (纯客户端)
                   filters: {}, sort: { k: 'when', dir: 'desc' },
                   // 2026-09-25 (owner: "固定显示 200, 不能翻页, 如何看全部内容"): 服务端
                   //   keyset 翻页 (before_id) + 这里按页显示。total=服务端总数, more=还有下一页,
                   //   nextBefore=下一页游标, per=每页行数 (纯显示层, 不影响导出)。
                   total: 0, more: false, nextBefore: 0, per: 100, page: 1,
                   cov: null };   // monitor_coverage (已登记/未登记 + 有没有填 Reddit 用户名)
  function deliveryRowHtml(it) {
    var j = it.judgement || {}, d = it.draft || {}, m = it.monitor || {}, st = it.status || {};
    // 空 != 不相关: 没有判定记录显示 "—", 不显示 false (今晚同类教训第三次)
    var judge = (j.relevant === true) ? T('dl.yes') : (j.relevant === false ? T('dl.no') : '—');
    // 2026-09-25 (owner: "Judged 列全是 not relevant?"): 判定的**依据**也标出来 —— 交付表里每一行
    //   都是"已交付", 所以 relevant=true 有三种来源: 有判定明细 (judged, 不标) / 池里标着 delivered /
    //   只剩交付记录 (delivered_log)。不标就等于让人以为"全都是判过的"。
    var _bj = j.basis || '';
    var _bz = (_bj === 'delivered') ? T('dl.bDelivered')
      : (_bj === 'delivered_log' ? T('dl.bLog') : '');
    var stage = st.stage === 'sent' ? T('dl.sent') : (st.stage === 'declared' ? T('dl.declared')
      : T('dl.pending'));
    // 2026-09-25 (owner: "现在的效果怎么监控…仅凭用户账号能否监控"): 效果列必须区分三态 ——
    //   ① 有监控事实 (state/赞/回复) ② 已登记评论但还没复查 ③ **未登记** (= 没人贴链接、
    //   账号发现也没匹配上 → 这一行永远没有效果数据)。以前 ②③ 都显示 '—', 看不出差别。
    var eff = m.state ? (m.state + (m.score ? ' +' + m.score : '') + (m.replies_n ? ' ↺' + m.replies_n : ''))
      : (m.comment_id ? T('dl.eWait') : T('dl.eUnreg'));
    return '<tr>' +
      '<td>' + esc((it.lead || {}).sub || '') + '</td>' +
      // 2026-09-25 (owner: "Deliveries 撑爆窗口了"): 标题**不再硬截 70 字** —— 列宽由
      //   colgroup 定死 (Post 与 Draft 同宽), 长文本靠换行, 不靠截断把信息吞掉。
      '<td><a href="' + esc((it.lead || {}).url || '#') + '" target="_blank" rel="noopener">' +
        esc(String((it.lead || {}).title || '')) + '</a></td>' +
      '<td>' + esc(stage) + '</td>' +
      '<td>' + esc(judge) + (_bz ? ' <span class="dl-src">' + esc(_bz) + '</span>' : '') + '</td>' +
      // 2026-09-25 (owner: "Draft 全都没有?"): 空草稿分两种 —— 「不回」(判定过, 本来就不该有) 与
      //   "该写但没人写" (留空 + 由卡片下面的缺口提示统一说)。不区分就等于"全都没有"。
      '<td class="dl-draft">' + (d.text ? esc(String(d.text))
        : (d.skipped ? '<span class="dl-src">' + esc(T('dl.skip')) + ' · ' +
          esc(dlSkipWhy(d)) + '</span>' : '—')) + '</td>' +
      '<td>' + esc(eff) + '</td>' +
      '<td class="dl-when">' + esc(String((it.sync || {}).updated_at || '').slice(5, 16)) + '</td>' +
      '</tr>';
  }
  // "不回"的**理由** (2026-09-25 owner: "全是 no reply — 没说理由? 没给建议")
  //   服务端只回 code (level + blockers), 文案按语言在这里渲染;
  //   2026-09-25 之前的老行没留痕 → 如实说"原因未记录", 不猜。
  function dlSkipWhy(d) {
    var lv = d.skip_level || '';
    if (lv === 'content') return T('dl.skipContent');
    if (lv === 'throttle') return T('dl.skipThrottle');
    if (lv === 'account_pause') return T('dl.skipPause');
    if (lv === 'account') return T('dl.skipAccount');
    return T('dl.skipUnknown');
  }
  function deliveryMissing() {
    // 该写但没写 = 没有草稿 且 不是"判定不回" (口径与 skill 的 drafts_missing 一致)
    var n = 0;
    DELIVERY.items.forEach(function (it) {
      var d = it.draft || {};
      if (!d.text && !d.skipped) n++;
    });
    return n;
  }
  // ── 列定义 + 排序/筛选 (2026-09-25 owner 三条一起):
  //   "Deliveries 撑爆窗口了, 后边的内容看不见" / "Draft 列应该和 Post 列宽度一致并换行" /
  //   "你之前不是说每个列加筛选和排序吗? 怎么没有" ⇒ ① 列宽用 colgroup 定死 (Post 与 Draft 同宽),
  //   长文本一律换行, 外面套一层可横向滚动的安全网; ② 表头可点排序; ③ 表头下面一行是每列筛选器。
  //   默认排序 = 更新时间倒序 (原隐含的 id 倒序)。筛选/排序都是**纯客户端** (数据已在手, 不再打服务端)。
  //   列宽**不在这里写死**, 走 CSS 的 .dl-table col:nth-child(N) —— CSP 禁止内联 style,
  //   而"在 <col> 上写内联宽度"正是一处内联样式 (被 prepush 的 CSP 不变式拦下)。
  //   Post(2) 与 Draft(5) 在 CSS 里必须同宽, 顺序与下面这张表一一对应。
  var DL_COLS = [
    { k: 'sub',    t: 'dl.cSub',    f: 'text' },
    { k: 'post',   t: 'dl.cPost',   f: 'text' },
    { k: 'stage',  t: 'dl.cStage',  f: 'stage' },
    { k: 'judge',  t: 'dl.cJudge',  f: 'judge' },
    { k: 'draft',  t: 'dl.cDraft',  f: 'draft' },
    { k: 'effect', t: 'dl.cEffect', f: 'effect' },
    { k: 'when',   t: 'dl.cWhen',   f: '' },
  ];
  var DL_STAGE_ORDER = { pending: 0, declared: 1, sent: 2 };
  var DL_FILTER_OPTS = {
    stage: [['pending', 'dl.pending'], ['declared', 'dl.declared'], ['sent', 'dl.sent']],
    judge: [['yes', 'dl.yes'], ['no', 'dl.no'], ['none', 'dl.jNone']],
    draft: [['has', 'dl.dHas'], ['miss', 'dl.dMissing'], ['skip', 'dl.skip']],
    effect: [['has', 'dl.eHas'], ['no', 'dl.eWait'], ['unreg', 'dl.eUnreg']],
  };
  function dlSortVal(it, k) {
    var j = it.judgement || {}, d = it.draft || {}, m = it.monitor || {}, st = it.status || {};
    if (k === 'sub') return String((it.lead || {}).sub || '').toLowerCase();
    if (k === 'post') return String((it.lead || {}).title || '').toLowerCase();
    if (k === 'stage') return DL_STAGE_ORDER[st.stage] != null ? DL_STAGE_ORDER[st.stage] : 0;
    if (k === 'judge') return (j.relevant === true) ? 2 : (j.relevant === false ? 1 : 0);
    if (k === 'draft') return d.text ? 2 : (d.skipped ? 1 : 0);
    if (k === 'effect') return (m.state || '') + '|' + String(m.score || 0) + '|' + String(m.replies_n || 0);
    return String((it.sync || {}).updated_at || '');
  }
  function dlDraftKind(it) {
    var d = it.draft || {};
    return d.text ? 'has' : (d.skipped ? 'skip' : 'miss');
  }
  function dlJudgeKind(it) {
    var r = (it.judgement || {}).relevant;
    return r === true ? 'yes' : (r === false ? 'no' : 'none');
  }
  function dlEffectKind(it) {
    var m = it.monitor || {};
    if (m.state) return 'has';
    return m.comment_id ? 'no' : 'unreg';
  }
  function dlFiltered() {
    var f = DELIVERY.filters || {};
    return DELIVERY.items.filter(function (it) {
      var lead = it.lead || {};
      if (f.sub && String(lead.sub || '').toLowerCase().indexOf(String(f.sub).toLowerCase()) < 0) return false;
      if (f.post && String(lead.title || '').toLowerCase().indexOf(String(f.post).toLowerCase()) < 0) return false;
      if (f.stage && String((it.status || {}).stage || '') !== f.stage) return false;
      if (f.judge && dlJudgeKind(it) !== f.judge) return false;
      if (f.draft && dlDraftKind(it) !== f.draft) return false;
      if (f.effect && dlEffectKind(it) !== f.effect) return false;
      return true;
    });
  }
  function dlSorted(arr) {
    var s = DELIVERY.sort || { k: 'when', dir: 'desc' };
    var out = arr.slice();
    out.sort(function (a, b) {
      var va = dlSortVal(a, s.k), vb = dlSortVal(b, s.k);
      var c = (va < vb) ? -1 : (va > vb ? 1 : 0);
      if (c === 0) c = (a.delivered_id || 0) - (b.delivered_id || 0);
      return s.dir === 'asc' ? c : -c;
    });
    return out;
  }
  function dlHeadHtml() {
    var s = DELIVERY.sort || {};
    var th = DL_COLS.map(function (c) {
      var cls = 'dl-sort' + (s.k === c.k ? (s.dir === 'asc' ? ' dl-asc' : ' dl-desc') : '');
      return '<th class="' + cls + '" data-k="' + c.k + '" title="' + esc(T('dl.sortTip')) + '">' +
        esc(T(c.t)) + '</th>';   // ↕/↑/↓ 由 CSS ::after 画 (不往标题里拼字符)
    }).join('');
    return '<colgroup>' + DL_COLS.map(function () { return '<col>'; }).join('') + '</colgroup>' +
      '<thead><tr>' + th + '</tr></thead>';
  }
  function dlAnyFilter() {
    var f = DELIVERY.filters || {};
    for (var k in f) { if (f[k]) return true; }
    return false;
  }
  // 筛选器搬到表格**上方**的工具条 (2026-09-25 owner: "筛选、排序的组件也太难看了, 跟整个风格
  //   完全不搭") —— 原来那排塞在表头里的 11px 裸 input/select 既挤又不属于本站控件语汇。
  //   现在复用站点控件的尺寸/圆角/边框色 (.dl-t/.dl-s, 见 page-app.css)。
  function dlToolsHtml() {
    var f = DELIVERY.filters || {};
    var t = DL_COLS.filter(function (c) { return c.f === 'text'; }).map(function (c) {
      var ph = (c.k === 'sub') ? T('dl.fSubPh') : T('dl.fPostPh');
      return '<input class="dl-t" type="text" id="dlf-' + c.k + '" data-k="' + c.k +
        '" value="' + esc(f[c.k] || '') + '" placeholder="' + esc(ph) + '">';
    }).join('');
    var sel = DL_COLS.filter(function (c) { return c.f && c.f !== 'text'; }).map(function (c) {
      var v = f[c.k] || '';
      var o = '<option value="">' + esc(T('dl.fAll')) + ' · ' + esc(T(c.t)) + '</option>';
      (DL_FILTER_OPTS[c.f] || []).forEach(function (x) {
        o += '<option value="' + x[0] + '"' + (v === x[0] ? ' selected' : '') + '>' +
          esc(T(x[1])) + '</option>';
      });
      return '<select class="dl-s" id="dlf-' + c.k + '" data-k="' + c.k + '">' + o + '</select>';
    }).join('');
    var btn = '<button class="btn ghost sm' + (dlAnyFilter() ? '' : ' u-display-none') +
      '" id="dlClearF">' + esc(T('dl.fClear')) + '</button>';
    return '<div class="dl-tools">' + t + sel + btn +
      '<span class="dl-count" id="dlCount">' + esc(dlCountText()) + '</span></div>' +
      dlPagerHtml();
  }
  // 翻页 (纯显示层) + 载入更多 (服务端 keyset): owner 2026-09-25「固定显示 200, 不能翻页,
  //   如何看全部内容」—— 一页 100 行, 想看更多先 [载入更多] (一次多拉 200 条), 再翻页。
  function dlPagerHtml() {
    var i = dlPageInfo();
    var more = DELIVERY.more
      ? '<button class="btn ghost sm" id="dlMore">' +
        esc(T('dl.moreBtn', { n: Math.max(0, (DELIVERY.total || 0) - DELIVERY.items.length) })) +
        '</button>'
      : '<span class="dl-count">' + esc(T('dl.allLoaded')) + '</span>';
    return '<div class="dl-pager">' + more +
      '<span class="dl-page">' +
      '<button class="btn ghost sm" id="dlPrev"' + (i.p <= 1 ? ' disabled' : '') + '>' +
      esc(T('dl.prev')) + '</button>' +
      '<span class="dl-page-txt" id="dlPageTxt">' + esc(T('dl.pageOf', { p: i.p, t: i.t })) +
      '</span>' +
      '<button class="btn ghost sm" id="dlNext"' + (i.p >= i.t ? ' disabled' : '') + '>' +
      esc(T('dl.next')) + '</button>' +
      '</span></div>';
  }
  function dlBodyHtml() {
    var rows = dlPageRows();
    if (!rows.length) {
      return '<tr><td class="dl-none" colspan="' + DL_COLS.length + '">' +
        esc(T('dl.fNone')) + '</td></tr>';
    }
    return rows.map(deliveryRowHtml).join('');
  }
  function dlPageInfo() {
    var n = dlFiltered().length;
    var t = Math.max(1, Math.ceil(n / DELIVERY.per));
    if (DELIVERY.page > t) DELIVERY.page = t;
    if (DELIVERY.page < 1) DELIVERY.page = 1;
    return { p: DELIVERY.page, t: t };
  }
  function dlPageRows() {
    var rows = dlSorted(dlFiltered());
    var i = dlPageInfo();
    var from = (i.p - 1) * DELIVERY.per;
    return rows.slice(from, from + DELIVERY.per);
  }
  // 计数: 已载/服务端总数 + 第几页 (2026-09-25 owner: "如何看全部内容")
  function dlCountText() {
    var i = dlPageInfo();
    return T('dl.loaded', { m: DELIVERY.items.length, n: DELIVERY.total || DELIVERY.items.length,
                            p: i.p, t: i.t });
  }
  // 只换 tbody 与计数 —— **不整卡重画**, 否则筛选框每敲一个字就丢焦点
  function dlRefreshRows() {
    var tb = $('dlBody');
    if (tb) tb.innerHTML = dlBodyHtml();
    var c = $('dlCount');
    if (c) c.textContent = dlCountText();
    var cb = $('dlClearF');   // 有筛选才显示「清除筛选」
    if (cb) cb.classList.toggle('u-display-none', !dlAnyFilter());
    var i = dlPageInfo();
    var pt = $('dlPageTxt');
    if (pt) pt.textContent = T('dl.pageOf', { p: i.p, t: i.t });
    var pv = $('dlPrev'), nx = $('dlNext');
    if (pv) pv.disabled = (i.p <= 1);
    if (nx) nx.disabled = (i.p >= i.t);
  }
  function deliveryCardHtml() {
    if (!DELIVERY.items.length && !DELIVERY.busy && !DELIVERY.err && !DELIVERY.at) return '';
    var rows = DELIVERY.items.length;
    var when = DELIVERY.at ? new Date(DELIVERY.at).toTimeString().slice(0, 5) : '—';
    return '<div class="acct-card" id="deliveryCard">' +
      '<div class="acct-head"><span class="acct-title">' + esc(T('dl.title')) + '</span>' +
      '<span class="acct-sub">' + esc(T('dl.sub')) + '</span></div>' +
      (DELIVERY.err ? '<div class="acct-hint">' + esc(DELIVERY.err) + '</div>' : '') +
      (rows ? dlToolsHtml() : '') +
      (rows ? '<div class="dl-scroll"><table class="dl-table">' + dlHeadHtml() +
        '<tbody id="dlBody">' + dlBodyHtml() + '</tbody></table></div>'
        : '<div class="acct-hint">' + esc(DELIVERY.busy ? T('dl.loading') : T('dl.empty')) + '</div>') +
      '<div class="acct-hint">' + esc(T('dl.meta', { n: rows, at: when })) + '</div>' +
      (deliveryMissing() ? '<div class="acct-hint dl-miss">' +
        esc(T('dl.missing', { n: deliveryMissing() })) + '</div>' : '') +
      (DELIVERY.skipped ? '<div class="acct-hint">' + esc(T('dl.skipAdvice')) + '</div>' : '') +
      (DELIVERY.safety && DELIVERY.safety.paused
        ? '<div class="acct-hint dl-miss">' +
          esc(T('dl.safetyPause', { n: DELIVERY.safety.removed_7d })) + '</div>' : '') +
      (DELIVERY.safety && DELIVERY.safety.throttled && !DELIVERY.safety.paused
        ? '<div class="acct-hint dl-miss">' +
          esc(T('dl.safetyThrottle', { why: (DELIVERY.safety.throttle_reasons || []).join('; ') })) +
          '</div>' : '') +
      // 监控覆盖 (owner: "效果怎么监控"): 没登记的条数是**监控盲区**, 必须写在脸上;
      //   账号发现没开 (= 没填 Reddit 用户名) 时一并说清楚。
      (DELIVERY.cov && DELIVERY.cov.unregistered
        ? '<div class="acct-hint">' +
          esc(T('dl.covLine', { r: DELIVERY.cov.registered, u: DELIVERY.cov.unregistered })) +
          (DELIVERY.cov.username_set ? '' : ' · ' + esc(T('dl.covNoUser'))) + '</div>' : '') +
      '<div class="acct-acts">' +
      '<button class="btn" id="dlRefresh">' + esc(T('dl.refresh')) + '</button>' +
      '<button class="btn ghost" id="dlJson">' + esc(T('dl.json')) + '</button>' +
      '<button class="btn ghost" id="dlCsv">' + esc(T('dl.csv')) + '</button>' +
      '</div></div>';
  }
  function loadDelivery(incremental) {
    if (DELIVERY.busy || !state.apiKey) return;
    DELIVERY.busy = true;
    renderAccountPane();
    var args = { limit: 200, include_body: false };
    if (DELIVERY.scope) args.subscription_id = DELIVERY.scope;   // 侧栏点订阅 = 只看它的交付
    if (incremental && DELIVERY.wm) args.since = DELIVERY.wm;
    call('vibe_delivery', args).then(function (r) {
      DELIVERY.busy = false;
      if (!r || !r.ok) { DELIVERY.err = T('dl.fail'); renderAccountPane(); return; }
      DELIVERY.err = '';
      var inc = r.items || [];
      if (incremental && DELIVERY.wm) {
        var by = {};
        DELIVERY.items.forEach(function (x) { by[x.delivered_id] = x; });
        inc.forEach(function (x) { by[x.delivered_id] = x; });
        DELIVERY.items = Object.keys(by).map(function (k) { return by[k]; })
          .sort(function (a, b) { return b.delivered_id - a.delivered_id; });
      } else {
        DELIVERY.items = inc;
      }
      DELIVERY.wm = r.updated_through || DELIVERY.wm;
      DELIVERY.at = Date.now();
      if (r.account_safety) DELIVERY.safety = r.account_safety;   // 增量页可能不带, 留上次的
      if (r.monitor_coverage) DELIVERY.cov = r.monitor_coverage;
      if (r.total != null) DELIVERY.total = r.total;
      if (r.has_more != null) DELIVERY.more = !!r.has_more;
      if (r.next_before) DELIVERY.nextBefore = r.next_before;
      if (!incremental) DELIVERY.page = 1;
      dlRecompute();
      renderAccountPane();
    }).catch(function () {
      DELIVERY.busy = false; DELIVERY.err = T('dl.fail'); renderAccountPane();
    });
  }
  function dlRecompute() {
    DELIVERY.skipped = DELIVERY.items.filter(function (x) {
      return (x.draft || {}).skipped;
    }).length;
  }
  // [载入更多]: keyset 再拉一页 (before_id=上次的 next_before), 按 delivered_id 合并去重
  function loadMoreDelivery() {
    if (DELIVERY.busy || !DELIVERY.more || !state.apiKey) return;
    DELIVERY.busy = true;
    renderAccountPane();
    var args = { limit: 200, include_body: false, before_id: DELIVERY.nextBefore || 0 };
    if (DELIVERY.scope) args.subscription_id = DELIVERY.scope;
    call('vibe_delivery', args).then(function (r) {
      DELIVERY.busy = false;
      if (!r || !r.ok) { DELIVERY.err = T('dl.fail'); renderAccountPane(); return; }
      DELIVERY.err = '';
      var by = {};
      DELIVERY.items.forEach(function (x) { by[x.delivered_id] = x; });
      (r.items || []).forEach(function (x) { by[x.delivered_id] = x; });
      DELIVERY.items = Object.keys(by).map(function (k) { return by[k]; });
      if (r.total != null) DELIVERY.total = r.total;
      DELIVERY.more = !!r.has_more;
      if (r.next_before) DELIVERY.nextBefore = r.next_before;
      dlRecompute();
      renderAccountPane();
    }).catch(function () {
      DELIVERY.busy = false; DELIVERY.err = T('dl.fail'); renderAccountPane();
    });
  }
  // 导出 (2026-09-25 owner: "固定显示 200, 不能翻页, 如何看全部内容"): 以前一次 limit=500,
  //   852 条只导一半。现在**逐页循环**拉全 (keyset), CSV 只在第一页带表头 (csv_header)。
  function deliveryDownload(fmt) {
    var all = [], csvParts = [], before = 0, guard = 0, first = true;
    function step() {
      var args = { limit: 500, include_body: true, format: fmt, before_id: before };
      if (DELIVERY.scope) args.subscription_id = DELIVERY.scope;
      if (fmt === 'csv' && !first) args.csv_header = false;
      return call('vibe_delivery', args).then(function (r) {
        if (!r || !r.ok) throw new Error('delivery export failed');
        if (fmt === 'csv') csvParts.push(String(r.csv || ''));
        else all = all.concat(r.items || []);
        before = Number(r.next_before || 0);
        first = false;
        guard += 1;
        if (r.has_more && before > 0 && guard < 40) return step();   // 40 页 = 2 万条, 防呆
        return true;
      });
    }
    notify(T('dl.exporting'), 'warn');
    step().then(function () {
      var text, type, name;
      if (fmt === 'csv') {
        text = csvParts.join('\n'); type = 'text/csv'; name = 'vibedollar-delivery.csv';
      } else {
        text = JSON.stringify({ schema: 'vibedollar.delivery/v1', generated_at:
          new Date().toISOString(), count: all.length, total: all.length, items: all }, null, 2);
        type = 'application/json'; name = 'vibedollar-delivery.json';
      }
      var a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([text], { type: type }));
      a.download = name;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
    }).catch(function () { notify(T('dl.fail'), 'err'); });
  }
  // 事件代理 (CSP 禁内联事件): 卡片每次重画都不影响这些控件
  document.addEventListener('click', function (e) {
    var t = e.target;
    var id = t && t.id;
    if (id === 'dlRefresh') { loadDelivery(!!DELIVERY.wm); return; }
    if (id === 'dlJson') { deliveryDownload('json'); return; }
    if (id === 'dlCsv') { deliveryDownload('csv'); return; }
    if (id === 'dlClearF') { DELIVERY.filters = {}; DELIVERY.page = 1; renderAccountPane(); return; }
    if (id === 'dlMore') { loadMoreDelivery(); return; }
    if (id === 'dlPrev') { DELIVERY.page = Math.max(1, DELIVERY.page - 1); renderAccountPane(); return; }
    if (id === 'dlNext') { DELIVERY.page = DELIVERY.page + 1; renderAccountPane(); return; }
    // 表头排序: 同列再点 = 换向; 换列 = 默认倒序
    var th = (t && t.closest) ? t.closest('th.dl-sort') : null;
    if (th) {
      var k = th.getAttribute('data-k');
      var s = DELIVERY.sort || { k: '', dir: 'desc' };
      DELIVERY.sort = { k: k, dir: (s.k === k && s.dir === 'desc') ? 'asc' : 'desc' };
      renderAccountPane();   // 表头箭头要跟着变 (点击没有输入焦点问题)
    }
  });
  // 筛选: 只换 tbody + 计数, **不整卡重画** (否则每敲一个字就丢焦点)
  function dlOnFilter(e) {
    var t = e.target;
    if (!t || !t.getAttribute) return;
    var k = t.getAttribute('data-k');
    if (!k || !/^dlf-/.test(t.id || '')) return;
    DELIVERY.filters = DELIVERY.filters || {};
    DELIVERY.filters[k] = String(t.value || '');
    DELIVERY.page = 1;   // 改了筛选就回第一页 (否则会停在一个空页上)
    dlRefreshRows();
  }
  document.addEventListener('input', dlOnFilter);
  document.addEventListener('change', dlOnFilter);

  var KEY_STORAGE = 'vibedollar_api_key';
  var POLL_SUBS_MS = 30000;       // 已废弃 (2026-09-25 app 改纯手动, 见 startSubTimer)
  var POLL_ANALYZE_MS = 60000;    // 已废弃 (同上)
  var LEADS_PAGE = 20;

  var state = {
    apiKey: '',
    pending: {},         // [subId] -> {leads:[…待判定], marks:{id:{verdict,reason}}} (人工判定草稿)
    sfCache: {},         // [subId] -> {ok, data, at} — 搜索面(sub 清单)缓存 (§14)
    balance: null,
    subs: [],
    subTimer: null,
    curSub: null,        // 当前订阅 {id, product, ...}
    curStats: null,      // 后端库存 {new,sent,delivered,rejected}
    recycled: [],        // 管道判 irrelevant 已自动提交 (本次会话, 可恢复)
    deliveredHist: [],   // 历史交付 (vibe_delivered)
  relOutStats: {},     // 触达结果证据 (已发/存活/被删/有人回/回复率 — vibe_delivered.outreach_stats)
    loadError: false,
    // 2026-09-06 A (工作台缓存设计 docs/frontend-workbench-refresh-design-20260906.md):
    // 切订阅零重拉 — 每订阅缓存 + 视图状态; 仅首次打开/该订阅管道跑完/手动刷新才拉
    wbCache: {},         // [subId] -> {delivered, recycled, dState, rState, at}
    wbDelState: 'idle',  // 当前视图: idle|loading|ok|err
    wbRecState: 'idle',
    kwCache: {},         // [subId] -> {kw, subs, hist, at} — 词表 tab 缓存 (变更即失效 + TTL)
    kwFetching: {},      // [subId] -> true — 词表在途请求 (防重复拉)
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
  // sub 名的前缀**来源不一致** (有的接口返回 "SaaS", 有的返回 "r/SaaS") ——
  // 统一成 "r/<bare>" 再显示, 防出现 "r/r/SaaS" (2026-09-14 owner 发现的既有 bug)。
  function subLabel(s) {
    var t = String(s == null ? '' : s).trim().replace(/^\/?r\//i, '');
    return t ? 'r/' + esc(t) : 'r/?';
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

  // ── 2026-09-12 P2: 五个 tab 的统一骨架 (头部 / 空态 / 骨架屏 / 同步提示) ──
  // 统一什么: 每个 tab 都是「标题 + 一句说明 + 右端动作」的同一形状; 空态都是
  // 「图标 + 为什么空 + 下一步」; 列表加载中都是骨架行而不是空白或假空态。
  function paneHd(title, sub, right) {
    return '<div class="pane-hd"><b>' + esc(title) + '</b>' +
      (sub ? '<span class="sub">' + esc(sub) + '</span>' : '') +
      (right ? '<span class="nav">' + right + '</span>' : '') +
      '</div>';
  }
  function paneEmpty(ico, title, body, why, act) {
    return '<div class="empty"><div class="empty-ico">' + esc(ico) + '</div>' +
      '<b>' + esc(title) + '</b>' +
      (body ? '<div class="empty-body">' + esc(body) + '</div>' : '') +
      (why ? '<div class="pend-why">⚠ ' + esc(why) + '</div>' : '') +
      (act ? '<div class="empty-act">' + act + '</div>' : '') +
      '</div>';
  }
  function skRows(n) {
    var h = '<div class="sk" aria-busy="true" aria-live="polite">';
    for (var i = 0; i < (n || 3); i++) {
      h += '<div class="sk-row"><div class="sk-line w40"></div>' +
        '<div class="sk-line w90"></div><div class="sk-line w70"></div></div>';
    }
    return h + '</div>';
  }
  // 服务端库存 vs 本会话视图 —— 之前"徽标 5 列表 4"没有任何解释
  function syncHint(serverN, localN, refreshId) {
    return '<span class="sync">' + esc(T('pane.serverN', { n: serverN })) + ' · ' +
      esc(T('pane.localN', { n: localN })) + '</span>' +
      (refreshId ? '<button class="act quiet" id="' + refreshId + '">' +
        esc(T('pane.refresh')) + '</button>' : '');
  }
  function bindPaneRefresh(id, fn) {
    var b = $(id);
    if (b) b.addEventListener('click', fn);
  }
  // ── 2026-09-12 P0: 统一提示 ──────────────────────────────────────────
  // 为什么改: 原 toast() 是写进 `#sub-msg`（建订阅卡片里的元素）—— 一旦处在
  // 工作台视图, 那个元素是隐藏的, 于是「结果已记录 / 订阅已取消」这类反馈
  // **在用户眼前根本不出现**。而且全站有三套提示通道（#sub-msg / #pend-msg /
  // setMsg）。现在: 全局结果走 toast 栈（可见、可关闭、成功自动消失）,
  // 上下文提示（如"先提交已标记的 N 条"）继续留在各自面板内 —— 同一套文案与时序。
  var TOAST_KEEP_MS = 4000;
  // 2026-09-2x: 新增 'warn' 档 —— "快用完了"这类警告要读得完 (8s), 但不该像错误那样
  // 常驻到用户手动关 (错误常驻是对的: 它意味着这次操作没成功)。
  var TOAST_WARN_MS = 8000;
  function notify(text, kind) {
    var host = $('toastStack');
    var msg = String(text == null ? '' : text);
    if (!host || !msg) return;
    var isErr = kind === 'err';
    var isWarn = kind === 'warn';
    var el = document.createElement('div');
    el.className = 'toast ' + (isErr ? 'err' : (isWarn ? 'warn' : 'ok'));
    el.innerHTML = '<span class="t-ico">' + (isErr || isWarn ? '⚠' : '✓') + '</span>' +
      '<span class="t-txt"></span>' +
      '<button class="t-x" type="button" aria-label="Close">×</button>';
    el.querySelector('.t-txt').textContent = msg;   // 纯文本插入 (防注入)
    var close = function () { if (el.parentNode) el.parentNode.removeChild(el); };
    el.querySelector('.t-x').addEventListener('click', close);
    host.appendChild(el);
    // 失败不自动消失 (用户需要读到), 成功 4s / 警告 8s 后自动收起
    if (!isErr) setTimeout(close, isWarn ? TOAST_WARN_MS : TOAST_KEEP_MS);
  }
  function toast(text, kind) { notify(text, kind); }

  // ── 2026-09-12 P0: 自研确认对话框 (替代原生 window.confirm) ──────────
  // 原生 confirm 不可样式化/不可 i18n/阻塞主线程, 而它承载的正是**计费**(领取一批)
  // 与**不可逆**(提交判定、取消订阅) 动作 —— 最该说清楚影响的地方。
  // 返回 Promise<boolean>; Esc / 点遮罩 / 取消 = false; 打开时焦点落到主按钮。
  function confirmDialog(opts) {
    opts = opts || {};
    return new Promise(function (resolve) {
      var wrap = $('dlgWrap'), titleEl = $('dlgTitle'), bodyEl = $('dlgBody');
      var okBtn = $('dlgOk'), cancelBtn = $('dlgCancel');
      if (!wrap || !titleEl || !bodyEl || !okBtn || !cancelBtn) { resolve(true); return; }
      var prevFocus = document.activeElement;
      titleEl.textContent = opts.title || T('dlg.title');
      bodyEl.textContent = opts.body || '';
      okBtn.textContent = opts.okText || T('dlg.ok');
      cancelBtn.textContent = opts.cancelText || T('dlg.cancel');
      okBtn.className = 'btn' + (opts.danger ? ' danger' : '');
      wrap.hidden = false;
      wrap.classList.add('on');
      var done = function (val) {
        wrap.classList.remove('on');
        wrap.hidden = true;
        okBtn.removeEventListener('click', onOk);
        cancelBtn.removeEventListener('click', onCancel);
        wrap.removeEventListener('click', onWrap);
        document.removeEventListener('keydown', onKey);
        if (prevFocus && document.contains(prevFocus)) { try { prevFocus.focus(); } catch (e) {} }
        resolve(val);
      };
      var onOk = function () { done(true); };
      var onCancel = function () { done(false); };
      var onWrap = function (e) { if (e.target === wrap) done(false); };
      var onKey = function (e) {
        if (e.key === 'Escape') { e.preventDefault(); done(false); }
        else if (e.key === 'Enter' && document.activeElement !== cancelBtn) { e.preventDefault(); done(true); }
      };
      okBtn.addEventListener('click', onOk);
      cancelBtn.addEventListener('click', onCancel);
      wrap.addEventListener('click', onWrap);
      document.addEventListener('keydown', onKey);
      try { okBtn.focus(); } catch (e) {}
    });
  }
  // ── 个人信息: Reddit 账号 (P2b 2026-09-14) ─────────────────────────────
  // owner: "输入换成 app 对话框 —— 放在左侧栏, 全局只用设置一次; 不用「我已发送」按钮,
  //         评分后自动监控; 没触达就提醒待触达, 已回复就监控(存活)。"
  // 复用与 confirmDialog **同一套 DOM/样式** (#dlgWrap/#dlgTitle/#dlgBody/#dlgOk/#dlgCancel),
  // 只是 body 里放三个输入 —— 视觉与既有确认框完全一致。
  var PROFILE = { username: '', karma: null, age: null };
  var PROFILE_BOUND = false;
  var PROFILE_LOADED = false;
  // 2026-09-24 (owner: "能监控账号的 karma 值变化吗" → 做 1+2, 不做 OAuth):
  //   两条曲线 —— self 用户自报总分 / observed 我们观测到的赞 (karma 增长下界)。
  var ACCT_KARMA = {};
  var KARMA_LOADED = false;
  // Karma 趋势卡 (与账号表单同一张卡的排版语言: 网格 + 提示)
  function karmaCardHtml() {
    var k = ACCT_KARMA || {};
    if (!k || k.error) return '';
    var n = function (v) { return (v == null ? '—' : g(v)); };
    var d = function (v) { return (v == null ? '' : (v > 0 ? ' (+' + g(v) + ')' : ' (' + g(v) + ')')); };
    // 千分位: karma 是四五位数, 一眼比大小的前提是位数看得出来 (1,240 vs 1240)
    var g = function (v) { return String(v == null ? 0 : v).replace(/\B(?=(\d{3})+(?!\d))/g, ','); };
    var selfLast = k.self_last || null;
    var obsLast = k.observed_last || null;
    var spark = (k.observed_spark || []);
    var sparkTxt = spark.length > 1 ? spark.map(g).join(' → ') : '';
    var now = k.now || {};
    return '<div class="acct-card">' +
      '<div class="acct-head"><span class="acct-title">' + esc(T('karma.title')) + '</span>' +
      '<span class="acct-sub">' + esc(T('karma.sub')) + '</span></div>' +
      '<div class="acct-grid">' +
      '<div><div class="acct-kv-lbl">' + esc(T('karma.self')) + '</div>' +
      '<div class="acct-kv">' + esc(selfLast ? n(selfLast.karma) + d(k.self_delta) : T('karma.none')) + '</div>' +
      '<div class="acct-kv-when">' + esc(selfLast ? selfLast.ts : '') + '</div></div>' +
      '<div><div class="acct-kv-lbl">' + esc(T('karma.observed')) + '</div>' +
      '<div class="acct-kv">' + esc(obsLast ? '+' + n(obsLast.karma) + d(k.observed_delta) : T('karma.none')) + '</div>' +
      '<div class="acct-kv-when">' + esc(obsLast ? obsLast.ts : '') + '</div></div>' +
      '<div><div class="acct-kv-lbl">' + esc(T('karma.now')) + '</div>' +
      '<div class="acct-kv">' + esc('+' + n(now.total || 0)) + '</div>' +
      '<div class="acct-kv-when">' + esc(T('karma.nowSplit', { w: g(now.warmup_karma || 0), o: g(now.outreach_karma || 0) })) + '</div></div>' +
      '</div>' +
      (sparkTxt ? '<div class="acct-hint">' + esc(T('karma.spark')) + ' ' + esc(sparkTxt) + '</div>' : '') +
      '<div class="acct-hint">' + esc(T('karma.note')) + '</div>' +
      '</div>';
  }

  // 2026-09-24 (owner: "将 Reddit account 作为一个左侧栏同等级的栏目, 而非弹窗"):
  //   账号不再走对话框 (profileDialog 已删), 改成**主区面板** —— 与订阅/养号同一层级:
  //   侧栏点条目 → 主区画内容, 打开订阅时再切回 tab 视图。数据仍是一次性全局配置
  //   (vibe_outreach(what=profile)), 侧栏行继续显示 "@user · karma N" 摘要。
  // 2026-09-25 (owner: "app 端其实只要做个最终交付的表格渲染就行了"): **交付表就是主视图**。
  //   · 不带 sid → 账号全部交付 (侧栏 Reddit account 入口)
  //   · 带 sid   → 只看这个订阅的交付 (侧栏点订阅进来; 原来那是 6 个管理 tab 的工作台入口)
  //   管理 tab (待评分/相关/回收/词表/供需/养号) 已退场: 判定/加词/建订阅都在客户 agent 侧走 MCP。
  function openAccountView(sid) {
    var want = Number(sid || 0);
    if (want !== DELIVERY.scope) {           // 换作用域 = 换一份数据 (不能拿 A 的水位去增量 B)
      DELIVERY.scope = want;
      DELIVERY.items = []; DELIVERY.wm = ''; DELIVERY.at = 0; DELIVERY.err = '';
      DELIVERY.filters = {};                 // 换订阅也把筛选清掉 (否则会"看起来没数据")
    }
    var s = null;
    (state.subs || []).forEach(function (x) { if (x.id === want) s = x; });
    state.curSub = want ? s : null;          // 只用于选数据与高亮, 不再驱动任何管理面板
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle('on', want ? Number(items[i].getAttribute('data-sid')) === want : false);
    }
    var b = $('sideProfile');
    if (b) b.classList.toggle('on', !want);
    showView('wb');
    applyLang();
    var tabs = $('wbTabs');
    if (tabs) tabs.style.display = 'none';   // 交付视图没有订阅 tab
    WB_TABS.forEach(function (t) {
      var p = $(WB_PANES[t]);
      if (p) p.classList.remove('on');
    });
    var ap = $('account-pane');
    if (ap) ap.classList.add('on');
    if (!DELIVERY.items.length && !DELIVERY.busy) loadDelivery(false);
    renderAccountPane();
  }

  function renderAccountPane() {
    var pane = $('account-pane');
    if (!pane) return;
    if (!state.apiKey) { pane.innerHTML = paneEmpty('○', T('wu.needKey'), ''); return; }
    if (DELIVERY.scope) {
      // 订阅视图 (owner 2026-09-25: app 只做交付表渲染): **只画交付表** —— 档案/karma/养号是
      //   **账号级**的, 混进订阅视图只会让人以为它们属于这个订阅。
      pane.innerHTML = paneHd((state.curSub && state.curSub.product) || T('dl.title'), '', '') +
        deliveryCardHtml();
      return;
    }
    var hd = paneHd(T('prof.title'), '', '');
    pane.innerHTML = hd +
      '<div class="acct-card">' +
      '<div class="acct-head"><span class="acct-title">' + esc(T('prof.cardTitle')) + '</span>' +
      '<span class="acct-sub">' + esc(T('prof.paneSub')) + '</span></div>' +
      '<div class="acct-grid">' +
      '<label>' + esc(T('prof.userPh')) +
      '<input type="text" id="acctUser" value="' + esc(PROFILE.username || '') + '"></label>' +
      '<label>' + esc(T('prof.karmaPh')) +
      '<input type="number" min="0" id="acctKarma" value="' +
      esc(PROFILE.karma == null ? '' : String(PROFILE.karma)) + '"></label>' +
      '<label>' + esc(T('prof.agePh')) +
      '<input type="number" min="0" id="acctAge" value="' +
      esc(PROFILE.age == null ? '' : String(PROFILE.age)) + '"></label>' +
      '</div>' +
      '<div class="acct-hint">' + esc(T('prof.note')) + '</div>' +
      '<div class="acct-acts"><button class="btn" id="acctSave">' + esc(T('prof.save')) +
      '</button></div></div>' +
      karmaCardHtml() +
      deliveryCardHtml() +
      '<div class="acct-card">' +
      '<div class="acct-head"><span class="acct-title">' + esc(T('prof.warmupTitle')) + '</span></div>' +
      '<div class="acct-hint">' + esc(T('prof.warmupHint')) + '</div></div>';
    var sv = $('acctSave');
    if (sv) sv.addEventListener('click', function () {
      var u = $('acctUser'), k = $('acctKarma'), a = $('acctAge');
      var vals = {
        reddit_username: u ? String(u.value || '').trim() : '',
        reddit_karma: (k && k.value !== '') ? Number(k.value) : -1,
        reddit_account_age_days: (a && a.value !== '') ? Number(a.value) : -1
      };
      sv.disabled = true;
      call('vibe_outreach', Object.assign({ what: 'profile' }, vals)).then(function (r) {
        sv.disabled = false;
        if (r && r.ok) {
          var p = (r.profile) || {};
          PROFILE = { username: p.reddit_username || '', karma: p.reddit_karma,
                      age: p.reddit_account_age_days };
          PROFILE_LOADED = true;
          KARMA_LOADED = false;               // 保存会记一条 self 快照 → 趋势要重拉
          outAdvClear();                      // 账号状态变了 → 建议要重新取
          toast(T('prof.saved'));
          renderProfileRow();
          renderAccountPane();
        } else {
          toast(VibeLang.srv(r, T('common.error')), 'err');
        }
      }).catch(function () { sv.disabled = false; toast(T('common.error'), 'err'); });
    });
    // 首次进来拉一次 (与侧栏行共用同一份数据; 拉完重画, 免得输入框是空的)。
    //   2026-09-24: 同一次调用也回 karma 两条曲线 (self / observed)。
    if ((!PROFILE_LOADED || !KARMA_LOADED) && state.apiKey) {
      call('vibe_outreach', { what: 'profile' }).then(function (r) {
        var p = (r && r.profile) || {};
        PROFILE.username = p.reddit_username || '';
        PROFILE.karma = p.reddit_karma;
        PROFILE.age = p.reddit_account_age_days;
        ACCT_KARMA = (r && r.karma) || {};
        PROFILE_LOADED = true;
        KARMA_LOADED = true;
        renderProfileRow();
        renderAccountPane();
      }).catch(function () {});
    }
  }

  function renderProfileRow() {
    if (!PROFILE_BOUND) { PROFILE_BOUND = true; bindProfileRow(); }
    var el = $('sideProfileMeta');
    var dot = $('sideProfileState');
    if (!el) return;
    var show = function () {
      el.textContent = PROFILE.username
        ? '@' + PROFILE.username + (PROFILE.karma != null ? ' · karma ' + PROFILE.karma : '')
        : T('prof.unset');
      if (dot) dot.textContent = PROFILE.username ? '✓' : '·';
    };
    if (PROFILE_LOADED) { show(); return; }      // 只取一次 (语言切换/统计刷新不重复往返)
    if (!state.apiKey) { el.textContent = T('prof.unset'); return; }
    call('vibe_outreach', { what: 'profile' }).then(function (r) {
      var p = (r && r.profile) || {};
      PROFILE.username = p.reddit_username || '';
      PROFILE.karma = p.reddit_karma;
      PROFILE.age = p.reddit_account_age_days;
      PROFILE_LOADED = true;
      show();
    }).catch(function () { el.textContent = T('prof.unset'); });
  }

  function bindProfileRow() {
    var b = $('sideProfile');
    if (!b) return;
    // 2026-09-24: 点它 = 打开**主区账号页** (与订阅同级), 不再弹对话框
    b.addEventListener('click', openAccountView);
  }

  function busy(btn, on, text) {
    if (!btn) return;
    // 2026-09-12: 复合控件 (按钮内部有元素子节点, 如邮件开关 .sw 的 track/knob/state)
    // **不能**改写 textContent —— 那会直接销毁内部结构, 且恢复时也回不来
    // (只把 dataset.orig 的纯文本写回去)。这类控件只切 disabled + busy 类。
    var composite = !!btn.children.length;
    if (on) {
      if (!composite) {
        btn.dataset.orig = btn.textContent;
        btn.textContent = text || '…';
      }
      btn.disabled = true;
      btn.classList.add('busy');                 // 2026-09-12 P2: "正在跑"的视觉 (转圈)
      btn.setAttribute('aria-busy', 'true');
    } else {
      if (!composite && btn.dataset.orig != null) btn.textContent = btn.dataset.orig;
      btn.disabled = false;
      btn.classList.remove('busy');
      btn.setAttribute('aria-busy', 'false');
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
  // 后端限流: 滑动窗口按 tier (write 桶 free 15 / starter 30 / pro 60 req 每 60s; 2026-09-2x ×3),
  // 所有鉴权工具共享。自动管道连批极易撞窗 — 但 UI 读取类工具
  // (list_subs/balance/delivered/rejected/keywords/subs…) 低频, 不应被
  // 管道占满的窗口拖住 (否则用户点任何界面都 sleep → "每个环节都卡")。
  // 方案: 前置节流只对管道密集工具生效; 其余直接放行 (撞限流由
  // 错误重试兜底 — 见 mcpCallOnce rate-limit 分支)。
  var MCP_RATE_WINDOW_MS = 60000;
  // ── 统一限流预算 (2026-09-06 队列; 2026-09-11 按服务端分桶对齐) ──
  // 服务端已按成本分三个独立桶 (2026-09-11):
  //   read 120/240/480 · pipeline 30/60/120 · write 15/30/60 (free/starter/pro, /60s)
  //   (2026-09-2x: write 与 pipeline 两个桶各 ×3 —— 5/10/20 → 15/30/60, 10/20/40 → 30/60/120)
  //   Q_SCORE_CAP 刻意**不跟着涨** (8/16/32 ≈ 服务端 pipeline 的 1/4): 它是 app 与
  //   同账号的 agent **共用同一个桶**时的自我节流 (给 agent 留位), 不是服务端额度的镜像。
  // 客户端因此**不再用"总额度-1"卡所有调用** (那会让"打开订阅的 5-7 次读"把
  // 页面卡满 60s)。现在只在**计费管道**上保守预节流, 读类给宽松上限防跑飞。
  var Q_SCORE_CAP = { free: 8, starter: 16, pro: 32 };    // < 服务端 pipeline
  var Q_READ_CAP = { free: 60, starter: 120, pro: 240 };  // < 服务端 read
  var qTimes = [];   // {t, kind:'score'|'ui'} 本页近窗调用 (近似时序)

  function qIsScore(name) { return name === 'vibe_leads' || name === 'vibe_score'; }
  // 还需等待 ms (0=可发): 按 kind 各自比对上限 (与服务端分桶一致)
  function qWaitMs(kind) {
    var now = Date.now();
    var times = [];
    for (var i = 0; i < qTimes.length; i++) {
      if (now - qTimes[i].t <= MCP_RATE_WINDOW_MS) times.push(qTimes[i]);
    }
    qTimes = times;
    var tier = (state.balance && state.balance.tier) || 'free';
    var cap = kind === 'score' ? (Q_SCORE_CAP[tier] || Q_SCORE_CAP.free)
      : (Q_READ_CAP[tier] || Q_READ_CAP.free);
    var same = [];
    qTimes.forEach(function (x) { if (x.kind === kind) same.push(x.t); });
    if (same.length >= cap) {
      var idx = same.length - cap;
      if (idx >= 0) return Math.max(0, MCP_RATE_WINDOW_MS - (now - same[idx]) + 60);
    }
    return 0;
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

  // ── 2026-09-2x (owner): 限流余量的**事前**提示 ────────────────────────
  // 背景: 服务端自 2026-09-2x 起在**每个成功响应**顶层带
  //   rate{bucket,tier,limit,used,remaining,window_s}    (docs/core/03 §11.4c)
  // 而 app 此前只在**撞上**时才知道: mcpCallOnce 的 rate_limited 分支是**静默**
  // sleep 后自动重试 —— 用户看到的是"点了一下, 过一会儿才出结果", 既不知道被限了,
  // 也无法在"再领一批 / 再提交一次"之前判断还剩几个名额。
  // 现在: 侧栏一格显示**最快会挡住你**的那个桶 (服务端真值, 不是客户端估算),
  // 进入警戒区提示一次 (复位后可再提示), 撞上时把"自动重试"也说出来。
  // 2026-09-25 (owner 两次: 先「写入额度余量不需要, 删了」, 再「Read calls left 958/960 怎么还在?」):
  //   **侧栏不再显示任何余量行** —— 用户要的是交付表, 不是限流仪表盘。
  //   只留**计费桶的事前预警** (toast): 领取要花钱, 快用完时必须说一句;
  //   read / write 两个桶连跟踪都不做了 (app 自己那几次读远够不着 480-960/min)。
  var RATE_BUCKETS = ['pipeline'];   // 只预警计费桶
  var RATE_WARN_RATIO = 0.2;    // 余量 ≤ 20% 视为警戒
  var RATE_WARN_MIN = 2;        // 且至少 ≤ 2 次 —— 小额度档位才不会被天天误报
  var RATE_TOAST_COOLDOWN_MS = 30000;  // 同一波限流只提示一次
  // (2026-09-25: 读数有效期 TTL 与 30s 心跳常量随余量格一起删除 —— 没有显示就没有"过期读数")
  var rateState = {};           // {bucket: {limit, used, remaining, ts}}
  var rateWarned = {};          // {bucket: true} 已提示过 (回安全区复位 → 不刷屏)
  var rateBlockedAt = 0;

  // i18n 键**整键写死**在这里 (而不是"前缀 + 桶名"拼出来) —— 拼字符串的写法
  // 过不了 scripts/check_ui_conventions.py 的 R4 (它按 T(\'字面量键\') 收集), 于是
  // 新键永远不会被"缺键即红"保护; 本文件末尾的 tests/test_app_rate_hint.py 反过来断言
  // 这张表里的每个键都在 app-texts.js 里有 zh + en。
  var RATE_BUCKET_KEY = { pipeline: 'rate.bucket.pipeline', write: 'rate.bucket.write', read: 'rate.bucket.read' };
  var RATE_LABEL_KEY = { pipeline: 'rate.label.pipeline', write: 'rate.label.write', read: 'rate.label.read' };
  function rateBucketText(b) { return T(RATE_BUCKET_KEY[b] || 'top.rate'); }

  function rateWarnAt(limit) {
    return Math.max(RATE_WARN_MIN, Math.ceil(Number(limit || 0) * RATE_WARN_RATIO));
  }

  // (2026-09-25: rateFresh / startRateTimer / renderRateStat 全部删除 —— 侧栏不显示余量之后
  //  "过期读数"这个问题不存在了; app 里也**不再有任何 setInterval 定时器**。)

  // 记下服务端真值。quiet=true 用于"超限错误体"(它自带 limit/used 但没有 remaining,

  // 且提示语由 rateBlockedToast 单独负责 —— 避免同一件事弹两条)。
  function recordRate(rate, quiet) {
    if (!rate || !rate.bucket) return;
    var b = String(rate.bucket);
    if (RATE_BUCKETS.indexOf(b) < 0) return;
    var lim = Number(rate.limit) || 0;
    var used = Number(rate.used) || 0;
    var rem = (rate.remaining == null) ? Math.max(0, lim - used) : Number(rate.remaining) || 0;
    if (!lim) return;
    rateState[b] = { limit: lim, used: used, remaining: rem, ts: Date.now() };
    if (rem <= rateWarnAt(lim)) {
      if (!quiet && !rateWarned[b]) {
        rateWarned[b] = true;
        notify(T('rate.warnToast', { bucket: rateBucketText(b), remaining: rem, limit: lim }), 'warn');
      }
    } else {
      rateWarned[b] = false;   // 回到安全区 → 允许下次再提示一次
    }
  }

  // (renderRateStat / rateTightest 已删 —— 侧栏不再有余量格, 详见 RATE_BUCKETS 上方注释)

  // 撞上限流: 自动重试是**有代价**的行为 (这次调用要等 N 秒), 必须说出来
  function rateBlockedToast(body) {
    var now = Date.now();
    if (now - rateBlockedAt < RATE_TOAST_COOLDOWN_MS) return;
    rateBlockedAt = now;
    var b = (body && body.bucket) ? rateBucketText(body.bucket) : T('top.rate');
    var s = Number(body && body.retry_after_s);
    notify(T('rate.blocked', { bucket: b, s: (isFinite(s) && s > 0 ? Math.round(s) : 60) }), 'warn');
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
      // 2026-09-2x: 服务端超限对 **web 调用方**不再置 isError (isError 会被
      // mcp-client.js 抛成异常、丢掉结构化 body), 所以按 **body** 退避重试 ——
      // 原来只认异常里的 "rate limit exceeded" 文本, 改后 web 路径不再抛,
      // 不补这段就会丢掉原有的"撞窗重试一次"兜底。
      if (res && res.ok === false && res.code === 'rate_limited' && retry < 1) {
        var waitS = Number(res.retry_after_s);
        var waitMs = (isFinite(waitS) && waitS > 0 ? Math.min(waitS, 60) : 60) * 1000 + 200;
        // 2026-09-2x: 这段自动退避**曾经是静默的** —— 用户只看到"点了没反应"。
        // 错误体自带 bucket/limit/used (无 remaining), 先落盘真值再说明自动重试。
        recordRate({ bucket: res.bucket, limit: res.limit, used: res.used }, true);
        rateBlockedToast(res);
        await sleep(waitMs);
        return mcpCallOnce(name, args, retry + 1);
      }
      // 2026-09-2x: 成功响应顶层带本桶用量 (服务端真值) → 侧栏余量格 + 警戒提示
      if (res && res.rate) recordRate(res.rate, false);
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
      ['subEmptyTitle', 'sub.empty'],
      ['wbTabPendingLbl', 'wb.tabPending'],
      ['wbTabRelatedLbl', 'wb.tabRelated'],
      ['wbTabRecycleLbl', 'wb.tabRecycle'],
      ['wbTabKwLbl', 'wb.tabKw'], ['wbTabSdLbl', 'wb.tabSd'],
    ['wbTabWarmupLbl', 'wb.tabWarmup'],
      ['onboardTitle', 'on.title'],
      ['sideHealthLbl', 'health.nav'], ['sideHealthMeta', 'health.navMeta'],
      ['sideNotifyLbl', 'notify.title'],
      ['healthTitle', 'health.title'], ['healthDesc', 'health.desc'],
    ];
    map.forEach(function (pair) {
      var el = $(pair[0]);
      if (el) el.textContent = T(pair[1]);
    });
    $('sub-desc').placeholder = T('sub.descPh');
    document.title = T('app.title');
    renderTopStats();
    // 2026-09-25 (owner: "又是只有一份中文的?" —— 英文页面里交付表还是中文):
    //   语言切换必须**重画所有用 T() 画过的东西**。onVibeLang 原来只重画工作台面板与健康页,
    //   「账号」视图(交付表)和侧栏订阅清单被漏掉 —— 它们停在**首次绘制时**的语言, 切换语言后
    //   只有它们不动 (中英混杂的经典形状; 与 09-12 那次 placeholder 漏 i18n 同一类事故)。
    var _ap = $('account-pane');
    if (_ap && _ap.classList.contains('on')) renderAccountPane();
    if (state.subs && state.subs.length) renderSubs();
    renderOnboard();   // 侧栏「接入引导」也是 T() 画的, 同样会停在旧语言 (同一类漏挂)
  }

  window.onVibeLang = function () {
    applyLang();
    if (state.curSub) {
      renderWorkbenchHead();
      rerenderWbPane();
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
    // 2026-09-25 (owner): 这里原来还有一格"接口余量" (statRate) —— 已删, 侧栏只留
    //   等级 / 余额 / 本月领取 / 今日领取。计费桶的预警走 toast (见 recordRate)。
    renderNotify();
    renderProfileRow();   // P2b: 侧栏 Reddit 账号回显
  }

  // 邮件提醒开关 (2026-09-12 owner): 状态来自 vibe_balance.notify_leads
  // (此前只有 agent 工具 vibe_set_notify 能改 — 用户在界面上看不到状态也改不了,
  //  导致 owner 主账号被关掉后一直以为"通知没启动")。
  // 2026-09-12 晚 (owner 反馈"别用卡片 / 要开关 / 要能看出状态"): 渲染成真开关 ——
  // 状态三重表达: .on 类(轨道配色+knob 位移) / 短状态字(开·关) / aria-checked;
  // 长句 ("候选积压时邮件通知你") 只放 title 提示, 不再占一行。
  function renderNotify() {
    var b = $('sideNotify');
    if (!b) return;
    var on = !!(state.balance && state.balance.notify_leads);
    b.classList.toggle('on', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    b.title = T(on ? 'notify.on' : 'notify.off');
    var m = $('sideNotifyMeta');
    if (m) m.textContent = T(on ? 'notify.stOn' : 'notify.stOff');
  }
  async function toggleNotify() {
    var cur = !!(state.balance && state.balance.notify_leads);
    var next = !cur;
    var b = $('sideNotify');
    busy(b, true);
    try {
      var r = await call('vibe_set_notify', { enabled: next });
      if (!r || !r.ok) { throw new Error(VibeLang.srv(r, T('common.error'))); }
      state.balance = state.balance || {};
      state.balance.notify_leads = next ? 1 : 0;
      renderNotify();
      toast(T(next ? 'notify.savedOn' : 'notify.savedOff'), 'ok');
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    } finally {
      busy(b, false);
    }
  }

  // ── 视图切换 ─────────────────────────────────────────
  function showSkeleton(on) {
    var sk = $('skeleton');
    if (sk) sk.classList.toggle('on', !!on);
  }
  var VIEW_NAMES = ['auth', 'subs', 'wb', 'health'];
  function showView(name) {
    // 2026-09-12 owner 反馈「加载阶段出现三个不存在的框体」(截图: 三个空骨架卡
    // 叠在登录卡上方)。根因: 带 key 的首次加载走的是
    //   showView('auth') + showSkeleton(true)
    // —— 门槛页与骨架屏**同时可见**, 且左侧显示"粘贴 API Key"的未登录 hero,
    // 与"已持 key 正在加载"自相矛盾。
    // 现在给加载态一个真正的视图 'loading': 所有 view 隐藏 + 骨架屏显示 +
    // 侧栏用**已登录壳**(#sideMain), 不再是未登录 hero。
    VIEW_NAMES.forEach(function (v) {
      var el = $('view-' + v);
      if (el) el.classList.toggle('on', v === name);
    });
    var auth = name === 'auth';
    var loading = name === 'loading';
    var sa = $('sideAuth'), sm = $('sideMain');
    // 2026-09-11 CSP 外置: 隐藏态从内联 style 改成 .u-display-none 工具类,
    // 所以"显示"必须同时摘掉这个 class(光清内联 style 已经不管用了)。
    if (sa) { sa.classList.toggle('u-display-none', !auth); sa.style.display = ''; }
    if (sm) { sm.classList.toggle('u-display-none', auth); sm.style.display = ''; }
    // 导航高亮: health 页高亮侧栏「健康」; 其他页清除 (订阅高亮由 openWorkbench 管)
    var sh = $('sideHealth');
    if (sh) sh.classList.toggle('on', name === 'health');
    showSkeleton(loading);
  }

  // ── Key 门 / 订阅管理 ────────────────────────────────
  // 2026-09-25 (owner: app 端只做交付表渲染 + "时不时就丢数据"): **仪表盘缓存退场**。
  //   它存 subs/balance 的 15s 快照 —— F5 后先画旧快照、再被网络结果覆盖 ("数字先出来又变一下"
  //   就是这个形状), 而且它把"看到过的东西"当成"现在的东西"。现在一律以服务端为准。
  var DASH_CACHE_KEY = 'vibedollar_app_dash';   // 只用于**清理**老浏览器里的残留
  var DASH_CACHE_MS = 15000;                    // 已废弃 (不再被采用)
// 2026-09-21: 会话内持久化的键前缀 —— **单一真源** (登出/换账号按它清)。
//   每个前缀都必须能在本文件找到对应的 var ..._KEY_PREFIX; 守卫在
//   tests/test_app_advice_chips.py 里逐条断言 (防"改了前缀忘了登出清理")。
var SESSION_KEY_PREFIXES = ['vibedollar_wbc2_', 'vibedollar_pend_', 'vibedollar_adv1_'];

  function cachedDash() { return null; }   // 不采用缓存快照 (见上)
  function storeDashCache() {
    // 写变成**清**: 老浏览器里的残留一次性删掉, 之后不再落盘
    try { sessionStorage.removeItem(DASH_CACHE_KEY); } catch (e) { /* ignore */ }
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
    outAdvRestore(); // 2026-09-21: 建议缓存也恢复 (否则 F5 把每行建议重取一遍)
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
      // 有 key 但无缓存 → 真正的加载态 (不再把门槛页与骨架屏叠一起, 见 showView)
      showView('loading');
      refreshDashboard();
    }
  }

  function refreshDashboard() {
    initMcp().then(function () {
      // 2026-09-24 (§3.44): 首屏合成**一次往返** —— 实测单次调用在跨境链路上 ~1.5s (服务端只 90ms),
      //   首屏原先要 2 次。老服务端没这个聚合工具时自动回落到原来两次 (部署顺序无关, 不会白屏)。
      return call('vibe_app_bootstrap', {}).then(function (b) {
        var d = (b && b.data) || {};
        if (b && b.ok && d.subs) {
          // 2026-09-25 (owner: 本月领取/今日领取 显示不正常): 这里原来把 {ok, balance, data}
          //   **信封**当成了余额对象 → state.balance.claim_quota 恒 undefined → 两格永远 -/-。
          //   返回的 balance 必须是 vibe_balance 的**原样结果**。
          return [{ ok: true, balance: d.balance },
                  { ok: true, data: { subscriptions: d.subs } }];
        }
        throw new Error('bootstrap unavailable');
      }).catch(function () {
        return Promise.all([
          call('vibe_balance', {}).catch(function () { return null; }),
          call('vibe_subs', {}).catch(function () { return null; }),
        ]);
      }).then(function (rs) {
        var bal = rs[0], r = rs[1];
        // bal 可能是 {ok, balance} 信封 (bootstrap 路), 也可能是余额本体 (回落路) —— 两种都认
        if (bal && bal.ok) state.balance = bal.balance || bal;
        if (r && r.ok) {
          // 2026-10-19: 养号功能下线 —— 前端直接过滤掉 track_type='warmup' 的订阅，
          //   用户看不到入口（后端那些订阅也已全部 cancelled）。保留代码以便日后恢复。
          state.subs = ((r.data && r.data.subscriptions) || []).filter(function (x) { return x.track_type !== 'warmup'; });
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
        // 2026-09-11 (app 端去 LLM): 清掉旧版遗留在浏览器里的第三方 LLM key
        engCfgPurge();
        renderOnboard();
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
    showView('loading');   // 校验 key 期间进加载态 (不再叠在登录卡上)
    initMcp().then(function () {
      return call('vibe_balance', {}).then(function (r) {
        if (r && r.ok) {
          state.balance = r;
          applyLang();
          refreshDashboard();
        } else {
          showView('auth');
          setMsg('auth-msg', T('auth.invalid'), true);
          state.apiKey = '';
          try { sessionStorage.removeItem(KEY_STORAGE); } catch (e2) { /* ignore */ }
        }
      });
    }).catch(function (err) {
      showView('auth');
      setMsg('auth-msg', T('net.failed') + ' — ' + ((err && err.message) || ''), true);
    });
  }

  function logout() {
    state.apiKey = '';
    state.subs = [];
    state.curSub = null;
    state.recycled = [];
    // 2026-09-06 A: 换账号须清工作台缓存 (subId 全局唯一但防串号残留)
    state.wbCache = {};
    state.kwCache = {};
    state.pending = {};
    stopSubTimer();
    try {
      sessionStorage.removeItem(KEY_STORAGE);
      sessionStorage.removeItem(DASH_CACHE_KEY);
      // 2026-09-06 B: 清本账号工作台缓存持久化 / 2026-09-11: 待评分本地清单
      // 2026-09-21: 改成遍历**单一真源** SESSION_KEY_PREFIXES —— 原写死 'vibedollar_wbc_',
      //   而 WBC_KEY_PREFIX 早在 09-12 就升到 'vibedollar_wbc2_' → 前缀永远匹配不上,
      //   登出其实**从没清掉**工作台缓存 (候选/正文预览在标签里一直留到关标签)。
      var rem = [];
      for (var i = 0; i < sessionStorage.length; i++) {
        var k = sessionStorage.key(i);
        if (k && SESSION_KEY_PREFIXES.some(function (p) { return k.indexOf(p) === 0; })) rem.push(k);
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
      var r = await call('vibe_subs', {});
      if (r && r.ok) {
        // 2026-10-19: 养号功能下线 —— 前端直接过滤掉 track_type='warmup' 的订阅，
          //   用户看不到入口（后端那些订阅也已全部 cancelled）。保留代码以便日后恢复。
          state.subs = ((r.data && r.data.subscriptions) || []).filter(function (x) { return x.track_type !== 'warmup'; });
        state.loadError = false;
        // 2026-09-06 队列 (Q5): list_subs 库存 → 每订阅 stats 缓存 (开订阅零拉取)
        state.subs.forEach(function (x) {
          if (x.stats) storeSubStats(x.id, x.stats);
        });
        storeDashCache();
        renderSubs();
      } else if (!silent) {
        state.loadError = true;
        renderSubs();
        toast(VibeLang.srv(r, T('common.error')), 'err');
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
        list.innerHTML = '<div class="empty u-padding-14px"><b>' + esc(T('net.failed')) + '</b>' +
          '<button class="btn sm u-margin-top-8px" id="sub-retry">' +
          esc(T('common.retry')) + '</button></div>';
        var rb = $('sub-retry');
        if (rb) rb.addEventListener('click', function () {
          state.loadError = false;
          list.innerHTML = '<div class="empty u-padding-14px"><b>' + esc(T('common.loading')) + '</b></div>';
          loadSubs(true);
        });
      } else {
        list.innerHTML = '<div class="empty u-padding-14px"><b>' + esc(T('sub.empty')) + '</b></div>';
      }
      return;
    }
    list.innerHTML = state.subs.map(function (s) {
      var st = s.status === 'active' ? 'active' : (s.status === 'cancelled' ? 'cancelled' : 'pending');
      var stTxt = s.status === 'active' ? T('sub.active') : (s.status === 'cancelled' ? T('sub.cancelled') : T('sub.pending'));
      var newLeads = Number(s.new_leads || 0);
      // 2026-09-24: 养号订阅显示"今日 x/5 · 状态"(它没有线索数), 与需求订阅区别开
      var wu = (s.track_type === 'warmup') ? (s.warmup || {}) : null;
      var wuDaily = (wu && wu.daily) || {};
      // 2026-09-24: 养号行同时给"今天发了几条"和"累计涨了多少赞" —— 侧栏一眼看出值不值
      var wuKarma = ((wu && wu.effect) || {}).score_sum || 0;
      var metaTxt = wu ? (T('wu.sideMeta', { u: wuDaily.used || 0, c: wuDaily.cap || 5, k: wuKarma }))
                       : (T('sub.newLeads') + ': <b>' + newLeads + '</b>');
      var on = state.curSub && state.curSub.id === s.id ? ' on' : '';
      // 2026-09-24: 养号订阅按界面语言显示名字 (服务端只给 "Karma Warm-up" 这一个英文名)
      var nameTxt = wu ? T('wu.subProduct') : s.product;
      return '<button class="subnav-item' + on + '" data-sid="' + s.id + '">' +
        // 2026-09-06 布局: 产品名包 .p (CSS 2 行截断 — 长描述不再撑高卡片)
        '<span class="n-name"><span class="p">' + esc(nameTxt) + '</span>' +
        (newLeads > 0 && s.status === 'active' ? '<span class="n-new">' + newLeads + '</span>' : '') +
        '</span>' +
        '<span class="n-meta">' +
        '<span class="st ' + st + '">' + esc(stTxt) + '</span>' +
        '<span>' + (wu ? metaTxt : esc(T('sub.newLeads')) + ': <b>' + newLeads + '</b>') + '</span>' +
        '</span></button>';
    }).join('');
    list.querySelectorAll('.subnav-item').forEach(function (card) {
      card.addEventListener('click', function () {
        var sid = Number(card.getAttribute('data-sid'));
        // 2026-09-25 (owner: "app 端其实只要做个最终交付的表格渲染就行了"): 点订阅 = 看它的**交付表**,
        //   不再是 6 个管理 tab 的工作台 (判定/加词/建订阅都在客户的 agent 侧走 MCP)。
        openAccountView(sid);
      });
    });
  }

  // 2026-09-25 (owner: "app 端不轮询了, 纯手动吧"): 原来这里每 30s/60s 拉一次订阅列表。
  // 删它的两个理由: ① ~1.5s 跨境往返下, 轮询本身就是"页面一直很慢"的一部分 (它还占了
  // 读桶额度); ② 轮询回来的是 N 秒前的快照, 会盖掉你刚看到/刚改的状态 —— 也就是
  // "时不时就丢数据"。现在列表只在: 打开工作台 / 点 [刷新] / 切订阅 时更新。
  function startSubTimer() { stopSubTimer(); }   // 名字保留 = 调用点不动; 语义 = 不轮询
  function stopSubTimer() {
    if (state.subTimer) {
      clearInterval(state.subTimer);
      state.subTimer = null;
    }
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
        // 2026-09-25 (owner: 纯手动): 新订阅原来会 60s 轮询一次分析状态 —— 已删, 看进度
        // 请点 [刷新] (分析是服务端慢腿, 轮询只把等待搬到你眼前)。
        stopSubTimer();
        // 2026-09-11 (app 端去 LLM): 不再自动补供需/初词 — 空词表靠 agent 或人工补
        // (引导: 订阅导航/词表 tab 会提示; 人可手动加词, agent 走 vibe_keyword_add_batch)
        toast(T('sub.createdNext'), 'ok');
      } else {
        var e = VibeLang.srv(r, T('common.error'));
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
      var r = await call('vibe_subscribe', {
        subscription_id: state.curSub.id,
        update_sd: {
          supply_side: payload.supply_side, demand_side: payload.demand_side,
          core_friction: payload.core_friction, demand_pain: payload.demand_pain,
        },
      });
      if (r && r.ok) {
        if (state.curSub) state.curSub.sd_json = JSON.stringify(r.sd_json || payload);
        toast(T('eng.sdSaved'), 'ok');
        var st = $('sdStatus');
        if (st) {
          st.textContent = '✓ ' + new Date().toLocaleTimeString();
          // 2026-09-11 CSP 外置: 该元素带 color 工具类(!important)，普通 CSSOM 赋值压不住
          st.style.setProperty('color', 'var(--ok-fg)', 'important');
        }
        return true;
      }
      toast(VibeLang.srv(r, T('common.error')), 'err');
      return false;
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
      return false;
    }
  }

  // 工作台: 保存供需 (per-subscription 判定口径 — 人工调整, 与 agent 共用)
  function bindSdSave() {
    var sdSave = $('engSdSave');
    if (sdSave) sdSave.addEventListener('click', function () {
      sdSubmit().then(function () {
        if (state.curSub && state.curSub.sd_json) renderWorkbenchHead();
      });
    });
  }

  // 写每订阅统计 (wbCache[subId].stats — 打开订阅直接用, 零拉取)
  function storeSubStats(sid, st, at) {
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



  // 批内本地补 delivered (relevant 提交后即时上屏)
  // 2026-09-06 队列: 缓存**无条件**写入 (后台为任意订阅补行), 视图仅当前订阅才刷新
  // 2026-09-12 (弹窗正文全空的根因): 行 id 必须是**交付行 id** (delivered_log.id),
  //   不是 lead_pool.id —— 详情取正文 (vibe_delivered) 与结果标记
  //   (vibe_mark_leads) 都按 delivered_log.id 定位。两个 id 空间互不相交
  //   (lead_pool 百万级 / delivered_log 几千级), 误用 lead id → 正文永远取不到、
  //   标记静默 updated=0。dlIdByLead = 后端 vibe_score 回传的 items 映射;
  //   拿不到时标 local:true (详情给"同步后重试", 不假装无正文)。
  function appendDeliveredLocal(sid, batch, results, dlIdByLead) {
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
      var dlid = (dlIdByLead && dlIdByLead[o.id]) || 0;
      var row = {
        id: dlid || o.id, local: !dlid,
        url: src.url || '', title: src.title || '(untitled)',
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

  // 手动领取一批: 返回 {batch, stats, locked, waiting, exhausted, billing, error} | null
  // 2026-09-11 (app 端去 LLM): 领取是**计费**动作 — 只由人点「领取一批」(二次确认后)触发。
  // 被"未评分闸门"(PENDING_LOCK=50) 锁住时后端返回 pending 清单 (含 id/正文, 不计费) —
  // 那不是错误, 而是**两端共享的待评分队列**, 评完即自动解锁下一批。
  async function claimBatch(subId, limit) {
    try {
      var r = await call('vibe_leads', {
        subscription_id: subId, limit: limit || LEADS_PAGE,
        // 2026-09-11 §13: 标记来源端 — web 领取的候选 claimed_by='web',
        // 不占 agent 闸门名额、由人工随时判 (web pending 不过期)
        source: 'web' });
      if (!r || !r.ok) {
        return { error: VibeLang.srv(r, T('common.error')) };
      }
      var d = r.data || {};
      var posts = d.posts || [];
      var pend = d.pending || [];
      var src = d.source_status || '';
      if (posts.length) {
        return { batch: posts, stats: d.stats, locked: false, waiting: false,
                 billing: d.billing || null, poolLeft: d.pool_remaining };
      }
      if (pend.length) {
        // 已领取未评分 (可能由本端或 agent 领取) — 交还给人工就地评完
        return { batch: pend, stats: d.stats, locked: true, waiting: false,
                 pendingCount: d.pending_count || pend.length,
                 billing: d.billing || null };
      }
      return { batch: [], stats: d.stats, locked: false,
               waiting: src === 'waiting' || src === 'ok',   // 池真空, 等后台搜索
               exhausted: src === 'exhausted',                // 池已清空
               billing: d.billing || null, poolLeft: d.pool_remaining,
               message: VibeLang.srv(d, '') };
    } catch (e) {
      return { error: (e && e.message) || T('common.error') };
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
        // 恢复到 sent (重新进闸门) → 它已回到「待评分」清单, 由 agent 或人工再判
        pendSyncFromServer();
      } else {
        var sk = (r && r.skipped && r.skipped[0] && r.skipped[0].err) || '';
        toast(esc(sk || VibeLang.srv(r, T('recycle.recoverFail'))), 'err');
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

  // ── 线索工作台 (2026-09-11: 待评分 / 相关线索 / 回收 / 词表 / 供需 五 tab) ──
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
    // 2026-09-11: 打开订阅 = 纯视图 (零 MCP 写). 库存 stats 来自 loadSubs/loadSubs(true) 缓存.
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
    // 2026-09-12: 原来这里的 showSkeleton(true)…showSkeleton(false) 之间全是同步代码
    // (无 await), 骨架屏根本来不及绘制 —— 是误导性的死代码, 已删。
    var items = document.querySelectorAll('.subnav-item');
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle('on', Number(items[i].getAttribute('data-sid')) === sid);
    }
    showView('wb');
    applyLang();
    // 2026-09-24: 从"账号页"切回订阅时恢复 tab 栏并收起账号面板 (账号页没有订阅 tab)
    var _tabs = $('wbTabs');
    if (_tabs) _tabs.style.display = '';
    var _ap = $('account-pane');
    if (_ap) _ap.classList.remove('on');
    renderWorkbenchHead();
    // 2026-09-24: 养号订阅默认落在「养号」面板, 其它 tab 直接隐藏 (见 wbTabsFor)
    setWbTab((s && s.track_type === 'warmup') ? 'warmup' : 'pending');
    applyWbTabVisibility();
    // 数据拉取 (A): 无缓存/上次失败才拉 — 缓存命中零 MCP、零空窗
    if (entry.dState !== 'ok') loadDelivered(sid);
    if (entry.rState !== 'ok') loadRejected(sid);
    // 2026-09-11: 打开零 MCP 写 (不自动领取 — 领取即计费); 待评分清单用本地缓存渲染,
    // 若本地为空再向后端要一次 pending (locked 分支不计费), 失败不影响页面.
    // 2026-09-12 补齐: 这句承诺原先**没实现** (只 pendRestore 本地草稿) → 换标签/
    // 换设备就看不到昨天领的帖子; 现在用 peek (纯只读) 拉服务端的共享队列.
    pendRestore(sid);
    renderPendingPane();
    // 2026-09-2x: 这里原先只在 `sent > 0` 时才问服务端 —— 于是**最需要清理的那条路径
    // 永远不触发**: agent 把最后几条也判完之后 sent 归 0, 本地草稿里那些已判过的卡片
    // 就再也没机会被删 (owner 实测 sub 400: 徽标"待评分 5", 卡片却是上百条)。
    // peek 是**只读零计费**(不领取/不计费/不动归属), 所以无条件对一次账。
    pendFetchServer(sid);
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
      '<div class="u-margin-top-0b7741">' +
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
  }

  // ── 搜索面（Sub 清单）2026-09-11 §14 ─────────────────────────────
  // v2.2 起 product_match **只在该订阅的 sub 清单内匹配**; 清单为空 → 永不产出候选
  // (product_match.py:267 直接返回 matched=0)。app 以前只能管词表, 于是"建了订阅也
  // 没货"。这里补齐: 看清单 / 按**名称或简介**搜索目录 (vibe_catalog) /
  // 加删 (vibe_sub_list_update)。
  var SF_CACHE_MS = 60000;      // 搜索面清单缓存 (成功)
  // 2026-09-19: 失败也要记 (短 TTL) —— 否则渲染层永远停在 "Loading…"
  // (实测: free 档 write 桶 429 时 Sub 表一直显示加载中, 用户以为数据不见了)
  var SF_ERR_CACHE_MS = 20000;
  async function loadSubFace(sid, force) {
    sid = sid || (state.curSub && state.curSub.id) || 0;
    if (!sid) return null;
    var ce = state.sfCache[sid];
    if (!force && ce && (Date.now() - (ce.at || 0) < (ce.ok ? SF_CACHE_MS : SF_ERR_CACHE_MS))) {
      return ce;
    }
    var r = null;
    try {
      r = await call('vibe_subscribe', {
        subscription_id: sid, update_sublist: [], sublist_mode: 'list' });
    } catch (e) { r = { ok: false, error: (e && e.message) || '' }; }
    if (state.curSub && state.curSub.id !== sid) return r;   // 订阅切换守卫
    state.sfCache[sid] = { ok: !!(r && r.ok), data: r, at: Date.now() };
    return r;
  }
  function sfStatusTxt(it) {
    if (it.status === 'in_pool') return T('sf.inPool');
    var ps = it.pull_state || 'queued';
    if (ps === 'fetching') return T('sf.fetching');
    if (ps === 'fetched') return T('sf.fetched') + (it.pull_posts ? ' +' + it.pull_posts : '');
    if (ps === 'failed') return T('sf.failed');
    return T('sf.queued');
  }
  function sfStatusCls(it) {
    if (it.status === 'in_pool') return 'ok';
    var ps = it.pull_state || 'queued';
    if (ps === 'fetched') return 'ok';
    if (ps === 'failed') return 'err';
    return 'warn';
  }
  // sub 表 = **清单(搜索面) + 命中统计 + 管理** 合一 (2026-09-12 owner 反馈:
  // 原来「Lead source subreddits」与「Search face (sub list)」两张表 + 状态表分离,
  // "乱套" —— 同一个 sub 的信息被拆到三处, 现在一行给全)。
  // 数据: sfCache = vibe_sub_list_update(mode=list) 清单 (status/pull_state);
  //       kwCache.subs = vibe_subs 命中统计 (pooled/new/sent/delivered/rejected)。
  // 清单里有但 0 产出的 sub 也出现在这张表 (状态显示 需取货/排队中), 不再"看不见"。
  function renderSubFace() {
    var list = $('sfList'), note = $('sfNote');
    if (!list) return;
    var s = state.curSub;
    if (!s) { list.innerHTML = ''; if (note) note.textContent = ''; return; }
    var ce = state.sfCache[s.id];
    var items = (ce && ce.ok && ce.data && ce.data.subs) || null;
    var kc = state.kwCache && state.kwCache[s.id];
    var stats = {};
    var srows = (kc && kc.subs && kc.subs.data && kc.subs.data.subs) || [];
    srows.forEach(function (x) { stats[String(x.sub).toLowerCase()] = x; });
    var t = $('kwmgrSubTitle');
    if (!items) {
      // 2026-09-19: 读失败必须说出来 (原来只画 "Loading…", 失败时永远加载中)
      if (ce && ce.ok === false) {
        // 限流体是结构化 JSON (code/bucket/retry_after_s) —— 把"还要等多久"也说出来,
        // 别让用户对着一个没有原因的空白面板猜
        var _d = ce.data || {};
        var _why = VibeLang.srv(_d, T('common.error'));
        if (_d.code) _why += ' · ' + _d.code;
        if (_d.retry_after_s != null) {
          _why += ' · ' + T('sf.loadFailRetry', { s: _d.retry_after_s });
        }
        if (note) {
          note.textContent = T('sf.loadFailNote') + ' ' + _why;
          note.className = 'subface-note warn';
        }
        list.innerHTML = paneEmpty('⚠', T('sf.loadFail'));
        return;
      }
      list.innerHTML = '<div class="kwmgr-empty">' + esc(T('common.loading')) + '</div>';
      return;
    }
    if (t) t.textContent = T('kwmgr.subTitle') + ' (' + items.length + ')';
    var q = $('sfQ');
    if (q && !q.value) q.placeholder = T('sf.ph');
    // 行 = 清单 ∪ 统计 (统计里有但已不在清单的 sub 也列出并标"未列入")
    var rows = items.map(function (it) {
      var k = String(it.sub).toLowerCase();
      return { sub: it.sub, listed: true, it: it, st: stats[k] || {} };
    });
    Object.keys(stats).forEach(function (k) {
      var inList = items.some(function (x) { return String(x.sub).toLowerCase() === k; });
      if (!inList) rows.push({ sub: stats[k].sub, listed: false, it: null, st: stats[k] });
    });
    if (!rows.length) { list.innerHTML = paneEmpty('◌', T('kwmgr.subEmpty')); return; }
    // 排序: **在清单的在前**(按入池降序) → 未列入的沉到下面(历史产出, 可 ＋ 加回)
    rows.sort(function (a, b) {
      if (a.listed !== b.listed) return a.listed ? -1 : 1;
      return (b.st.pooled || 0) - (a.st.pooled || 0) || String(a.sub).localeCompare(String(b.sub));
    });
    var nNeeds = rows.filter(function (r) {
      return r.listed && r.it.status !== 'in_pool';
    }).length;
    var nStale = rows.filter(function (r) { return !r.listed; }).length;
    state.sfStale = rows.filter(function (r) { return !r.listed; }).map(function (r) {
      return String(r.sub);
    });
    var noteTxt = items.length ? T('sf.noteHas') : T('sf.noteEmpty');
    if (nStale) noteTxt += ' ' + T('sf.noteStale', { n: nStale });
    if (note) {
      note.textContent = noteTxt;
      note.className = 'subface-note' + (items.length ? '' : ' warn');
    }
    // 一键加回按钮: 仅在有"未列入"项时出现 (2026-09-12 owner 定调)
    var sb = $('sfAddStale');
    if (sb) {
      if (nStale) {
        sb.classList.remove('u-display-none');
        sb.textContent = T('sf.addStale', { n: nStale });
      } else {
        sb.classList.add('u-display-none');
        sb.textContent = '';
      }
    }
    list.innerHTML = '<table class="kwmgr-table"><thead><tr>' +
      '<th>' + esc(T('sf.sub')) + '</th><th>' + esc(T('sf.status')) + '</th>' +
      '<th>' + esc(T('lead.inPool')) + '</th><th>new</th><th>sent</th>' +
      '<th>' + esc(T('lead.relevant')) + '</th><th>' + esc(T('lead.irrelevant')) + '</th>' +
      '<th></th></tr></thead><tbody>' +
      rows.map(function (r) {
        var stt = r.listed
          ? '<span class="st-kw ' + sfStatusCls(r.it) + '">' + esc(sfStatusTxt(r.it)) + '</span>'
          : '<span class="st-kw err" title="' + esc(T('sf.notListedTip')) + '">' +
            esc(T('sf.notListed')) + '</span>';
        var act = r.listed
          ? '<button class="btn ghost danger sm sf-del" data-sub="' + esc(r.sub) +
            '" title="' + esc(T('sf.removeTip')) + '">✕</button>'
          : '<button class="btn ok sm sf-add" data-sub="' + esc(r.sub) +
            '" title="' + esc(T('sf.addTip')) + '">＋</button>';
        return '<tr><td class="kw-txt"><span class="kw-t">' + esc(r.sub) + '</span></td>' +
          '<td>' + stt + '</td>' +
          '<td class="num">' + (r.st.pooled || 0) + '</td>' +
          '<td class="num">' + (r.st.new || 0) + '</td>' +
          '<td class="num">' + (r.st.sent || 0) + '</td>' +
          '<td class="num">' + (r.st.delivered || 0) + '</td>' +
          '<td class="num">' + (r.st.rejected || 0) + '</td>' +
          '<td>' + act + '</td></tr>';
      }).join('') + '</tbody></table>' +
      (nNeeds ? '<div class="kwmgr-empty">' + esc(T('sf.needsPullNote', { n: nNeeds })) + '</div>' : '');
  }
  function renderSfResults(r) {
    var el = $('sfResults');
    if (!el) return;
    if (!r) { el.innerHTML = ''; return; }
    if (!r.ok) {
      el.innerHTML = '<div class="kwmgr-empty">' +
        esc(VibeLang.srv(r, T('common.error'))) + '</div>';
      return;
    }
    var items = r.items || [];
    if (!items.length) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('sf.noResult')) + '</div>';
      return;
    }
    var cur = {};
    var ce = state.curSub && state.sfCache[state.curSub.id];
    if (ce && ce.ok && ce.data) {
      (ce.data.subs || []).forEach(function (x) { cur[String(x.sub).toLowerCase()] = true; });
    }
    el.innerHTML = '<div class="kwmgr-empty">' +
      esc(T('sf.resultHead', { n: items.length, total: r.total })) + '</div>' +
      '<table class="kwmgr-table"><thead><tr>' +
      '<th>' + esc(T('sf.sub')) + '</th><th>' + esc(T('sf.desc')) + '</th>' +
      '<th>subs</th><th>' + esc(T('sf.volume')) + '</th>' +
      '<th>' + esc(T('sf.status')) + '</th><th></th></tr></thead><tbody>' +
      items.map(function (it) {
        var iscur = cur[String(it.sub).toLowerCase()];
        var vol = it.volume_measured
          ? String(it.posts_90d || 0)
          : '<span class="avg-neg" title="' + esc(T('sf.volUnmeasuredTip')) + '">?</span>';
        return '<tr><td class="kw-txt"><span class="kw-t">' + esc(it.sub) + '</span>' +
          (it.listed ? ' <span class="src-manual">' + esc(T('sf.listed')) + '</span>' : '') +
          '</td>' +
          '<td class="sf-desc">' + esc(String(it.description || '').slice(0, 120)) + '</td>' +
          '<td class="num">' + (it.subscribers || 0) + '</td>' +
          '<td class="num">' + vol + '</td>' +
          '<td>' + (it.stock === 'in_pool'
            ? '<span class="st-kw ok">' + esc(T('sf.inPool')) + '</span>'
            : '<span class="st-kw warn">' + esc(T('sf.needsPull')) + '</span>') + '</td>' +
          '<td>' + (iscur
            ? '<button class="btn ghost danger sm sf-del" data-sub="' + esc(it.sub) + '">✕</button>'
            : '<button class="btn ok sm sf-add" data-sub="' + esc(it.sub) + '">＋</button>') +
          '</td></tr>';
      }).join('') + '</tbody></table>';
  }
  async function sfSearch() {
    var q = $('sfQ');
    var el = $('sfResults');
    if (!el) return;
    var query = (q && q.value || '').trim();
    if (!query) { el.innerHTML = ''; return; }
    el.innerHTML = '<div class="kwmgr-empty">' + esc(T('common.loading')) + '</div>';
    var r = null;
    try {
      r = await call('vibe_catalog', { query: query, limit: 20, sort: 'subscribers' });
    } catch (e) { r = { ok: false, error: (e && e.message) || '' }; }
    renderSfResults(r);
  }
  // 一键加回 (2026-09-12 owner 定调): 把表底"未列入"的历史命中面一次性加回搜索面。
  // 一次调用 = 1 次 write (subs 数组批处理, 不逐个占限流窗)。
  // 加回后的取货结果由服务端 `queued_for_pull` 回传 —— 已在池内的 sub 即刻可搜,
  // 不在池内的进批量取货队列 (帖+评滚动拉), 一并告诉用户, 不用猜。
  async function sfAddStaleAll() {
    var s = state.curSub;
    var subs = (state.sfStale || []).slice();
    if (!s || !subs.length) return;
    var btn = $('sfAddStale');
    busy(btn, true);
    try {
      var r = await call('vibe_subscribe', {
        subscription_id: s.id, update_sublist: subs, sublist_mode: 'add' });
      if (r && r.ok) {
        var q = (r.queued_for_pull || []).length;
        toast(T('sf.addStaleOk', { n: subs.length, q: q }), 'ok');
        await loadSubFace(s.id, true);
        kwCacheDrop(s.id);              // 命中统计/历史可能随之变化
        renderSubFace();
        renderPendingPane();            // 搜索面变了 → 阻断原因可能也变
      } else {
        toast(VibeLang.srv(r, T('common.error')), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    } finally {
      busy(btn, false);
    }
  }
  async function sfModify(sub, mode) {
    var s = state.curSub;
    if (!s) return;
    try {
      var r = await call('vibe_subscribe', {
        subscription_id: s.id, update_sublist: [sub], sublist_mode: mode });
      if (r && r.ok) {
        toast(mode === 'add' ? T('sf.added', { sub: sub }) : T('sf.removed', { sub: sub }), 'ok');
        await loadSubFace(s.id, true);
        renderSubFace();
        if (mode === 'add') {
          var qq = ($('sfQ') && $('sfQ').value || '').trim() || sub;
          var rr = await call('vibe_catalog', { query: qq, limit: 20, sort: 'subscribers' });
          renderSfResults(rr);
        }
        renderPendingPane();   // 搜索面变了 → 阻断原因可能也变
      } else {
        toast(VibeLang.srv(r, T('common.error')), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    }
  }

  // ── 词表 / Sub 命中管理 (2026-09-08: tab 内容 — 无弹卡) ──
  // 2026-09-06 A: 词表缓存失效 (增删词/扩词后调用 — 下次渲染重拉)
  function kwCacheDrop(sid) {
    if (sid && state.kwCache) delete state.kwCache[sid];
  }

  var KW_CACHE_MS = 60000;   // 词表/命中/历史缓存新鲜期
  // 2026-09-19 (owner: app「词表 / Sub」显示不正确): 该缓存此前**只写不失效** ——
  // 命中即 return, 于是 agent 侧 (vibe_keyword_add / vibe_sub_list_update, 与 app
  // 同一把 key 的另一个客户端) 改了词/sub, 用户在本页切来切去永远看不到, 只能 F5。
  // 现在: 先画缓存 (零等待), 再按**新鲜度**决定是否后台重拉; 点 tab 是用户手势 →
  // force=true 无条件重拉 (与 sfCache 同口径)。
  async function renderKwMgr(force) {
    var s = state.curSub;
    if (!s) return;
    var sid = s.id;
    // 2026-09-11 §14: 搜索面与词表同 tab — 一并渲染 (各自有 60s 缓存)
    // 2026-09-12 owner 反馈重排: 搜索面(清单) 与 命中统计 合成**一张** sub 表 →
    // renderSubFace 现在同时吃两个缓存 (sfCache 清单 + kwCache.subs 统计)
    loadSubFace(sid, force).then(function () {
      if (state.curSub && state.curSub.id === sid) renderSubFace();
    });
    // 2026-09-06 A: 词表 tab 缓存命中即渲染 (零等待); 新鲜才跳过重拉
    var ce = state.kwCache && state.kwCache[sid];
    if (ce && ce.ok) {
      renderKwList(ce.kw);
      renderSubFace();
      renderKwHistory(ce.hist);
      if (!force && (Date.now() - (ce.at || 0) < KW_CACHE_MS)) return;
    }
    if (state.kwFetching[sid]) return;   // 同一订阅已有在途请求 → 不重复拉
    state.kwFetching[sid] = true;
    try {
      // 2026-09-24 (§3.44, owner: 少往返): 词表面原先**三次独立请求** (词表 + sub 命中 + 优化历史),
      //   每次都要跨境走一遍 (~1.5s/次)。现在合成**一次** vibe_bundle (只读批量读, key 归位);
      //   老服务端/失败 → 自动回落到原来三次调用 (行为一致, 不会空白)。
      var kwR = null, subR = null, histR = null;
      var _b = await call('vibe_bundle', { calls: [
        { name: 'vibe_keywords', key: 'kw', args: { subscription_id: sid, status: 'all' } },
        { name: 'vibe_subs', key: 'subs', args: { subscription_id: sid } },
        // 2026-09-12: 优化历史 — 按词变更 (kw_change_log) + 按次决策 (optimize_events)
        // 合并时间线 (app / skill agent / 营销自建 agent 同一读面)
        { name: 'vibe_keywords', key: 'hist', args: { subscription_id: sid, history: true, limit: 30 } },
      ] }).catch(function () { return null; });
      if (_b && _b.ok && _b.data) {
        kwR = _b.data.kw || null;
        subR = _b.data.subs || null;
        histR = _b.data.hist || null;
      }
      if (!kwR) {   // 回落: 三次单独调用 (与旧路径逐字一致)
        kwR = await call('vibe_keywords', { subscription_id: sid, status: 'all' })
          .catch(function () { return null; });
        subR = await call('vibe_subs', { subscription_id: sid })
          .catch(function () { return null; });
        histR = await call('vibe_keywords', { subscription_id: sid, history: true, limit: 30 })
          .catch(function () { return null; });
      }
      if (!state.curSub || state.curSub.id !== sid) return; // 订阅切换守卫
      if (kwR && kwR.ok) {
        state.kwCache[sid] = { kw: kwR, subs: subR, hist: histR, ok: true, at: Date.now() };
      }
      renderKwList(kwR);
      renderSubFace();
      renderKwHistory(histR);
    } finally {
      state.kwFetching[sid] = false;
    }
  }
  // 优化历史渲染 (2026-09-12): kind=opt 按次决策 / kind=kw 按词变更
  function renderKwHistory(r) {
    var el = $('kwmgrHist');
    if (!el) return;
    if (!r || !r.ok) {
      el.innerHTML = '<div class="kwmgr-empty">' + esc(T('kwmgr.histEmpty')) + '</div>';
      return;
    }
    var items = (r.data && r.data.items) || [];
    if (!items.length) {
      el.innerHTML = paneEmpty('◌', T('kwmgr.histEmpty'));
      return;
    }
    var actLbl = { add: T('kwmgr.actAdd'), revive: T('kwmgr.actRevive'),
      update: T('kwmgr.actUpdate'), remove: T('kwmgr.actRemove') };
    el.innerHTML = '<table class="kwmgr-table"><thead><tr>' +
      '<th>' + esc(T('kwmgr.histTime')) + '</th>' +
      '<th>' + esc(T('kwmgr.histKind')) + '</th>' +
      '<th>' + esc(T('kwmgr.histWhat')) + '</th>' +
      '<th>' + esc(T('kwmgr.histWhy')) + '</th>' +
      '</tr></thead><tbody>' + items.map(function (it) {
        var ts = String(it.ts || '').slice(5, 16).replace('T', ' ');
        var kind = it.kind === 'opt'
          ? '<span class="src-auto">' + esc(T('kwmgr.histOpt')) + '</span>'
          : '<span class="src-manual">' + esc(T('kwmgr.histKw')) + '</span>';
        var what, why;
        if (it.kind === 'opt') {
          what = '<b>' + esc(it.outcome || '') + '</b>' +
            (it.n_new_kw ? ' +' + it.n_new_kw : '') +
            (it.n_replaced ? ' <span class="avg-neg">−' + it.n_replaced + '</span>' : '');
          why = String(it.reason || '');
        } else {
          what = '<span class="kw-t">' + esc(it.kw || '') + '</span> ' +
            esc(actLbl[it.action] || it.action || '') +
            (it.source ? ' <span class="sub">' + esc(it.source) + '</span>' : '');
          why = String(it.note ||
                        (it.batch_id ? T('kwmgr.histBatch') + ' ' + it.batch_id : ''));
        }
        return '<tr><td class="num">' + esc(ts) + '</td><td>' + kind + '</td>' +
          '<td>' + what + '</td><td class="sub" title="' + esc(why) + '">' +
          esc(why.slice(0, 150)) + '</td></tr>';
      }).join('') + '</tbody></table>';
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
      // 2026-09-12 owner: 标题不再带 [product…] 前缀 —— 整个 tab 已按当前订阅隔离,
      // 重复产品描述"又长又乱又没必要"
      t.textContent = T('kwmgr.kwTitle') + ' (' + rows.length + ')';
    }
    if (!rows.length) {
      el.innerHTML = paneEmpty('◌', T('kwmgr.kwEmpty'));
      return;
    }
    var typLbl = { tail: kwTypeLabel('tail'), competitor: kwTypeLabel('competitor'),
      comment: kwTypeLabel('comment'), entity: kwTypeLabel('entity') };
    el.innerHTML = '<table class="kwmgr-table"><thead><tr>' +
      '<th>' + esc(T('kwmgr.kw')) + '</th><th>' + esc(T('kwmgr.type')) + '</th>' +
      '<th>' + esc(T('kwmgr.status')) + '</th><th>' + esc(T('kwmgr.source')) + '</th>' +
      '<th>query</th><th>hit</th><th>pooled</th><th>avg</th>' +
      '<th title="delivered">deliv</th><th title="invalid marks">inv</th><th></th>' +
      '</tr></thead><tbody>' + rows.map(function (k) {
        var st = k.status || 'active';
        var src = k.source === 'manual';
        // 2026-09-19: 已 removed 的词不再给 ✕ —— 点了只会得到"词已是 removed 状态",
        // 而用户看到的却是"删了还在表里"(owner 报的"显示不正确"之一)
        var canRemove = src && st !== 'removed';
        var avgTxt = (k.avg_score != null && k.avg_score !== 0)
          ? (k.avg_score < 0 ? '<span class="avg-neg">' + k.avg_score + '</span>' : k.avg_score)
          : '0';
        var smp = String(k.invalid_sample || '').replace(/\n/g, ' ').slice(0, 80);
        return '<tr data-kw="' + esc(k.kw) + '"' +
          (st === 'removed' ? ' class="kw-off"' : '') + '>' +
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
  function safeKw(kw) {
    return String(kw || '').trim();
  }
  // 服务端**数据字段**的中文化前缀 → 当前语言 (2026-09-12 owner「英文界面混杂了中文」)。
  // 背景: `lead_pool.reason` 由服务端写入中文 (约 9.4 万行):
  //   "候选（未预评分）· 信号: pain_point" / "评论线索 (词: my clients)"
  // → EN 界面直接渲染就是中英混杂。这里把**已知前缀**翻成当前语言 (ZH 时 T() 返回
  // 原文 → 不变), 尾部的信号名/token 原样保留。旧数据也能修, 不必改服务端。
  function reasonText(s) {
    var t = String(s || '');
    if (!/[\u4e00-\u9fff]/.test(t)) return t;
    // 注意: 必须**依次替换全部片段**, 不能匹配到前缀就 return ——
    // 首版就是 return 早了, 于是 "候选（未预评分）· 信号: pain_point" 只换了前缀,
    // "· 信号: " 仍留在 EN 界面 (白盒测试 _tools/verify_reason_text.py 抓到)。
    t = t.replace(/^候选（未预评分）/, T('lead.rCandidate'));
    t = t.replace(/^评论线索 \(词: /, T('lead.rCommentKw'));
    t = t.replace(/· 信号: /g, T('lead.rSignal'));
    return t;
  }
  // 词型标签 (2026-09-12 owner「中英文混杂」): 一处定义全站一致。
  // 修掉的三个不一致: ① 词表类型列 entity 硬编码 'entity'; ② 加词下拉写死
  // "tail (长尾需求)" 不随语言切换; ③ 线索卡片的三元链把 entity 落到 tail 分支
  // (标签是错的, 显示"长尾需求")。
  var KW_TYPE_KEYS = { tail: 'lead.kwTail', entity: 'lead.kwEntity',
                       competitor: 'lead.kwCompetitor', comment: 'lead.kwComment' };
  function kwTypeLabel(t) {
    return T(KW_TYPE_KEYS[t] || 'lead.kwTail');
  }
  async function removeKw(kw) {
    var s = state.curSub;
    if (!s || !kw) return;
    if (!(await confirmDialog({ title: T('kwmgr.delConfirm'), body: '「' + kw + '」',
                                danger: true }))) return;
    try {
      // 2026-09-12: 带 note 标"app UI 手动" —— kw_change_log 里 via 只是工具名,
      // app 与 agent 用的是同一个 api_key → 不带标签就分不清是谁改的
      var r = await call('vibe_keyword_edit',
                         { subscription_id: s.id, action: 'remove',
                           items: [{ kw: kw }], note: 'app UI' });
      if (r && r.ok) {
        toast(T('kwmgr.delOk'), 'ok');
        kwCacheDrop(s.id); // 变更 → 缓存失效
        renderKwMgr(true);
      } else {
        toast(VibeLang.srv(r, T('kwmgr.delFail')), 'err');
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
      // 2026-09-12: 同上 — 标"app UI 手动", 与 agent 的词变更可区分
      var r = await call('vibe_keyword_edit',
                         { subscription_id: s.id, action: 'add',
                           items: [{ kw: kw, kw_type: typ }], note: 'app UI' });
      if (r && r.ok) {
        inp.value = '';
        toast(T('kwmgr.addOk') + '「' + kw + '」', 'ok');
        kwCacheDrop(s.id); // 变更 → 缓存失效
        renderKwMgr(true);
      } else {
        toast(VibeLang.srv(r, T('common.error')), 'err');
      }
    } catch (e) {
      toast((e && e.message) || T('common.error'), 'err');
    } finally {
      busy(btn, false);
    }
  }

  function backToSubs() {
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
          bumpHealthProgress(active, i + 1, list);
          next(i + 1);
        })
        .catch(function () {
          results.push({ sub: active[i], h: null, err: true });
          bumpHealthProgress(active, i + 1, list);
          next(i + 1);
        });
    })(0);
  }
  // 2026-09-2x (owner 审计发现): 健康页是**串行**逐订阅查 (2 个订阅约 5s, 20 个就是 ~50s),
  //   而加载期只有一行"加载中…" —— 用户会以为卡死。这里给出进度 (第 i/n 个)。
  function bumpHealthProgress(active, done, list) {
    if (!list || done >= active.length) return;
    var line = '<div class="empty"><b>' +
      esc(T('health.loadingN', { i: done, n: active.length })) + '</b></div>';
    list.innerHTML = line + skRows(1);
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
        if (sid) openAccountView(sid);   // 2026-09-25: 恢复的也是**交付视图**, 不是旧工作台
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
    // 2026-09-11: 待评分 (sent) — 领取即计费且 7 天不判就过期, 剩余天数必须可见
    var st0 = sub.stats || {};
    var nSent = st0.sent != null ? st0.sent : 0;
    var days = pendOldestDays(sub.id);
    var pendTxt = String(nSent);
    var pendWarn = '';
    if (days > 0) {
      var left = Math.max(0, Math.ceil(PEND_EXPIRE_DAYS - days));
      pendTxt = nSent + ' · ' + left + 'd';
      if (left <= 2) pendWarn = ' warn';
    }
    return '<div class="health-card" data-sid="' + sub.id + '" role="button" tabindex="0">' +
      '<div class="hc-prod"><div class="p">' + esc(sub.product) + '</div>' +
      '<div class="m"><span class="st ' + st + '">' + esc(stTxt) + '</span>' +
      ' · id ' + sub.id + ' · ' + quotaTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.line')) + '</div><div class="num">' + lineTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.pooled')) + '</div><div class="num">' + poolTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.stock')) + '</div><div class="num">' + stockTxt + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.pending')) + '</div><div class="num' + pendWarn + '">' + esc(pendTxt) + '</div></div>' +
      '<div class="hc-cell"><div class="lbl">' + esc(T('health.lastOpt')) + '</div><div class="num u-font-size-12px">' + esc(lastTxt) + '</div></div>' +
      '<div><span class="hb ' + badge.cls + '">' + esc(badge.txt) + '</span></div>' +
      '</div>';
  }

  // 工作台 tab (2026-09-11 五 tab 平级: pending/related/recycle/kw/sd)
  var wbTab = 'pending';
  var WB_TABS = ['pending', 'related', 'recycle', 'kw', 'sd', 'warmup'];
  var WB_PANES = {
    pending: 'pending-pane', related: 'related-pane', recycle: 'recycle-pane',
    kw: 'kw-pane', sd: 'sd-pane', warmup: 'warmup-pane',
  };
  var WB_TAB_BTN = {
    pending: 'wbTabPending', related: 'wbTabRelated', recycle: 'wbTabRecycle',
    kw: 'wbTabKw', sd: 'wbTabSd', warmup: 'wbTabWarmup',
  };
  // 2026-09-24 (owner: "把养号真正的和订阅功能归一化, 将养号作为一个订阅"):
  //   ① 养号订阅 (track_type='warmup') 打开后**只显示养号面板** (它没有线索/词表/供需);
  //   ② **产品订阅里不再有「养号」tab** (owner 实测: "产品订阅中的 Warm-up tab 还残留着") ——
  //      养号已经是一条独立订阅 (左侧栏 / 默认开), 入口只能有一个, 否则用户以为它属于这个产品。
  var WB_TABS_PRODUCT = WB_TABS.filter(function (t) { return t !== 'warmup'; });
  function wbTabsFor(sub) {
    return (sub && sub.track_type === 'warmup') ? ['warmup'] : WB_TABS_PRODUCT;
  }
  function applyWbTabVisibility() {
    var vis = wbTabsFor(state.curSub);
    WB_TABS.forEach(function (t) {
      var btn = $(WB_TAB_BTN[t]);
      if (btn) btn.style.display = (vis.indexOf(t) === -1 ? 'none' : '');
    });
    if (vis.indexOf(wbTab) === -1) setWbTab(vis[0]);
  }
  function setWbTab(tab) {
    var vis = wbTabsFor(state.curSub);
    var on = vis.indexOf(tab) !== -1 ? tab : vis[0];
    wbTab = on;
    WB_TABS.forEach(function (t) {
      var btn = $(WB_TAB_BTN[t]);
      if (btn) {
        btn.classList.toggle('on', t === on);
        btn.setAttribute('aria-selected', t === on ? 'true' : 'false');
      }
      var pane = $(WB_PANES[t]);
      if (pane) pane.classList.toggle('on', t === on);
    });
    // 2026-09-19: 点 tab = 用户手势 → 允许强制重拉 (见 renderKwMgr 的缓存说明)
    rerenderWbPane(true);
    // 2026-09-2x: 待评分 tab 是**唯一**会自动对账的面 (agent 可能同时在判同一批)
    if (on === 'pending') startPendTimer(); else stopPendTimer();
  }
  // 当前 tab 重渲 (语言切换/订阅切换/数据变更后统一入口; force=用户主动要最新)
  function rerenderWbPane(force) {
    if (wbTab === 'pending') renderPendingPane();
    else if (wbTab === 'related') renderRelatedPane();
    else if (wbTab === 'recycle') renderRecyclePane();
    else if (wbTab === 'kw') renderKwPane(force);
    else if (wbTab === 'sd') renderSdPane();
    else if (wbTab === 'warmup') renderWarmupPane(force);
  }
  // 词表/Sub tab 内容 (2026-09-08: 从弹卡改 tab — 无重拉缓存: 每次激活刷新成本低,
  // 但列表数据变化少 → 仅激活时拉一次, 保留上次结果)
  function renderKwPane(force) {
    renderKwMgr(force);
  }
  // 供需 tab 内容
  function renderSdPane() {
    sdFillForm();
    var t3 = $('sdPaneTitle');
    if (t3) t3.textContent = '[' + String((state.curSub && state.curSub.product) || '').slice(0, 24) + '…] supply / demand — judgement scope';
    // 2026-09-06 C: 供需 tab 顶部常驻完整产品描述 (截断后的唯一工作台内入口)
    var pt = $('sdProdTxt');
    if (pt) pt.textContent = (state.curSub && state.curSub.product) || '';
    // 2026-09-2x (owner: 理顺 agent<->app 协作): 四段全空 = **判定口径缺失**, 必须说清楚
    //   (原来只有四个空白框 —— 人不知道这是什么/为什么重要/谁来补; 后台去 LLM 后
    //    sd_json 不再自动生成, 只能人填或 agent 调 vibe_sd_update 回传)。
    var sd = sdCurrent();
    var empty = !['supply_side', 'demand_side', 'core_friction', 'demand_pain']
      .some(function (k) { return String(sd[k] || '').trim(); });
    var box = $('sdEmpty');
    if (box) box.hidden = !empty;
    var st = $('sdStatus');
    if (st) st.textContent = empty ? '' : T('sd.hasScope');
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
  // 2026-09-12: key 升到 wbc2 —— 旧键里存着"用 lead_pool.id 当交付行 id"的行,
  //   不清掉的话即使刷新也还在 (刷新只重放缓存, 不重拉) → 弹窗正文继续空。
  var WBC_KEY_PREFIX = 'vibedollar_wbc2_';
  // 2026-09-25 (owner): **工作台跨刷新缓存退场** —— 写不再落盘, 读不再采用 (老残留一次性清掉)。
  //   它与仪表盘缓存同源: F5 后重放的是**上次会话的行** (含已判过/已被 agent 收走的条目),
  //   "刷新了还是旧数据"就出在这里。管理面板已退场, 没有任何读取方还需要它。
  function wbPersist() {
    try { if (state.apiKey) sessionStorage.removeItem(WBC_KEY_PREFIX + state.apiKey); }
    catch (e) { /* ignore */ }
  }
  function wbRestore() {
    try { if (state.apiKey) sessionStorage.removeItem(WBC_KEY_PREFIX + state.apiKey); }
    catch (e) { /* ignore */ }
  }

  // 手动刷新: 强制重拉当前订阅两列表 (缓存覆盖) + 重刷待评分清单
  function refreshCurrentSub() {
    var s = state.curSub;
    if (!s) return;
    loadDelivered(s.id);
    loadRejected(s.id);
    pendRefresh();
  }

  function updateWbTabCounts() {
    var nr = $('wbTabRelatedN'), nc = $('wbTabRecycleN'), np = $('wbTabPendingN');
    var nw = $('wbTabWarmupN');
    if (nw) {
      // 防脚本/缓存不一致: WU_STATE 未就绪时不要抛 (否则整个 init 链会断)
      var wp = (typeof WU_STATE !== 'undefined' && WU_STATE && WU_STATE.plan &&
                WU_STATE.plan.progress) || {};
      nw.textContent = wp.today != null ? wp.today : 0;   // 养号 tab 徽章 = 今天养了几条
    }
    // 徽章取后端权威库存 (curStats — list_subs stats; 判定提交后即时更新;
    // 列表拉取成功后按返回 total 校正 — §2.3)
    var st0 = state.curStats || (state.curSub && state.curSub.stats) || {};
    var nDel = st0.delivered != null ? st0.delivered : state.deliveredHist.length;
    var nRej = st0.rejected != null ? st0.rejected : state.recycled.length;
    // 待评分 = 后端 sent (已领取未判定; 含 agent 领的) — 与本地草稿数可能不同
    var nPend = st0.sent != null ? st0.sent : 0;
    if (nr) nr.textContent = nDel;
    if (nc) nc.textContent = nRej;
    if (np) np.textContent = nPend;
  }

  // ═══════════════════════════════════════════════════════
  // 待评分 · 人工判定 (2026-09-11 — app 端定位: 数据 UI + 人工调整)
  //
  // 架构: app 端**不再**跑 LLM / 不再自动编排。候选由服务端持续积累,
  // 判定者有两种, 走**同一套契约与同一把服务端闸门**:
  //   agent(LLM):  vibe_leads → 自己的判据评分 → vibe_score
  //   人(app):     vibe_leads → 看正文点相关/无关 → vibe_score
  // 跨端协同 (服务端已强制, 见 docs/app-data-ui-refactor-design-20260911.md §4):
  //   ① 原子领取 (new→sent RETURNING) → 两端不可能各领一次
  //   ② 未评分闸门 PENDING_LOCK=50 → 一端囤积, 另一端被锁时**拿回 pending 清单**
  //   ③ 评分只受理 sent, 已评分 → "不可重复评分" → 不可能各评一次
  //   ④ 领取即计费 + 7 天不评 → expired (不回池) → 领取前必须告知代价与期限
  // 人工分值带: relevant=60 / irrelevant=1 (scoring_feedback 无 source 字段,
  // 用分带区分人评与 LLM 评分; 分数会写回 lead_pool → 进词表 avg_score 质量信号)
  // ═══════════════════════════════════════════════════════
  var PEND_KEY_PREFIX = 'vibedollar_pend_';
  var PEND_EXPIRE_DAYS = 7;    // 与后端 pipeline/word_optimizer.py SENT_EXPIRE_DAYS 对齐
  var PEND_SCORE_REL = 60;     // 人判"相关"
  var PEND_SCORE_IRR = 1;      // 人判"无关"
  var PEND_BODY_KEEP = 20000;  // 本地留存正文上限 (判定够用 + 防 sessionStorage 撑爆)
  // 卡片内联正文预览长度 (owner 2026-09-12): 卡片只给一眼, **全文去抽屉看**
  // (点卡片 → openPendDetail) → 卡片不用滚动窗口, 列表更清爽。
  // 调长短只改这一个数 (与服务端列表预览 220 口径接近)。
  var PEND_BODY_PREVIEW = 240;
  var PEND_CLAIM_N = 5;        // 单次手动领取条数 (§13.5: 小批量, 防"领了不判"拖住 agent)

  function pendKey() { return PEND_KEY_PREFIX + (state.apiKey || ''); }
  function pendAll() {
    if (!state.pending) state.pending = {};
    return state.pending;
  }
  function pendEntry(sid) {
    var all = pendAll();
    if (!all[sid]) all[sid] = { leads: [], marks: {}, at: 0 };
    return all[sid];
  }
  // 2026-09-25 (owner): **待评分本地清单缓存退场** —— 判定面板已退场, 这份"本标签页草稿"没有
  //   读取方了; 更要紧的是它曾让人看到**上一轮**领的条目 (服务端已删的还在本地列表里)。
  function pendPersist() {
    try { if (state.apiKey) sessionStorage.removeItem(pendKey()); } catch (e) { /* ignore */ }
  }
  function pendRestore(sid) {
    try { if (state.apiKey) sessionStorage.removeItem(pendKey()); } catch (e) { /* ignore */ }
    if (sid && !pendAll()[sid]) pendEntry(sid);
  }
  function pendCount(sid) { return (pendEntry(sid).leads || []).length; }

  // ── 2026-09-12 P2: 勾选批量判定 (09-03 §6 定稿「单条独立评 + 勾选多条批量评」在此补齐) ──
  // 勾选是**纯客户端操作态** (不发请求、不计费): 勾一批 → 点「批量相关/无关」→ 落成标记
  // → 底部「提交 N 条判定」统一回传 (vibe_score 本就收数组)。会话内保存, 判完即清。
  var pendSel = {};
  function pendSelMap(sid) { if (!pendSel[sid]) pendSel[sid] = {}; return pendSel[sid]; }
  function pendSelCount(sid) { return Object.keys(pendSelMap(sid)).length; }
  function pendSelSet(sid, id, on) {
    var m = pendSelMap(sid);
    if (on) m[id] = true; else delete m[id];
  }
  function pendSelClear(sid) { pendSel[sid] = {}; }
  // 只保留仍在本列表里的勾选 (判完/过期的条目不该继续计数)
  function pendSelPrune(sid, leads) {
    var live = {};
    (leads || []).forEach(function (l) { live[l.id] = true; });
    var m = pendSelMap(sid), dropped = 0;
    Object.keys(m).forEach(function (k) { if (!live[k]) { delete m[k]; dropped++; } });
    return dropped;
  }

  // 合并新领取的一批到本地清单 (按 id 去重); claimed=true 时打客户端领取时间戳
  function pendMerge(sid, leads, claimed) {
    var ent = pendEntry(sid);
    var have = {};
    ent.leads.forEach(function (l) { have[l.id] = true; });
    var added = 0;
    var refreshed = 0;
    (leads || []).forEach(function (l) {
      if (!l || l.id == null) return;
      // 2026-09-12: 已在本地但服务端这次给了更长的正文 → 补上。
      // 为什么需要: 本地草稿有 PEND_BODY_KEEP=20000 上限, F5 恢复后再 peek 一次
      // 时若直接跳过重复 id, 抽屉里就永远只有截断版正文。
      if (have[l.id]) {
        var ex = null;
        ent.leads.forEach(function (x) { if (x.id === l.id) ex = x; });
        if (ex && String(l.body || '').length > String(ex.body || '').length) {
          ex.body = l.body || '';
          refreshed++;
        }
        return;
      }
      // 服务端拉回的条目 (claimed=false) 用 sent_at 当领取时间 —
      // 「7 天不评就过期」的倒计时照常显示 (agent 领的条目有 7 天期限)。
      var t0 = 0;
      if (!claimed && l.sent_at) {
        var p = Date.parse(String(l.sent_at).replace(' ', 'T'));
        if (!isNaN(p)) t0 = p;
      }
      var row = {
        id: l.id, title: l.title || '', url: l.url || '',
        body: l.body || '', subreddit: l.subreddit || '',
        kw: l.kw || '', kw_type: l.kw_type || 'tail',
        found_at: l.found_at || '', claimedAt: claimed ? Date.now() : t0,
      };
      ent.leads.push(row);
      have[l.id] = true;
      added++;
    });
    if (added || refreshed) {
      ent.at = Date.now();
      pendPersist();
    }
    return added;
  }

  // 服务端清单里没有的本地条目 = **已经被判定过** (agent 判的 / 人判的 / 24h 未判定被
  // 释放回池) → 必须从待评分里删掉, 否则人看到的卡片会比服务端真实待判数多得多。
  // 竞态保护: 刚领取的条目 (claimedAt 在宽限窗内) 先留着 —— peek 的响应可能先于
  // 本地那次领取落地, 此时服务端清单里还没有它, 删了就等于把刚领的货弄丢。
  var PEND_PRUNE_GRACE_MS = 60000;
  function pendPruneToServer(sid, ids) {
    var ent = pendEntry(sid);
    var leads = ent.leads || [];
    var now = Date.now();
    var alive = {};
    var kept = leads.filter(function (l) {
      if (!l || l.id == null) return false;
      if (ids[l.id]) { alive[l.id] = true; return true; }
      if (l.claimedAt && now - l.claimedAt < PEND_PRUNE_GRACE_MS) { alive[l.id] = true; return true; }
      return false;
    });
    var dropped = leads.length - kept.length;
    if (!dropped) return 0;
    ent.leads = kept;
    // 删掉的条目: 勾选与"拟判定"标记一并清掉 —— 否则"已选 N"与卡片数对不上
    var marks = ent.marks || {};
    Object.keys(marks).forEach(function (k) { if (!alive[Number(k)]) delete marks[k]; });
    var sel = pendSelMap(sid);
    Object.keys(sel).forEach(function (k) { if (!alive[Number(k)]) delete sel[k]; });
    ent.at = Date.now();
    pendPersist();
    return dropped;
  }

  // 2026-09-12 (待评分"昨天领的帖子不显示"修复): 向服务端要一次**共享待评分队列**。
  // peek=true 是纯只读通道 (后端: 不领取/不计费/不改归属/不动 last_active_at) ——
  // 所以"打开订阅 / 刷新库存"可以放心调它, 而「领取一批」仍是唯一计费动作。
  // 修的是什么: 本地清单只是**本标签页草稿** (sessionStorage), 换标签/换设备就丢;
  // 而 agent 领的条目本地根本没有 → 徽标显示"待评分 N"、列表却是空的。
  var pendSrvLoading = {};

  // ── 待评分清单的对账时点 (2026-09-25 owner: "app 端不轮询了, 纯手动吧") ───────
  // 原来是"在待评分 tab 上每 20s 静默对一次账" —— 已删 (轮询 = 慢 + 拿旧快照盖新状态)。
  // 保留的是一**次性**对账 (不是定时器): 打开订阅 / 点 [刷新] / 切回页面那一下
  // (见 visibilitychange) —— agent 可能在你离开这段时间判掉了卡片, 人对账一次就够。
  var POLL_PEND_MS = 20000;   // 已废弃: 仅为兼容老 bundle 混跑保留
  var pendTimer = null;
  function startPendTimer() { stopPendTimer(); }   // 名字保留 = 调用点不动; 语义 = 不轮询
  function stopPendTimer() {
    if (pendTimer) { clearInterval(pendTimer); pendTimer = null; }
  }

  function pendFetchServer(sid, silent) {
    if (!sid || pendSrvLoading[sid]) return Promise.resolve(0);
    pendSrvLoading[sid] = true;
    return call('vibe_leads', {
      subscription_id: sid, limit: 100, source: 'web', peek: true,
    }).then(function (r) {
      pendSrvLoading[sid] = false;
      if (!r || !r.ok) return 0;                  // 失败静默 (页面照旧, 不误报)
      var d = r.data || {};
      var pend = d.pending || [];
      var total = Number(d.pending_count);
      if (!isFinite(total)) total = pend.length;   // 老服务端没有这个字段 → 至少按返回值
      // 2026-09-2x (owner 实测 sub 400): 服务端清单是"还在待判定"的**唯一真源** ——
      // 本地草稿只增不减 (只被"我提交了判定"删过), agent 在别处判完的条目它一无所知。
      // 所以这里做**双向对账**: 服务端有的补进来, 服务端没有的删掉。
      // 只有服务端**给全**时才敢删: peek 有 web_pending_cap 上限 (100),
      // pending_count > 返回条数 ⇒ 清单被截断, 删了会误杀没返回的条目。
      var complete = pend.length >= total;
      var ids = {};
      for (var pi = 0; pi < pend.length; pi++) {
        if (pend[pi] && pend[pi].id != null) ids[pend[pi].id] = true;
      }
      var dropped = complete ? pendPruneToServer(sid, ids) : 0;
      var added = pend.length ? pendMerge(sid, pend, false) : 0;
      if (state.curSub && state.curSub.id === sid) {
        // 徽标/标题原先只认 list_subs 的 stats.sent —— 那是**另一次调用**的快照,
        // 与本次 peek 的 pending_count 可能不一致 (谁后到谁赢) → 会出现"徽章 5 / 列表 0"
        // 这种自相矛盾。peek 这一份是同一把谓词的**实时值**, 直接用它校正。
        if (state.curStats) state.curStats.sent = total;
        if (state.curSub.stats) state.curSub.stats.sent = total;
        updateWbTabCounts();
        if (dropped || added) renderPendingPane();
        if (dropped) {
          // 2026-09-2x: **静默轮询也要说** —— 卡片凭空消失比"被判定"更难理解
          // (手动刷新走面板内提示, 自动轮询走 toast)。
          if (silent) notify(T('pend.pruned', { n: dropped }), 'warn');
          else pendMsg(T('pend.pruned', { n: dropped }), false);
        } else if (!silent && added) {
          pendMsg(T('pend.lockedMsg', { n: total }), false);
        }
      }
      return added - dropped;
    }, function () { pendSrvLoading[sid] = false; return 0; });
  }
  function pendRemove(sid, ids) {
    var ent = pendEntry(sid);
    var drop = {};
    (ids || []).forEach(function (id) { drop[id] = true; });
    ent.leads = ent.leads.filter(function (l) { return !drop[l.id]; });
    Object.keys(ent.marks || {}).forEach(function (k) {
      if (drop[Number(k)]) delete ent.marks[k];
    });
    ent.at = Date.now();
    pendPersist();
  }
  function pendMark(id, verdict) {
    var s = state.curSub;
    if (!s) return;
    var ent = pendEntry(s.id);
    if (!ent.marks) ent.marks = {};
    var prev = ent.marks[id] || {};
    ent.marks[id] = { verdict: verdict, reason: prev.reason || '' };
    pendPersist();
    renderPendingPane();
  }
  function pendClearMark(id) {
    var s = state.curSub;
    if (!s) return;
    var ent = pendEntry(s.id);
    if (ent.marks) delete ent.marks[id];
    pendPersist();
    renderPendingPane();
  }
  function pendMarkedCount(sid) {
    var ent = pendEntry(sid);
    return (ent.leads || []).filter(function (l) { return (ent.marks || {})[l.id]; }).length;
  }
  // 最老一条本地领取距今的天数 (领取即计费 → 7 天不评就过期, 必须让人看见)
  function pendOldestDays(sid) {
    var ent = pendEntry(sid);
    var oldest = 0;
    (ent.leads || []).forEach(function (l) {
      if (!l.claimedAt) return;
      var d = (Date.now() - l.claimedAt) / 86400000;
      if (d > oldest) oldest = d;
    });
    return oldest;
  }

  function pendMsg(text, isErr) {
    var el = $('pend-msg');
    if (!el) { if (text) toast(text, isErr ? 'err' : 'ok'); return; }
    el.textContent = text || '';
    el.className = 'msg' + (isErr ? ' err' : ' ok');
  }

  // 阻断原因 (§14.3): "为什么现在没有候选" —— 服务端已返回原因, app 以前没展示。
  // 依据搜索面是否为空 + 词表是否有 active 词 (两者缓存已在, 不额外发请求)。
  function blockReason(sid) {
    var sf = state.sfCache[sid];
    if (sf && sf.ok && sf.data && !((sf.data.subs || []).length)) return T('sf.blockNoFace');
    var kwR = (state.kwLite && state.kwLite[sid]) ||
      (state.kwCache[sid] && state.kwCache[sid].ok ? state.kwCache[sid].kw : null);
    if (kwR && kwR.ok) {
      var rows = (kwR.data && kwR.data.keywords) || [];
      var act = rows.filter(function (x) { return (x.status || 'active') === 'active'; }).length;
      if (!act) return T('sf.blockNoKw');
    }
    return '';
  }
  // 待评分空态需要"为什么没货"的解释 → 这时才拉搜索面 (1 次调用, 60s 缓存)。
  // 有货要判时不拉 —— 服务端读/写额度都有限 (write 桶 free 15/60s, 2026-09-2x ×3),
  // 打开订阅的调用越少越好。
  function warmPaneCaches(sid) {
    if (state.sfLoading && state.sfLoading[sid]) return;
    var ce = state.sfCache[sid];
    if (ce && ce.ok && (Date.now() - ce.at < 60000)) return;
    if (!state.sfLoading) state.sfLoading = {};
    state.sfLoading[sid] = true;
    loadSubFace(sid).then(function () {
      if (state.sfLoading) state.sfLoading[sid] = false;
      if (state.curSub && state.curSub.id === sid) { renderSubFace(); renderPendingPane(); }
    }).catch(function () {
      if (state.sfLoading) state.sfLoading[sid] = false;
    });
  }

  function pendRowHtml(l, mark, sel) {
    var v = mark && mark.verdict;
    var body = String(l.body || '');
    var short = body.length > PEND_BODY_PREVIEW
      ? body.slice(0, PEND_BODY_PREVIEW) + ' …' : body;
    // 统一卡片解剖 (2026-09-12): 头部 chips → 标题(2 行截断) → 正文预览(3 行截断)
    //   → 动作行 .card-acts (左=判定, 右=导航)。判定按钮用中性 .act, 选中才用主色,
    //   **不用绿/红** —— 相关/无关是"选择"不是"成功/失败", 红绿只留给破坏性动作与结果徽标。
    return '<div class="pend-row' + (v ? ' marked' : '') + (sel ? ' sel' : '') + '">' +
      '<div class="pend-row-hd">' +
      '<label class="pend-selwrap" title="' + esc(T('pend.select')) + '">' +
      '<input type="checkbox" class="pend-sel" data-pend-sel="' + l.id + '"' +
      (sel ? ' checked' : '') + '></label>' +
      '<span class="t-mono pend-src">' + esc(l.subreddit || '?') + '</span>' +
      (l.kw ? '<span class="t-mono pend-kw">' + esc(l.kw) + '</span>' : '') +
      '<span class="t-mono pend-kwt">' + esc(l.kw_type || 'tail') + '</span>' +
      '</div>' +
      '<div class="pend-title" title="' + esc(l.title || '') + '">' +
      esc(l.title || '(untitled)') + '</div>' +
      (short ? '<div class="pend-body">' + esc(short) + '</div>' : '') +
      '<div class="card-acts">' +
      '<button class="act' + (v === 'relevant' ? ' on' : '') +
      '" data-pend-judge="relevant" data-pid="' + l.id + '">' + esc(T('pend.rel')) + '</button>' +
      '<button class="act' + (v === 'irrelevant' ? ' on' : '') +
      '" data-pend-judge="irrelevant" data-pid="' + l.id + '">' + esc(T('pend.irr')) + '</button>' +
      '<input type="text" class="pend-reason" data-pend-reason="' + l.id +
      '" placeholder="' + esc(T('pend.reasonPh')) + '" value="' +
      esc((mark && mark.reason) || '') + '">' +
      (v ? '<button class="act quiet" data-pend-clear="' + l.id + '">' +
        esc(T('pend.clear')) + '</button>' : '') +
      '<span class="nav">' +
      '<button class="act quiet" data-pend-detail="' + l.id + '">' + esc(T('lead.detail')) + '</button>' +
      (l.url ? '<a class="act quiet" href="' + esc(normUrl(l.url)) +
        '" target="_blank" rel="noopener noreferrer">' + esc(T('pend.open')) + '</a>' : '') +
      '</span>' +
      '</div>' +
      '</div>';
  }

  function renderPendingPane() {
    var pane = $('pending-pane');
    if (!pane) return;
    var s = state.curSub;
    if (!s) { pane.innerHTML = ''; return; }
    var ent = pendEntry(s.id);
    var leads = ent.leads || [];
    var marks = ent.marks || {};
    pendSelPrune(s.id, leads);          // 判完/过期的条目不再计入勾选
    var marked = pendMarkedCount(s.id);
    var st0 = state.curStats || {};
    var srvSent = st0.sent != null ? st0.sent : 0;
    var days = pendOldestDays(s.id);
    var left = Math.max(0, Math.ceil(PEND_EXPIRE_DAYS - days));
    var html = '';

    // 头部: 定位说明 + 操作 (领取 = 计费动作, 需二次确认)
    html += '<div class="pend-hd pane-hd">' +
      '<div class="pend-hd-l">' +
      '<b>' + esc(T('pend.title')) + '</b>' +
      '<div class="pend-sub">' + esc(T('pend.sub')) + '</div>' +
      '</div>' +
      '<span class="row u-margin-0">' +
      '<button class="btn sm" id="pend-refresh">' + esc(T('pend.refresh')) + '</button>' +
      '<button class="btn ok sm" id="pend-claim">' + esc(T('pend.claim')) + '</button>' +
      '</span>' +
      '</div>';
    html += '<div class="pend-stats t-mono">' +
      '<span>' + esc(T('pend.srvSent', { n: srvSent })) + '</span>' +
      '<span>' + esc(T('pend.localN', { n: leads.length })) + '</span>' +
      (leads.length
        ? '<span class="pend-exp' + (left <= 2 ? ' warn' : '') + '">' +
          esc(T('pend.expire', { d: left })) + '</span>'
        : '') +
      '</div>';
    html += '<div class="msg" id="pend-msg"></div>';

    if (!leads.length) {
      // 2026-09-12 P2: 正在向服务端要 pending (peek) 时给骨架屏, 不显示"空"
      if (pendSrvLoading[s.id]) {
        html += skRows(2);
        pane.innerHTML = html;
        updateWbTabCounts();
        return;
      }
      var why = blockReason(s.id);
      // 没有解释时才去取搜索面 (1 次调用, 见 warmPaneCaches)
      if (!why && !(state.sfCache[s.id] && state.sfCache[s.id].ok)) warmPaneCaches(s.id);
      html += '<div class="empty"><div class="empty-ico">＋</div>' +
        '<b>' + esc(T('pend.emptyT')) + '</b>' +
        '<div class="u-font-size-20bd8c">' + esc(T('pend.emptyB')) + '</div>' +
        (why ? '<div class="pend-why">⚠ ' + esc(why) + '</div>' : '') +
        '</div>';
    } else {
      // 2026-09-12 P2: 批量工具条 (勾选 → 批量落标记 → 底部统一提交)
      var selN = pendSelCount(s.id);
      html += '<div class="card-acts pend-tools">' +
        '<button class="act quiet" data-pend-selall="1">' + esc(T('pend.selectAll')) + '</button>' +
        (selN ? '<button class="act quiet" data-pend-selnone="1">' + esc(T('pend.selectNone')) + '</button>' : '') +
        '<span class="t-mono t-muted">' + esc(T('pend.selectedN', { n: selN })) + '</span>' +
        '<span class="nav">' +
        '<button class="act' + (selN ? '' : ' disabled') + '" data-pend-batch="relevant"' +
        (selN ? '' : ' disabled') + '>' + esc(T('pend.rel')) + '</button>' +
        '<button class="act' + (selN ? '' : ' disabled') + '" data-pend-batch="irrelevant"' +
        (selN ? '' : ' disabled') + '>' + esc(T('pend.irr')) + '</button>' +
        '</span>' +
        '</div>';
      html += '<div class="pend-list">';
      leads.forEach(function (l) { html += pendRowHtml(l, marks[l.id], !!pendSelMap(s.id)[l.id]); });
      html += '</div>';
      html += '<div class="pend-foot">' +
        '<button class="btn ok" id="pend-submit"' + (marked ? '' : ' disabled') + '>' +
        esc(T('pend.submit', { n: marked })) + '</button>' +
        '<span class="hint">' + esc(T('pend.footHint')) + '</span>' +
        '</div>';
    }
    pane.innerHTML = html;
    updateWbTabCounts();
  }

  // 2026-09-12: 待评分卡片的详情 — 复用**既有抽屉**(与「相关线索」「回收」同一交互与同一组件)。
  //   正文已在本地: peek 拉回的是完整 body(≤40k), 本地草稿也按更长优先补过 → 无需额外请求;
  //   真拿不到正文时 (老行/池已清理) 显式显示"（无正文）", 不伪装。
  function openPendDetail(id) {
    var s = state.curSub;
    if (!s) return;
    var ent = pendEntry(s.id);
    var lead = null;
    (ent.leads || []).forEach(function (x) { if (Number(x.id) === Number(id)) lead = x; });
    if (!lead) return;
    var kwType = lead.kw_type || 'tail';
    var kwLbl = kwTypeLabel(kwType);
    var mark = (ent.marks || {})[lead.id];
    $('dTitle').textContent = lead.title || '(untitled)';
    $('dBody').innerHTML =
      '<div class="u-display-1127fb">' +
      '<span class="tag sub">' + subLabel(lead.subreddit) + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      '<span class="tag sub">' + esc(T('wb.tabPending')) + '</span>' +
      (lead.kw ? '<span class="tag sub">' + esc(T('kwmgr.kw')) + ': ' + esc(lead.kw) + '</span>' : '') +
      (lead.found_at ? '<span class="tag sub">' + esc(fmt(lead.found_at)) + '</span>' : '') +
      (mark && mark.verdict ? '<span class="tag sub">' + esc(mark.verdict === 'relevant' ? T('pend.rel') : T('pend.irr')) + '</span>' : '') +
      '</div>' +
      (lead.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(lead.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(lead.url)) + '</a></div>' : '') +
      (lead.reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body u-color-bde9ca">' + esc(reasonText(lead.reason)) + '</pre>' : '') +
      '<div class="fld">' + esc(T('lead.body')) + '</div><pre class="body">' +
      (lead.body ? esc(lead.body) : esc(T('lead.noBody'))) + '</pre>';
    openDrawer();
  }

  // 事件委托 (面板 innerHTML 每次重渲 — 不在渲染里绑监听)
  function pendPaneClick(ev) {
    var t = ev.target;
    if (!t || !t.getAttribute) return;
    if (t.id === 'pend-claim') { pendClaimClick(); return; }
    if (t.id === 'pend-submit') { pendSubmitClick(); return; }
    if (t.id === 'pend-refresh') { pendRefresh(); return; }
    var j = t.getAttribute('data-pend-judge');
    if (j) { pendMark(Number(t.getAttribute('data-pid')), j); return; }
    var c = t.getAttribute('data-pend-clear');
    if (c) { pendClearMark(Number(c)); return; }
    var dt = t.getAttribute('data-pend-detail');
    if (dt) { openPendDetail(Number(dt)); return; }
    // 2026-09-12 P2: 勾选与批量 (纯客户端; 提交仍走既有「提交 N 条判定」)
    var sl = t.getAttribute('data-pend-sel');
    if (sl) {
      var s0 = state.curSub;
      if (s0) { pendSelSet(s0.id, Number(sl), !!t.checked); renderPendingPane(); }
      return;
    }
    if (t.getAttribute('data-pend-selall')) {
      var s1 = state.curSub;
      if (s1) {
        var m1 = pendSelMap(s1.id);
        (pendEntry(s1.id).leads || []).forEach(function (l) { m1[l.id] = true; });
        renderPendingPane();
      }
      return;
    }
    if (t.getAttribute('data-pend-selnone')) {
      var s2 = state.curSub;
      if (s2) { pendSelClear(s2.id); renderPendingPane(); }
      return;
    }
    var bj = t.getAttribute('data-pend-batch');
    if (bj) {
      var s3 = state.curSub;
      if (!s3) return;
      var ids = Object.keys(pendSelMap(s3.id));
      if (!ids.length) { pendMsg(T('pend.selectedN', { n: 0 }), true); return; }
      ids.forEach(function (id) {
        var e3 = pendEntry(s3.id);
        if (!e3.marks) e3.marks = {};
        e3.marks[Number(id)] = { verdict: bj, reason: (e3.marks[Number(id)] || {}).reason || '' };
      });
      pendPersist();
      pendSelClear(s3.id);
      renderPendingPane();
      pendMsg(T('pend.doneMain', { rel: bj === 'relevant' ? ids.length : 0,
                                   irr: bj === 'irrelevant' ? ids.length : 0 }), false);
      return;
    }
    // 2026-09-12: 点卡片 → 复用既有抽屉看完整正文 (定稿交互 09-03 §2.2/2.3:
    // 卡片只放元数据, 点卡片 → 抽屉显示 正文全文/命中理由/原文链接)。
    // 卡片本身不改 (不加按钮/不加标签) — 判定按钮、理由输入、外链点击不触发。
    var pane = ev.currentTarget || null;
    var el = t, row = null;
    while (el && el !== pane) {
      var tag = el.tagName || '';
      if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'A' ||
          tag === 'TEXTAREA' || tag === 'SELECT') { return; }
      var cls = el.className ? String(el.className) : '';
      if (cls.indexOf('pend-acts') >= 0) { return; }
      if (cls.indexOf('pend-row') >= 0) { row = el; break; }
      el = el.parentNode;
    }
    if (!row) return;
    var pb = row.querySelector('[data-pid]');
    if (pb) openPendDetail(Number(pb.getAttribute('data-pid')));
  }
  function pendPaneChange(ev) {
    var t = ev.target;
    if (!t || !t.getAttribute) return;
    var id = t.getAttribute('data-pend-reason');
    if (!id) return;
    var s = state.curSub;
    if (!s) return;
    var ent = pendEntry(s.id);
    if (!ent.marks) ent.marks = {};
    var m = ent.marks[Number(id)];
    if (!m) return;                 // 未判定前的输入先不存
    m.reason = String(t.value || '').slice(0, 800);
    pendPersist();
  }

  // 领取一批 (计费!) — 二次确认里给出: 条数 / 本月已用 / 7 天期限
  async function pendClaimClick() {
    var s = state.curSub;
    if (!s) return;
    // §13.5 客户端闸门: 手上还有未提交的判定 → 先提交再领 (否则两端都被 pending 拖住)
    var markedN = pendMarkedCount(s.id);
    if (markedN > 0) {
      pendMsg(T('pend.gateMarked', { n: markedN }), true);
      return;
    }
    var b = state.balance || {};
    var cq = b.claim_quota || {};
    var msg = T('pend.confirm', {
      n: PEND_CLAIM_N,
      used: cq.month_used != null ? cq.month_used : '–',
      lim: cq.month_limit != null ? cq.month_limit : '–',
      d: PEND_EXPIRE_DAYS,
    });
    if (!(await confirmDialog({ title: T('pend.claim'), body: msg,
                                okText: T('pend.claim') }))) return;
    var btn = $('pend-claim');
    busy(btn, true, T('pend.claiming'));
    pendMsg(T('pend.claiming'));
    var r = await claimBatch(s.id, PEND_CLAIM_N);
    busy(btn, false);
    if (!r || r.error) {
      pendMsg((r && r.error) || T('common.error'), true);
      return;
    }
    var added = pendMerge(s.id, r.batch || [], !r.locked);
    if (r.stats) { storeSubStats(s.id, r.stats); wbPersist(); }
    // 库存同步 (sent/new/delivered/rejected → 顶栏与徽章)
    if (state.curStats && r.stats) {
      state.curStats.sent = r.stats.sent != null ? r.stats.sent : state.curStats.sent;
      state.curStats.new = r.stats.new != null ? r.stats.new : state.curStats.new;
      state.curStats.delivered = r.stats.delivered != null ? r.stats.delivered : state.curStats.delivered;
      state.curStats.rejected = r.stats.rejected != null ? r.stats.rejected : state.curStats.rejected;
    }
    renderWorkbenchHead();
    renderPendingPane();
    // locked = 未评分闸门: 后端把"已领取未判定"的清单交还 (不计费) — 这不是错误
    if (r.locked) {
      pendMsg(T('pend.lockedMsg', { n: r.pendingCount || added }), true);
    } else if (added > 0) {
      pendMsg(T('pend.claimed', { n: added }), false);
    } else if (r.exhausted) {
      pendMsg(T('pend.exhausted'), true);
    } else {
      pendMsg(T('pend.waiting'), true);
    }
  }

  // 提交本批人工判定 → vibe_score
  async function pendSubmitClick() {
    var s = state.curSub;
    if (!s) return;
    var ent = pendEntry(s.id);
    var marks = ent.marks || {};
    var byId = {};
    (ent.leads || []).forEach(function (l) { byId[l.id] = l; });
    var scores = [];
    (ent.leads || []).forEach(function (l) {
      var m = marks[l.id];
      if (!m) return;
      scores.push({
        id: l.id,
        verdict: m.verdict,
        score: m.verdict === 'relevant' ? PEND_SCORE_REL : PEND_SCORE_IRR,
        reason: String(m.reason || '').slice(0, 800),
      });
    });
    if (!scores.length) { pendMsg(T('pend.noneMarked'), true); return; }
    if (!(await confirmDialog({ title: T('pend.submit', { n: scores.length }),
                                body: T('pend.submitConfirm', { n: scores.length }),
                                okText: T('pend.submit', { n: scores.length }),
                                danger: true }))) return;
    var btn = $('pend-submit');
    busy(btn, true, T('pend.submitting'));
    pendMsg(T('pend.submitting'));
    var r = null;
    try {
      // 2026-09-11 §13: 人工判定**覆盖**另一端 (agent) 已给出的判定 —
      // 带 override 让后端受理已判过的 delivered/rejected 并按本次翻转
      // (含交付账回滚), 响应 overridden 为实际翻转条数
      r = await call('vibe_score', { scores: scores, override: true });
    } catch (e) {
      r = { ok: false, error: (e && e.message) || '' };
    }
    busy(btn, false);
    if (!r || !r.ok) {
      pendMsg(VibeLang.srv(r, T('common.error')), true);
      renderPendingPane();
      return;
    }
    // 结果分流: 成功 → 出队并上屏; "已评分处理过" → 另一端已处理, 同样出队;
    // 其它错误 (配额/未知) → 保留在清单里可重试
    var errById = {};
    (r.errors || []).forEach(function (x) { errById[x.id] = x.err || ''; });
    var okScores = [], otherIds = [], goneIds = [], failN = 0;
    scores.forEach(function (sc) {
      var e = errById[sc.id];
      if (!e) { okScores.push(sc); return; }
      if (/已评分|不可重复评分/.test(e)) { otherIds.push(sc.id); return; }
      // 过期 (agent 领取后 7 天未判) = 终态, 不复活 → 出队, 免得死循环重试
      // (web 领取的人工待判不过期, 正常不会走到这里)
      if (/已过期/.test(e)) { goneIds.push(sc.id); return; }
      failN++;
    });
    var okBatch = okScores.map(function (sc) { return byId[sc.id]; });
    if (okScores.length) {
      // 2026-09-12: 后端回传 items (含交付行 id) → 本地行用交付行 id 建
      var dlIdByLead = {};
      (r.items || []).forEach(function (x) {
        if (x && x.id && x.delivered_id) dlIdByLead[x.id] = x.delivered_id;
      });
      appendDeliveredLocal(s.id, okBatch, okScores, dlIdByLead);
      recordRecycle(s.id, okBatch, okScores, []);
      // 有 relevant 条目没拿到交付行 id (老版本服务端/营销账号) → 拉一次权威列表,
      // 让行 id 与后端对齐 (否则详情与标记都定位不到)
      var needSync = okScores.some(function (x) {
        return x.verdict === 'relevant' && !dlIdByLead[x.id];
      });
      if (needSync) loadDelivered(s.id);
    }
    pendRemove(s.id, okScores.map(function (sc) { return sc.id; })
      .concat(otherIds).concat(goneIds));
    var relN = okScores.filter(function (x) { return x.verdict === 'relevant'; }).length;
    var irrN = okScores.length - relN;
    pendBumpStats(s.id, relN, irrN, okScores.length + otherIds.length + goneIds.length);
    renderWorkbenchHead();
    renderPendingPane();
    var parts = [T('pend.doneMain', { rel: relN, irr: irrN })];
    if (otherIds.length) parts.push(T('pend.doneOther', { n: otherIds.length }));
    if (goneIds.length) parts.push(T('pend.doneGone', { n: goneIds.length }));
    if (failN) parts.push(T('pend.doneFail', { n: failN }));
    pendMsg(parts.join(' · '), failN > 0);
  }

  // 提交成功后就地更新库存统计 (sent↓ delivered↑ rejected↑) — 免一次 list_subs
  function pendBumpStats(sid, relN, irrN, doneN) {
    var e = wbEntry(sid);
    var st = e.stats || { new: 0, sent: 0, delivered: 0, rejected: 0 };
    st.sent = Math.max(0, (st.sent || 0) - doneN);
    st.delivered = (st.delivered || 0) + relN;
    st.rejected = (st.rejected || 0) + irrN;
    st.at = Date.now();
    e.stats = st;
    if (state.curSub && state.curSub.id === sid) {
      if (!state.curStats) state.curStats = { new: 0, sent: 0, delivered: 0, rejected: 0 };
      state.curStats.sent = Math.max(0, (state.curStats.sent || 0) - doneN);
      state.curStats.delivered = (state.curStats.delivered || 0) + relN;
      state.curStats.rejected = (state.curStats.rejected || 0) + irrN;
    }
    wbPersist();
  }

  // 刷新库存 (只读: 不领取 → 不计费)
  // 2026-09-12: 同时用 peek 拉一次服务端待评分清单 (原实现只刷 stats —
  // 注释自认"清单本身来自本地草稿", 于是"刷新"刷不出 agent 领的条目)
  async function pendRefresh() {
    var s = state.curSub;
    if (!s) return;
    var btn = $('pend-refresh');
    busy(btn, true, T('common.loading'));      // 2026-09-12 P2: 刷新也要有"正在跑"的反馈
    try { await loadSubs(true); } catch (e) { /* 用旧库存 */ }
    var e = wbEntry(s.id);
    if (e.stats && state.curSub && state.curSub.id === s.id) {
      state.curStats = { new: e.stats.new || 0, sent: e.stats.sent || 0,
        delivered: e.stats.delivered || 0, rejected: e.stats.rejected || 0 };
    }
    renderWorkbenchHead();
    renderPendingPane();
    await pendFetchServer(s.id, true);
    if (state.curSub && state.curSub.id === s.id) renderPendingPane();
    busy($('pend-refresh'), false);
  }

  // 恢复 rejected 后, 服务端把它放回 sent — 本地清单看不到它 (只有 id 在服务端),
  // 这里只提示: 该条已回到"待评分", 由 agent 或下次领取时被闸门交还。
  function pendSyncFromServer() {
    var s = state.curSub;
    if (!s) return;
    var n = (state.curStats && state.curStats.sent) || 0;
    if (n > 0) pendMsg(T('pend.backToSent', { n: n }), false);
  }

  // ── 接入引导 (D3): skill 链接 + 填好 key 的 MCP 配置 + 复制 key ──
  var SKILL_URL = 'https://github.com/Big-Pi100/vibedollar-skill';
  function onboardCfgJson() {
    var cfg = { mcpServers: {} };
    cfg.mcpServers.vibedollar = {
      type: 'http', url: MCP_ENDPOINT,
      headers: { Authorization: 'Bearer ' + (state.apiKey || '<your-api-key>') },
    };
    return JSON.stringify(cfg, null, 2);
  }
  function renderOnboard() {
    var b = $('onboardBody');
    if (!b) return;
    b.innerHTML =
      '<div class="on-line">' + esc(T('on.step1a')) +
      ' <a href="' + SKILL_URL + '" target="_blank" rel="noopener noreferrer">vibedollar-skill</a> ' +
      esc(T('on.step1b')) + '</div>' +
      '<div class="on-line">' + esc(T('on.step2')) + '</div>' +
      '<pre class="on-pre" id="onCfgPre">' + esc(onboardCfgJson()) + '</pre>' +
      '<div class="on-line on-dim">' + esc(T('on.hint')) + '</div>';
    onboardSetOpen(onboardDefaultOpen(), true);
  }

  // ── 2026-09-12 owner: 接入引导是一次性配置 → 挪到侧栏最下方 + 可折叠 ──
  // 默认策略: 还没有任何订阅时**展开**(第一次来的人需要它), 已有订阅则**收起**;
  // 用户手动点过就按 localStorage 记住的选择走 (不再被默认值覆盖)。
  var ONBOARD_KEY = 'vibe-onboard-open';
  function onboardStored() {
    try {
      var v = localStorage.getItem(ONBOARD_KEY);
      return v === '1' ? true : (v === '0' ? false : null);
    } catch (e) { return null; }
  }
  function onboardDefaultOpen() {
    var s = onboardStored();
    if (s !== null) return s;
    var n = (state.subs || []).length;                        // 有订阅 = 已配好, 收起
    return n === 0;
  }
  function onboardSetOpen(open, persist) {
    var card = $('onboardCard'), panel = $('onboardPanel'), btn = $('onboardToggle');
    if (!card || !panel || !btn) return;
    card.classList.toggle('open', !!open);
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    panel.hidden = !open;
    if (persist) { try { localStorage.setItem(ONBOARD_KEY, open ? '1' : '0'); } catch (e) {} }
  }
  function onboardCopy(what) {
    var txt = what === 'key' ? String(state.apiKey || '') : onboardCfgJson();
    if (!txt) { toast(T('common.error'), 'err'); return; }
    var done = function () {
      toast(what === 'key' ? T('on.keyCopied') : T('on.cfgCopied'), 'ok');
    };
    var fallback = function () {
      try {
        var ta = document.createElement('textarea');
        ta.value = txt;
        ta.setAttribute('readonly', '');
        ta.className = 'on-offscreen';   // CSP: 不用内联 style, 用 class 移出视口
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
        done();
      } catch (e) { toast(T('on.copyFail'), 'err'); }
    };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt).then(done, fallback);
        return;
      }
    } catch (e) { /* fallthrough */ }
    fallback();
  }

  // 清掉旧版遗留在浏览器里的第三方 LLM key 与队列/编排残留键 (功能已移除)
  function engCfgPurge() {
    var LEGACY = ['vibedollar_eng_cfg', 'vibedollar_q_mutex'];
    try {
      LEGACY.forEach(function (k) {
        localStorage.removeItem(k);
        sessionStorage.removeItem(k);
      });
      var rm = [];
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (k && k.indexOf('vibedollar_orch_') === 0) rm.push(k);
      }
      rm.forEach(function (k) { localStorage.removeItem(k); });
    } catch (e) { /* ignore */ }
  }


  // 回收列表 = 后端 rejected 历史 — 2026-09-06 A: 按 sid 写缓存,
  // 仅当仍是当前订阅才更新视图; 失败自动重试一次后仍败 → err 态 (不伪空)
  async function loadRejected(sid, tryAgain) {
    sid = sid || (state.curSub && state.curSub.id) || 0;
    if (!sid) return;
    if (state.curSub && state.curSub.id === sid) state.wbRecState = 'loading';
    try {
      // 2026-09-06 A: 列表不带全文 (include_body=false) — 详情正文按需取
      var r = await call('vibe_leads', { status: 'rejected', subscription_id: sid, limit: 500, include_body: false });
      if (!r || !r.ok) { throw new Error(VibeLang.srv(r, 'bad resp')); }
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
  // 2026-09-22 (owner: "Related tab 只显示 100 条, 没有翻页; 用过的也永远在里边"):
  //   分页 (offset) + 时间升/降序 (order) + 默认只显示「未处理」。
  var REL_PAGE = 100;
  async function loadDelivered(sid, tryAgain, opts) {
    opts = opts || {};
    sid = sid || (state.curSub && state.curSub.id) || 0;
    if (!sid) return;
    var _ord = opts.order || state.relOrder || 'new';
    var _off = opts.offset || 0;
    if (state.curSub && state.curSub.id === sid && !opts.append) state.wbDelState = 'loading';
    try {
      // 2026-09-24 (§3.44 体积瘦身): 实测**不带这个参数一次返回 119 KB** (列表默认含完整正文,
      //   历史兼容) —— 而这一屏只渲染判定/草稿状态, 正文在详情里另有来源。带上它 = 体积砍到零头。
      var r = await call('vibe_delivered',
        { limit: REL_PAGE, offset: _off, subscription_id: sid, order: _ord, include_body: false });
      if (!r || !r.ok) { throw new Error(VibeLang.srv(r, 'bad resp')); }
      var entry = wbEntry(sid);
      var _rows = (r.data && r.data.delivered) || [];
      entry.delivered = opts.append ? (entry.delivered || []).concat(_rows) : _rows;
      entry.dState = 'ok';
      entry.at = Date.now();
      if (state.curSub && state.curSub.id === sid) {
        state.deliveredHist = entry.delivered.slice();
        state.relOrder = _ord;
        state.relFetchedAt = Date.now();      // 刷新按钮显示"数据年龄"用
        state.relLoaded = (entry.delivered || []).length;
        // 2026-09-2x (owner): 价值证据给客户看 —— 已发 N → 存活 M → 有人回 K (回复率)
        state.relOutStats = (r.data && r.data.outreach_stats) || {};
        // 2026-09-22: chip 计数用**服务端全量口径** (页内计数会随翻页变化)
        state.relCounts = (r.data && r.data.counts) || null;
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

  // ── 触达建议 (P2 2026-09-14; owner: **合并进「相关线索」**, 不做独立 tab) ──────
  // 相关线索卡片内嵌三样: **结论**(可以回/谨慎回/别回) + **为什么** + **≤18 词草稿**,
  // 动作行里加 [复制草稿][换一条] (未取建议时是 [看建议])。
  // 视觉复用既有类 (.lead-top/.mi/.lead-body/.pend-why/.act), **不新增组件与配色**;
  // 判定/标记一律中性 .act。红线: 不代发(草稿由用户账号发出)、无数据降级"谨慎回"。
  // 服务端只回 code+参数 (R14), 这里按语言渲染 —— 中英两版都不该出现混排。
  var OUT_ADV = {};        // delivered_id → 建议 (本会话缓存)
  var OUT_VAR = {};        // delivered_id → 当前草稿变体下标
  var OUT_BUSY = {};       // delivered_id → 正在取建议
  var OUT_SENT = {};       // delivered_id → 本会话已点过「我已发送」
  // 2026-09-2x (owner: "看建议为什么要手动点击而不是自动出现"): 原先只自动取前 3 条
  //   (OUT_PRELOAD=3), 第 4 条起必须手点"看建议" —— 那个按钮因此成了常态。
  //   现在**所有渲染出来的相关线索都自动取**, 但**排队错峰**: 最多 4 个在途 + 250ms
  //   去抖重渲染 (否则 20 张卡 = 20 次整面板重画 + 一次性打满读桶)。
  var OUT_Q = [];              // 待取队列
  var OUT_INFLIGHT = 0;        // 在途数
  var OUT_MAX_INFLIGHT = 4;    // 并发上限 (读桶宽松, 但别一次 20 个)
  var OUT_RENDER_T = null;     // 重渲染去抖
  var OUT_DRAFTS = 6;
  // ── 2026-09-21: 建议缓存**跨刷新**持久化 (F5/重开不再把 N 张卡重取一遍) ──────
  // 实测成本: 相关线索面板**渲染多少行就自动取多少条建议** (每行 1 次 read 调用)。
  //   355 一条订阅 100 行 → 打开一次面板 = 100 次 read (starter 读桶 240/分钟,
  //   一次吃掉四成); 而 OUT_ADV 原先只是**内存**缓存 → F5 / 重开标签 / 换账号全丢,
  //   又从头取一遍。队列错峰 (OUT_MAX_INFLIGHT) 只削峰, 不减总量。
  // 存什么: 只存渲染真正用到的字段 (OUT_ADV_KEEP), **丢掉 draft_prompt**
  //   (写作任务书, 每条约几 KB —— 存 100 行会把 sessionStorage 撑起来)。
  // 新鲜期 30 分钟: agent 侧可能改写草稿, 过期就重新取。
  var OUT_ADV_KEY_PREFIX = 'vibedollar_adv1_';
  var OUT_ADV_MS = 30 * 60 * 1000;
  var OUT_ADV_KEEP = ['ok', 'verdict', 'blockers', 'reasons', 'unknowns', 'rules',
                      'draft_hold', 'outreach_draft', 'drafts', 'draft_start'];
  var OUT_PERSIST_T = null;
  function outAdvSlim(r) {
    var o = {};
    OUT_ADV_KEEP.forEach(function (k) { if (r && r[k] !== undefined) o[k] = r[k]; });
    return o;
  }
  // 2026-09-25 (owner): **建议缓存退场** (写=清残留)。它按 30 分钟新鲜期重放上一轮的
  //   draft_check/blockers —— agent 侧可能已经改写草稿, 重放旧建议 = 让人照着过期口径干活。
  function outAdvPersist() {
    try { if (state.apiKey) sessionStorage.removeItem(OUT_ADV_KEY_PREFIX + state.apiKey); }
    catch (e) { /* ignore */ }
  }
  // 队列跑完再落一次盘 (否则 100 张卡 = 100 次整表 JSON 序列化)
  function outAdvPersistSoon() {
    if (OUT_PERSIST_T) return;
    OUT_PERSIST_T = setTimeout(function () { OUT_PERSIST_T = null; outAdvPersist(); }, 1000);
  }
  function outAdvRestore() {
    OUT_ADV = OUT_ADV || {};   // gate() 调用得早, 此时 var OUT_ADV 还没执行到
    try { if (state.apiKey) sessionStorage.removeItem(OUT_ADV_KEY_PREFIX + state.apiKey); }
    catch (e2) { /* ignore */ }
  }
  // 状态变了 (账号门槛/profile/L4 判定) → 内存 + 持久化一起丢
  function outAdvClear() {
    OUT_ADV = {};
    try {
      if (state.apiKey) sessionStorage.removeItem(OUT_ADV_KEY_PREFIX + state.apiKey);
    } catch (e) { /* ignore */ }
  }

  function outVerdictZh(v) {
    return v === 'can_reply' ? T('out.canish')
      : (v === 'dont_reply' ? T('out.no') : T('out.care'));
  }
  // L3 自检项 code → 当前语言 (卡片 l3_failed 的 failed[] 逐项翻, 不给用户看内部键名)
  function outL3Check(k) {
    var key = 'out.r.l3_failed.' + k;
    var s = T(key);
    return (s === key) ? k : s;
  }
  // code + 参数 → 当前语言的整句 (缺键时回退显示 code, 绝不显示未替换的原始 key)
  function outLine(o) {
    var code = (o && o.code) ? String(o.code) : '';
    if (!code) return '';
    var vars = {};
    // need/have: 2026-09-15 归档门槛 blocker (acct_age_block/karma_block) 的两个参数
    ['rate', 'karma', 'at', 'need', 'have'].forEach(function (k) {
      if (o[k] != null) vars[k] = Array.isArray(o[k]) ? o[k].join(', ') : o[k];
    });
    if (Array.isArray(o.failed)) vars.failed = o.failed.map(outL3Check).join(', ');
    var key = 'out.r.' + code;
    var s = T(key, vars);
    return (s === key) ? code : s;
  }
  // 2026-09-2x (owner: "模板化的建议应该以标签的方式呈现重要信息, 没必要这么大段话"):
  //   判定要点改**标签**呈现, **完整句子进 title** —— 诚实文案一个字没删, 只是不再铺三行。
  //   没登记短标签的 code 自动回退整句 (绝不显示未替换的 key)。
  var OUT_SHORT_ARGS = ['rate', 'karma', 'at', 'need', 'have'];
  function outShort(o) {
    var code = (o && o.code) ? String(o.code) : '';
    if (!code) return '';
    var vars = {};
    OUT_SHORT_ARGS.forEach(function (k) { if (o[k] != null) vars[k] = o[k]; });
    var key = 'out.short.' + code;
    var s = T(key, vars);
    return (s === key) ? outLine(o) : s;
  }
  function outChip(text, kind, title) {
    return '<span class="out-chip ' + (kind || '') + '"' +
      (title ? ' title="' + esc(title) + '"' : '') + '>' + esc(text) + '</span>';
  }
  // 2026-09-2x (owner: "复制草稿按钮并不能成功复制草稿到剪贴板"):
  //   点击处理器调用 outFind(id) —— 而这个函数**从来没定义过** → ReferenceError →
  //   复制与"换一条"两个按钮都是静默失效 (没有 toast, 控制台才有报错)。
  function outFind(id) {
    var key = String(id == null ? '' : id);
    var rows = state.deliveredHist || [];
    for (var i = 0; i < rows.length; i++) {
      if (String(rows[i] && rows[i].id) === key) return rows[i];
    }
    return null;
  }
  function outDraftWhy(d) {
    var key = 'out.d.' + ((d && d.why_code) || '');
    var s = T(key);
    return (s === key) ? ((d && d.why_code) || '') : s;
  }
  function outCopy(text, silent) {
    var ok = function () { if (!silent) toast(T('out.copied')); };
    var bad = function () { toast(T('out.copyFail'), 'err'); };
    var s = (text == null ? '' : String(text));
    if (!s.trim()) { bad(); return; }   // 空草稿不该报"已复制"
    // 老式兜底 (同步, 部分浏览器/非聚焦页面下 navigator.clipboard 会 reject)
    var legacy = function () {
      try {
        var ta = document.createElement('textarea');
        ta.value = s;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.left = '-9999px';
        document.body.appendChild(ta);
        ta.select();
        ta.setSelectionRange(0, s.length);
        var okc = document.execCommand('copy');
        document.body.removeChild(ta);
        if (okc) { ok(); } else { bad(); }
      } catch (e) { bad(); }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(s).then(ok, legacy);
      return;
    }
    legacy();
  }
  function outScheduleRender() {
    if (OUT_RENDER_T) return;
    OUT_RENDER_T = setTimeout(function () {
      OUT_RENDER_T = null;
      if (wbTab === 'related') renderRelatedPane();
    }, 250);
  }
  function outQueueAdvice(id) {
    if (!id || OUT_ADV[id] || OUT_BUSY[id] || OUT_Q.indexOf(id) >= 0) return;
    OUT_Q.push(id);
    outPumpAdvice();
  }
  // 2026-09-24 (§3.44, owner: 少往返): relevant tab 原来**每条线索一次往返** (~1.5s/条, 跨境链路),
  //   20 条就是 20 次。现在把队列里最多 6 条合成**一次** vibe_bundle (服务端只读批量读, key 归位);
  //   老服务端/异常 → 自动回落到逐条 (outFetchAdvice), 行为与以前一致, 不会白屏。
  var OUT_BATCH = 6;
  function outPumpAdvice() {
    while (OUT_INFLIGHT < OUT_MAX_INFLIGHT && OUT_Q.length) {
      var batch = [];
      while (OUT_Q.length && batch.length < OUT_BATCH) {
        var id = OUT_Q.shift();
        if (!id || OUT_ADV[id] || OUT_BUSY[id]) continue;
        batch.push(id);
      }
      if (!batch.length) continue;
      OUT_INFLIGHT++;
      outFetchAdviceBatch(batch, function () { OUT_INFLIGHT--; outPumpAdvice(); });
    }
  }
  function outFetchAdviceBatch(ids, cb) {
    ids.forEach(function (id) { OUT_BUSY[id] = true; });
    outScheduleRender();
    var calls = ids.map(function (id) {
      return { name: 'vibe_outreach', key: 'a' + id,
               args: { delivered_id: Number(id), include_body: false, include_prompt: false } };
    });
    call('vibe_bundle', { calls: calls }).then(function (res) {
      var d = (res && res.data) || {};
      var hit = 0;
      ids.forEach(function (id) {
        var r = d['a' + id];
        if (r && r.ok) {
          hit++;
          OUT_ADV[id] = r;
          if (OUT_VAR[id] == null && !String(r.outreach_draft || '').trim()) {
            OUT_VAR[id] = r.draft_start || 0;
          }
        }
        OUT_BUSY[id] = false;
      });
      if (!hit) throw new Error('bundle empty');
      outAdvPersistSoon();
      outScheduleRender();
      if (cb) cb();
    }).catch(function () {
      // 回落: 逐条取 (与旧路径完全一致)
      var left = ids.length;
      if (!left) { if (cb) cb(); return; }
      ids.forEach(function (id) {
        outFetchAdvice(id, function () { left--; if (!left && cb) cb(); });
      });
    });
  }
  function outFetchAdvice(id, cb) {
    if (OUT_ADV[id] || OUT_BUSY[id]) { if (cb) cb(); return; }
    OUT_BUSY[id] = true;
    outScheduleRender();          // 先显示"正在生成建议…" (去抖, 别 20 条各重画一次)
    // include_body:false —— app 只渲染判定/草稿, 正文另有来源 (交付详情), 不必回传
    // (2026-09-14 owner: 避免首屏 3 条建议各带一份 ≤40KB 正文)
    // P4 (2026-09-19): 本工具要的是 **delivered_id** (delivered_log.id), 不是候选 id。
    // 老参数名 lead_id 服务端仍兼容, 但显式传 delivered_id 才不会踩"两套 id 同名"的坑。
    call('vibe_outreach', { what: 'advice', delivered_id: Number(id), include_body: false, include_prompt: false }).then(function (r) {
      OUT_BUSY[id] = false;
      if (r && r.ok) {
        OUT_ADV[id] = r;
        outAdvPersistSoon();   // 落盘 (去抖) —— F5/重开不再重取这一行
        // 默认草稿: agent 那版排第 0 位 (有就用它, OUT_VAR=null); 否则按 draft_start 轮转模板
        if (OUT_VAR[id] == null && !String(r.outreach_draft || '').trim()) {
          OUT_VAR[id] = r.draft_start || 0;
        }
      }
      outScheduleRender();
      if (cb) cb();
    }).catch(function () {
      OUT_BUSY[id] = false;
      outScheduleRender();
      if (cb) cb();
    });
  }
  // ── 该社区规则一行 (2026-09-15 owner 决策 #5/#7): 要点 + 出处标签 + 归档时间 + 链接 ──
  // 三条纪律:
  //   ① available=false(归档里没有规则) → **只显示「未知」**, 绝不显示「无限制」
  //      (归档缺失 ≠ 该社区没有限制; 这是我们最容易被误读成背书的句子)
  //   ② 出处只给三种标签 (规则归档 / 社区说明区 / 无数据), **不暴露 LLM/正则等技术来源**
  //   ③ 归档是**快照** → 一律带归档日期 + 规则页链接, 让用户自己核对最新
  function outRuleSrcLabel(r) {
    var s = (r && r.source) || 'none';
    if (s === 'rules_api') return T('out.rule.srcApi');
    if (s === 'submit_text') return T('out.rule.srcSubmit');
    return T('out.rule.srcNone');
  }
  function outRuleEnfLabel(v) {
    if (v === 'ban') return T('out.rule.enfBan');
    if (v === 'remove') return T('out.rule.enfRemove');
    if (v === 'mod_review') return T('out.rule.enfModReview');
    return '';
  }
  function outRuleLink(r) {
    return r && r.url
      ? ' · <a href="' + esc(r.url) + '" target="_blank" rel="noopener">' +
        esc(T('out.rule.view')) + '</a>'
      : '';
  }
  // 2026-09-2x: 规则链接也做成标签 (与其它要点同一行, 不再是句尾一个孤立链接)
  function outRuleLinkChip(r) {
    return (r && r.url)
      ? '<a class="out-chip link" href="' + esc(r.url) +
        '" target="_blank" rel="noopener">' + esc(T('out.rule.view')) + '</a>'
      : '';
  }
  function outRulesHtml(r) {
    if (!r) return '';
    // 2026-09-2x: 规则行同样改**标签** (要点各自一枚, 出处/快照日期/链接各一枚)
    var h = '<div class="out-chips">';
    if (!r.available) {
      // 标签只放**短**结论; 长解释(含"这不等于没有限制")进 title —— owner: 没必要这么大段话
      h += outChip(T('out.rule.head') + ': ' + T('out.rule.shortUnknown'), 'unk',
                   T('out.rule.unknown') +
                   (r.source === 'submit_text' ? '（' + T('out.rule.srcSubmitNote') + '）' : ''));
      h += outChip(outRuleSrcLabel(r), '', T('out.rule.srcTip')) + outRuleLinkChip(r);
      return h + '</div>';
    }
    var bits = [];
    var sp = r.selfpromo_policy;
    if (sp === 'banned') bits.push(T('out.rule.spBanned'));
    else if (sp === 'conditional') bits.push(T('out.rule.spConditional'));
    else if (sp === 'allowed') bits.push(T('out.rule.spAllowed'));
    else if (sp === 'unknown') bits.push(T('out.rule.spUnknown'));
    var g = r.gates || {};
    if (g.gate_account_age != null) bits.push(T('out.rule.gateAge', { n: g.gate_account_age }));
    if (g.gate_karma != null) bits.push(T('out.rule.gateKarma', { n: g.gate_karma }));
    if ((r.gates_stated || []).length) bits.push(T('out.rule.gateStated'));
    (r.bans || []).forEach(function (b) {
      if (b && b.code === 'no_service_offers') bits.push(T('out.rule.noService'));
    });
    bits.forEach(function (b) { h += outChip(b, '', T('out.rule.bitTip')); });
    var seen = {};
    var enf = [];
    (r.enforcement_notes || []).forEach(function (e) {
      var v = outRuleEnfLabel(e && e.enforcement);
      if (v && !seen[v]) { seen[v] = 1; enf.push(v); }
    });
    if (enf.length) h += outChip(T('out.rule.enforce', { v: enf.join(', ') }), '', T('out.rule.enfTip'));
    h += outChip(outRuleSrcLabel(r), '', T('out.rule.srcTip'));
    if (r.fetched_at) {
      h += outChip(T('out.rule.snapshot', { at: String(r.fetched_at).slice(0, 10) }), '', T('out.rule.snapTip'));
    }
    h += outRuleLinkChip(r);
    return h + '</div>';
  }
  // 建议块 —— 插在卡片正文之后、动作行之前
  // 2026-09-23 (owner): 把「同类帖高互动回复」直接摆在卡片上 —— 学真人语气, 不抄内容。
  //   数据来自服务端 top_replies (本地语料 + 赞数, 只给事实)。
  function outRefsHtml(refs) {
    if (!refs || !refs.length) return '';
    var rows = refs.slice(0, 4).map(function (r) {
      var where = r.source === 'same_thread' ? T('out.refSame')
        : (r.same_sub ? T('out.refPoolSame') : T('out.refSimilar'));
      var rel = (r.thread_max && r.thread_max > r.score)
        ? T('out.refRel', { s: r.score, m: r.thread_max }) : (r.score + '赞');
      var ask = Number(r.ask_n || 0) > 0
        ? '<b class="mi meta-kw">' + esc(T('out.refAsk', { n: r.ask_n })) + '</b> ' : '';
      return '<li class="mi">' + esc(where) + ' · ' + esc(rel) + ' · ' + ask +
        esc(String(r.body || '').slice(0, 180)) +
        (r.ask_samples && r.ask_samples.length
          ? '<br><span class="mi">' + esc(T('out.refAskEx', { s: String(r.ask_samples[0]).slice(0, 80) })) + '</span>'
          : '') + '</li>';
    }).join('');
    return '<details class="out-refs u-margin-top-5px"><summary>' +
      esc(T('out.refs', { n: refs.length })) + '</summary><ul>' + rows +
      '<div class="mi">' + esc(T('out.refsNote')) + '</div></ul></details>';
  }

  function outAdviceHtml(l) {
    var adv = OUT_ADV[l.id];
    if (!adv) {
      return OUT_BUSY[l.id]
        ? '<div class="mi u-margin-top-5px">' + esc(T('out.loading')) + '</div>' : '';
    }
    var h = '<div class="lead-top u-margin-top-5px">' +
      '<span class="lead-sub">' + esc(T('out.verdict')) + '</span>' +
      '<b class="mi meta-kw">' + esc(outVerdictZh(adv.verdict)) + '</b>' +
      '<span class="mi">' + esc(T('out.draftHint')) + '</span>' +
      '</div>';
    // 2026-09-2x (owner): 长句 → **标签** (kind 决定配色/前缀); 整句仍可 hover 看到。
    var chips = [];
    (adv.blockers || []).forEach(function (b) { chips.push(outChip('⚠ ' + outShort(b), 'blk', outLine(b))); });
    (adv.reasons || []).forEach(function (w) {
      chips.push(outChip(outShort(w),
        (w.code === 'rule_selfpromo_conditional' ? 'neu' : 'rsn'), outLine(w)));
    });
    (adv.unknowns || []).forEach(function (w) { chips.push(outChip('? ' + outShort(w), 'unk', outLine(w))); });
    if (chips.length) h += '<div class="out-chips">' + chips.join('') + '</div>';
    h += outRulesHtml(adv.rules);   // 该社区规则一行 (2026-09-15 决策 #5)
    h += outRefsHtml(adv.top_replies);   // 2026-09-23: 同类帖高互动回复参考 (学真人说话)
    var d = outDraftOf(l);
    if (d) {
      // 2026-09-2x (owner): 「Tailored to this lead (written by your agent…)」这句多余 ——
      //   不再显示任何出处说明; 模板兜底已按 G4 下线, 也就无需再区分 agent/模板。
      h += '<p class="lead-body u-margin-top-5px"><b>' + esc(T('out.draft')) + ':</b> ' +
        esc(d.text) + '</p>';
      // 2026-09-2x (owner: "我的意思是要写, 但是没有"): 账号门槛型 dont_reply 仍要写草稿
      //   —— 草稿照常显示, 另外给一条"门槛未达, 补齐后再发"的提示 (不吞草稿)。
      var _hold = (OUT_ADV[l.id] || {}).draft_hold || {};
      if (_hold.level === 'account') {
        var _hb = (_hold.blocks || [])[0] || {};
        h += '<div class="out-chips">' + outChip('! ' + T('out.draftHoldAcct', {
          have: _hb.have, need: _hb.need }), 'blk',
          T('out.draftHoldAcctTip')) + '</div>';
      }
    } else if (l && l.draft_skip) {
      // 2026-09-2x: 判定"不该回"的条目 (如 karma 门槛不够) —— 不是"还没写", 是
      //   "按判定就不该回"; 悬停给**具体原因** (karma 差多少), 免得用户以为 agent 漏活。
      var _b0 = ((OUT_ADV[l.id] || {}).blockers || [])[0];
      h += '<div class="out-chips">' +
        outChip('✕ ' + T('out.skipShort'), 'blk',
          _b0 ? outLine(_b0) : T('out.skipTip')) + '</div>';
    } else {
      h += '<div class="out-chips">' +
        outChip('? ' + T('out.noDraftShort'), 'unk', T('out.noDraft')) + '</div>';
    }
    return h;
  }
  // 建议的动作 —— 放进卡片**既有**的 .card-acts 右侧 nav 组 (动作行只有一行, R2)
  // 当前该显示哪一版草稿: agent 写的那版排第 0 位 (有就用它), 模板排后面备选
  function outDraftOf(l) {
    var adv = OUT_ADV[l.id];
    if (!adv) return null;
    var own = (adv.outreach_draft || '').trim();
    var i = OUT_VAR[l.id] == null ? 0 : OUT_VAR[l.id];
    if (own) {
      if (i === 0) return { text: own, own: true };
      return (adv.drafts || [])[i - 1] || null;
    }
    return (adv.drafts || [])[i] || null;
  }
  function outDraftCount(l) {
    var adv = OUT_ADV[l.id] || {};
    return ((adv.outreach_draft || '').trim() ? 1 : 0) + (adv.drafts || []).length;
  }
  // 触达状态 chip (owner: 没触达就提醒待触达; 已回复就显示存活状态)
  function outChipHtml(d) {
    var cid = d.outreach_comment_id, st = d.outreach_state;
    var key = 'out.chipPending';
    if (st === 'alive') key = 'out.chipAlive';
    else if (st === 'removed') key = 'out.chipRemoved';
    else if (st === 'self_deleted') key = 'out.chipSelf';
    else if (cid) key = 'out.chipUnknown';
    // 2026-09-2x: 有人回 = 最强信号 (客观事实由服务端监控腿给, 判定仍归人/agent)
    var rep = parseInt(d.outreach_replies_n || 0, 10);
    var extra = rep > 0
      ? '<span class="mi meta-kw out-replied">' + esc(T('rel.outReplied', { n: rep })) + '</span>'
      : '';
    var tip = (st === 'removed') ? ' title="' + esc(T('out.chipRemovedTip')) + '"' : '';
    // 2026-09-23 (§3.20): 版块评论移除率 —— 一直有数据, 只是从没摆在决策点上。
    //   ≥15% 标红/≥8% 标黄, 悬停给出抽样规模。
    var rk = Number(d.sub_removal_rate);
    var risk = '';
    if (rk >= 0.15) {
      risk = '<span class="mi meta-kw out-risk" title="' +
        esc(T('rel.riskTip', { n: d.sub_removal_n || 0 })) + '">' +
        esc(T('rel.riskHigh', { rate: Math.round(rk * 100) })) + '</span>';
    } else if (rk >= 0.08) {
      risk = '<span class="mi meta-kw" title="' +
        esc(T('rel.riskTip', { n: d.sub_removal_n || 0 })) + '">' +
        esc(T('rel.riskMed', { rate: Math.round(rk * 100) })) + '</span>';
    }
    return '<span class="mi meta-kw"' + tip + '>' + esc(T(key)) + '</span>' + extra + risk;
  }
  // 价值证据行 (owner: 客户要能看到回复率) —— 数据来自服务端监控腿, 不是我们编的
  function outStatsHtml() {
    var s = state.relOutStats || {};
    // 2026-09-23 (§3.20): 账号熔断横幅 —— 7 天内被移除 ≥2 条 → 先停发养号。
    var pz = s.pause || {};
    // 2026-09-24 (§3.39): 其中"档案把作者也抹了"的条数要单独说 —— 它意味着这条被移除得
    //   更彻底(连作者都没了), 但**分不出版主/平台** (owner 一手观察: 实测那两条是版主删的)。
    var _scrub = pz.removed_scrubbed || 0;
    var banner = pz.paused
      ? '<span class="sync out-pause" title="' + esc(T('rel.pausedTip')) + '">' +
        esc(T('rel.paused', { n: pz.removed_7d || 0, until: pz.until || '' })) +
        (_scrub > 0 ? ' · ' + esc(T('rel.pausedScrubbed', { s: _scrub })) : '') +
        '</span>'
      : '';
    if (!s.delivered) return banner;
    // 2026-09-22 (owner: "sent 0 · alive 0 · removed 0 · replied 0 (reply rate —) 有什么价值"):
    //   一条触达都还没发生时, 这行全是 0 与破折号 —— 纯噪声。**有活动才显示**。
    if (!(s.sent || s.replied || s.alive || s.removed)) return banner;
    return banner + '<span class="sync out-stats" title="' + esc(T('rel.outStatsTip')) + '">' +
      esc(T('rel.outStats', { sent: s.sent || 0, alive: s.alive || 0, removed: s.removed || 0,
        replied: s.replied || 0,
        rate: (s.reply_rate == null ? '—' : Math.round(s.reply_rate * 100) + '%') })) + '</span>';
  }
  // 2026-09-24 (owner: "触达侧同款效果仪表盘"): 与养号那张效果卡**同款** ——
  //   已发 / 存活 / 被删 / 有人回(回复率) / 累计赞 + 分社区(赞/条/有人回) + **最好的几条**(可点开)。
  //   抽成独立函数 (不写进 renderRelatedPane: 那里有 6000 字符的 R2 约定窗口)。
  //   数据全部来自监控腿写回的 delivered_log 事实, 零外部请求。
  function outEffectHtml() {
    var s = state.relOutStats || {};
    if (!(s.sent || s.replied || s.alive || s.removed)) return '';
    var pct = function (n, d) { return d ? Math.round(n / d * 100) + '%' : '—'; };
    var chips = [
      T('rel.effSent', { n: s.sent || 0 }),
      T('rel.effAlive', { n: s.alive || 0, p: pct(s.alive || 0, s.sent || 0) }),
      T('rel.effRemoved', { n: s.removed || 0 }),
      T('rel.effReplied', { n: s.replied || 0,
        r: (s.reply_rate == null ? '—' : Math.round(s.reply_rate * 100) + '%') }),
      T('rel.effKarma', { k: s.score_sum || 0 })
    ].map(function (x) { return '<span class="mi meta-kw">' + esc(x) + '</span>'; }).join('');
    var subs = (s.by_sub || []).slice(0, 3).map(function (b) {
      return 'r/' + String(b.sub || '') + ' ▲' + (b.score_sum || 0) + '/' + (b.sent || 0) +
        T('rel.effUnit') + (b.replied ? ' · ' + T('rel.effRepliedShort', { n: b.replied }) : '');
    }).join(' · ');
    var best = (s.best || []).slice(0, 3).map(function (b) {
      var label = esc('r/' + String(b.sub || '') + ' ▲' + (b.score || 0) +
                      (b.replies_n ? ' 💬' + b.replies_n : ''));
      return '<span class="mi meta-kw">' +
        (b.permalink ? '<a href="' + esc(b.permalink) + '" target="_blank" rel="noopener">' + label + '</a>'
                     : label) + '</span>';
    }).join(' ');
    return '<div class="lead u-opacity-_94"><div class="lead-main"><div class="lead-top">' +
      '<span class="lead-sub">' + esc(T('rel.effTitle')) + '</span>' + chips + '</div>' +
      (subs ? '<div class="mi">' + esc(T('rel.effBySub')) + ' ' + esc(subs) + '</div>' : '') +
      (best ? '<div class="mi u-margin-top-5px">' + esc(T('rel.effBest')) + ' ' + best + '</div>' : '') +
      (s.last_checked_at ? '<div class="mi">' + esc(T('rel.effChecked', { t: s.last_checked_at })) + '</div>' : '') +
      '</div></div>';
  }
  function outAdviceActsHtml(l) {
    var adv = OUT_ADV[l.id];
    if (!adv) {
      return '<button class="act quiet" data-out-advice="' + l.id + '">' +
        esc(T('out.get')) + '</button>';
    }
    var d = outDraftOf(l);
    var n = outDraftCount(l);
    var h2 = '';
    if (d) {
      h2 += '<button class="act quiet" data-out-copy="' + l.id + '">' + esc(T('out.copy')) +
        '</button>';
      if (n > 1) {
        h2 += '<button class="act quiet" data-out-more="' + l.id + '">' + esc(T('out.more')) +
          '</button>';
      }
    }
    return h2;
  }
  // 2026-09-23 (owner): **复制草稿 = 用户声明已发** (§3.14) —— 复制后立即登记声明,
  //   线索离开"待处理"进"待确认"; 服务端确认到帖里评论才算"已发出", 声明不计入 sent。
  //   为什么挂在复制这个动作上: 工作台上唯一"我拿走了文案去发"的信号就是它 (owner 定的
  //   口径), 而且不新增按钮 —— 少一个按钮就少一处"点了没反应"。
  function relDeclare(id) {
    call('vibe_outreach', { what: 'log', action: 'declare', delivered_id: Number(id) }).then(function (r) {
      if (!r || !r.ok) { toast(T('out.copied')); return; }   // 声明失败不打扰: 复制已成功
      if (r.confirmed) {                    // 服务端其实早已确认 → 拉权威列表
        var s = state.curSub;
        if (s) loadDelivered(s.id, false);
        toast(T('rel.confirmed'));
        return;
      }
      var row = outFind(id);
      if (row && !row.outreach_declared_at) row.outreach_declared_at = new Date().toISOString();
      var c = state.relCounts;
      if (c && c.declared != null) c.declared = Number(c.declared) + 1;
      renderRelatedPane();
      toast(T('rel.declared'));
    }, function () { toast(T('out.copied')); });
  }

  function bindRelAdvice(pane) {
    var i;
    var cp = pane.querySelectorAll('[data-out-copy]');
    for (i = 0; i < cp.length; i++) {
      cp[i].addEventListener('click', function () {
        var id = this.getAttribute('data-out-copy');
        var found = outFind(id) || { id: id };
        // 2026-09-23 (§3.20): 冷号 + 高移除率版块 = 封号高危组合 → 复制前必须显式确认
        if (found && !relColdRiskOk(found)) return;
        var d = outDraftOf(found);
        // 静默复制: 由 relDeclare 的 toast 一并告诉用户"已复制 + 已记为待确认"
        if (d) { outCopy(d.text, true); relDeclare(id); }
      });
    }
    var mr = pane.querySelectorAll('[data-out-more]');
    for (i = 0; i < mr.length; i++) {
      mr[i].addEventListener('click', function () {
        var id = this.getAttribute('data-out-more');
        var n = outDraftCount(outFind(id) || { id: id });
        OUT_VAR[id] = ((OUT_VAR[id] == null ? 0 : OUT_VAR[id]) + 1) % Math.max(1, n);
        renderRelatedPane();
      });
    }
    var ad = pane.querySelectorAll('[data-out-advice]');
    for (i = 0; i < ad.length; i++) {
      ad[i].addEventListener('click', function () {
        var id = this.getAttribute('data-out-advice');
        OUT_BUSY[id] = false;
        outFetchAdvice(id);
      });
    }
    // 2026-09-2x: **每一行都自动排队取建议** (原先只自动取前 3 条, 第 4 条起要点
    //   「看建议」—— owner 问"为什么要手动点击"); 队列错峰见 OUT_MAX_INFLIGHT。
    //   [data-out-advice] 按钮保留 = 失败/兜底时的手动重取, 不再是常态入口。
    var rows = pane.querySelectorAll('.lead[data-id]');
    for (i = 0; i < rows.length; i++) {
      var lid = rows[i].getAttribute('data-id');
      outQueueAdvice(lid);
    }
  }

  // 时间排序 + 分页条 (2026-09-22 owner): 默认新→旧; 旧→新要能翻到底。
  //   抽成独立函数而不是写在 renderRelatedPane 里 —— 那个函数有 6000 字符的
  //   "动作行 .card-acts" 约定窗口 (scripts/check_ui_conventions.py R2), 往里塞
  //   会把卡片模板挤出窗口 → 假红。
  // 排序 + **翻页** (2026-09-22 owner: "为什么是加载更多, 而不是下一页")。
  //   这是一条**工作队列**(逐条处理), 不是"无限浏览"的搜索结果 —— 所以用
  //   页式翻页: 页码/总页数可见、上一页/下一页, 边界禁用; 换阶段/换排序回到第 1 页。
  // ── 阶段派生 (2026-09-22 重设计 §3) + 卡片动作按阶段裁剪 (§4, owner 已批) ──
  function relStageOf(d) {
    var oc = d.outcome;
    oc = (oc == null) ? '' : String(oc).trim();
    if (oc === "''" || oc === 'null' || oc === 'undefined') oc = '';
    if (oc) return 'done';
    if (d.draft_skip) return 'skip';
    if (Number(d.outreach_replies_n || 0) > 0) return 'replied';
    // 2026-09-23 (owner §3.14): **已发出只认评论证据** —— 服务端在帖里真找到你的评论
    //   才会写 outreach_comment_id。复制草稿写的 outreach_declared_at 只是"待确认",
    //   既不算已发出、也不会退回待处理。
    if (String(d.outreach_comment_id || '').trim()) return 'sent';
    if (d.outreach_declared_at) return 'declared';
    return 'pending';
  }
  // 只给"这个阶段该做的动作": 待处理 → 复制草稿(无草稿则取建议); 已发出/已回复 → 标记结果;
  // 不宜回 / 已结束 → 无动作(只读)。owner: 主动作 = 复制草稿。
  function relCardActs(d, oc) {
    var st = relStageOf(d);
    if (st === 'skip') {
      return '<span class="mi">' + esc(T('rel.actSkip')) + '</span>';
    }
    if (st === 'done') return '';
    if (st === 'pending') {
      return outAdviceActsHtml(d) +                      // 复制草稿 / 取建议 (已有: 有草稿先给复制)
        '<button class="act quiet act-detail" data-id="' + d.id + '">' + esc(T('lead.detail')) + '</button>';
    }
    // sent / replied: 这时候标记结果才有意义
    var marks = '<button class="act' + (oc === 'valid' ? ' on' : '') + ' oc-valid" data-id="' + d.id + '">' +
        esc(T('lead.markValid')) + '</button>' +
      '<button class="act' + (oc === 'contacted' ? ' on' : '') + ' oc-contact" data-id="' + d.id + '">' +
        esc(T('lead.markContacted')) + '</button>' +
      '<button class="act danger oc-invalid" data-id="' + d.id + '">' + esc(T('lead.markInvalid')) + '</button>' +
      '<button class="act quiet act-detail" data-id="' + d.id + '">' + esc(T('lead.detail')) + '</button>';
    // 2026-09-23 (owner: "过了很多小时也没变成已发出"): 待确认的线索**不必**等下一个 6 小时
    //   巡检 —— 给一个「立即核对」, 用户点一下服务端就去那条帖里找评论 (1 个请求)。
    if (st === 'declared') {
      // 「立即核对」= 让服务端现在就去帖里找评论; 「贴链接确认」= 回复被 Reddit 删掉后
      //   作者会变 [deleted], 按用户名永远认不出, 只有贴链接才能按 comment_id 查证
      //   (2026-09-23 owner 实测的那条就是这种)。
      return '<button class="act quiet" data-out-check="' + d.id + '">' + esc(T('rel.checkNow')) + '</button>' +
        '<button class="act quiet" data-out-link="' + d.id + '">' + esc(T('rel.linkConfirm')) + '</button>' + marks;
    }
    return marks;
  }

  // 翻页条 (S3): 从筛选行下移到**列表底部**
  // ── 养号 pane (2026-09-23 owner: "养号能否做成触达界面") ─────────────────────
  //   与"相关线索"同构: 选社区 → 扫帖 → 拿任务书 → 复制粘贴 → 记账。
  //   但**规矩相反**: 养号评论是"像正常用户说话", 不是推广 —— 任务书写死了禁止项 (§3.23)。
  // stage: 'todo' = 还能发的(默认) / 'sent' = 已发(监控名单) / 'all' = 全部 ——
  //   2026-09-23 owner: "我点了我已发…帖子还在养号里, 也不知道在哪监控" → 已发的必须离开待发列表。
  var WU_STATE = { sub: "", subs: [], threads: [], plan: null, busy: false, at: 0, refs: {},
                   stage: 'todo', sent: null, sentBusy: false };

  function renderWarmupPane(force) {
    var pane = $('warmup-pane');
    if (!pane) return;
    if (!state.apiKey) { pane.innerHTML = paneEmpty('○', T('wu.needKey'), ''); return; }
    if (!WU_STATE.plan || force) {
      if (!WU_STATE.busy) {
        WU_STATE.busy = true;
        pane.innerHTML = paneHd(T('wu.title'), T('wu.sub'), '') +
          paneEmpty('◌', T('wu.loading'), '');
        // 2026-09-24 (§3.44, owner 报 "Warm-up 一直在加载清单还是很慢"): 开这一屏原先要**两次**
        //   串行往返 (清单 vibe_warmup_subs → 帖子 vibe_warmup_threads), 每次跨境 ~1.5s ⇒ 4~5s 才见内容。
        //   已经有选中社区时 (绝大多数情况: 切回来/刷新/换 stage) 合成**一次** vibe_bundle;
        //   首次进来还没选社区 ⇒ 回落原来两次 (行为一致, 不会空白)。
        var _wuCalls = [{ name: 'vibe_warmup_subs', key: 'plan', args: {} }];
        if (WU_STATE.sub) {
          _wuCalls.push({ name: 'vibe_warmup_threads', key: 'thr',
                          args: { sub: WU_STATE.sub, limit: 20, order: 'new', force: !!force } });
        }
        call('vibe_bundle', { calls: _wuCalls }).then(function (b) {
          var d = (b && b.data) || {};
          if (b && b.ok && d.plan) return d;
          throw new Error('bundle unavailable');
        }).catch(function () {
          return call('vibe_warmup_subs', {}).then(function (r) { return { plan: r }; })
            .catch(function () { return null; });
        }).then(function (r0) {
          if (!r0 || !r0.plan) {
            WU_STATE.busy = false;
            pane.innerHTML = paneHd(T('wu.title'), T('wu.sub'), '') + paneEmpty('!', T('wu.fail'), '');
            return;
          }
          var r = r0.plan;
          WU_STATE.busy = false;
          WU_STATE.plan = (r && r.data) || null;
          WU_STATE.subs = ((WU_STATE.plan || {}).subs || []).filter(function (s) {
            return s.role === 'comment' && !s.restrict_commenting;
          });
          if (!WU_STATE.sub && WU_STATE.subs.length) WU_STATE.sub = WU_STATE.subs[0].sub;
          renderWarmupPane(false);
          // 批量里已经带回了帖子 → 直接用, 不再多打一次往返; 否则按老路拉一次。
          if (r0.thr && r0.thr.ok) {
            wuApplyThreads(r0.thr);
          } else if (WU_STATE.sub && !WU_STATE.threads.length) {
            loadWarmupThreads(WU_STATE.sub);
          }
        });
      }
      return;
    }
    var pl = WU_STATE.plan || {};
    var pz = pl.progress || {};
    // 2026-09-23 (owner 贴回: 一屏全是「146 小时前」的老帖): 表头必须说清这份列表有多新 ——
    //   服务端回执带 freshness{new, age_min_after, err}, 三种状态都给一句人话。
    var fz = WU_STATE.fresh || {};
    var fzTxt = fz.err ? T('wu.freshErr')
      : (fz.new ? T('wu.freshNew', { n: fz.new })
        : (fz.age_min_after == null ? '' : T('wu.freshAge', { m: Math.round(fz.age_min_after) })));
    // 2026-09-23 (owner: "养号的帖子发出去会监控效果吗? 和触达那样"): 表头常驻一行效果 ——
    //   已发条数 / 存活率 / 累计赞数(≈karma)。数据来自 warmup_log 的 6 小时复查。
    var ef = pl.effect || {};
    var efTxt = ef.logged
      ? T('wu.effect', { n: ef.logged, a: (ef.alive_rate == null ? '—' : Math.round(ef.alive_rate * 100) + '%'), s: ef.score_sum || 0 })
      : T('wu.effectNone');
    var hd = paneHd(T('wu.title'), T('wu.sub'),
      '<span class="sync">' + esc(T('wu.today', { n: pz.today || 0 })) + '</span>' +
      '<span class="sync">' + esc(String(pl.tier_name || pl.tier || '')) + '</span>' +
      '<span class="sync" id="wu-effect" title="' + esc(T('wu.effectNote')) + '">' + esc(efTxt) + '</span>' +
      (fzTxt ? '<span class="sync" id="wu-fresh">' + esc(fzTxt) + '</span>' : '') +
      // 2026-09-24 (owner 选 A): 养号是一条订阅 → 能暂停也能**回来** (暂停期间不发帖单/不复查)
      '<button class="act quiet" id="wu-toggle">' +
      esc((pl.subscription && pl.subscription.active === false) ? T('wu.resume') : T('wu.pause')) +
      '</button>' +
      '<button class="act quiet" id="wu-recheck">' + esc(T('wu.recheck')) + '</button>' +
      '<button class="act quiet" id="wu-refresh">' + esc(T('wu.refresh')) + '</button>');
    var opts = WU_STATE.subs.map(function (s) {
      return '<option value="' + esc(s.sub) + '"' + (s.sub === WU_STATE.sub ? ' selected' : '') + '>' +
        esc('r/' + s.sub) + ' · ' + esc(T('wu.risk', { c: (s.comment_removal_rate == null ? '—' :
          Math.round(Number(s.comment_removal_rate) * 100) + '%') })) + '</option>';
    }).join('');
    var stg = WU_STATE.stage || 'todo';
    var stageOpts = [['todo', T('wu.stageTodo')], ['sent', T('wu.stageSent')], ['all', T('wu.stageAll')]]
      .map(function (x) {
        return '<option value="' + x[0] + '"' + (x[0] === stg ? ' selected' : '') + '>' + esc(x[1]) + '</option>';
      }).join('');
    var bar = hd + '<div class="flt"><select id="wu-sub">' + opts + '</select>' +
      '<select id="wu-stage">' + stageOpts + '</select></div>';
    // 2026-09-24: 养号订阅**已暂停**时只画暂停态 + 恢复入口 (服务端不发帖单, 界面也不该装作有货)
    if (WU_STATE.paused) {
      pane.innerHTML = bar + paneEmpty('⏸', T('wu.pausedTitle'),
        WU_STATE.pausedNote || T('wu.pausedHint'), '', '');
      bindWarmup(pane);
      return;
    }
    // 「已发」页 = 监控名单 (服务端 vibe_warmup_logged): 每条评论现在活着吗、拿到几个赞、复查过几次
    if (stg === 'sent') {
      if (WU_STATE.sent == null) {
        pane.innerHTML = bar + paneEmpty('◌', T('wu.loading'), '');
        bindWarmup(pane);
        loadWarmupSent();
        return;
      }
      var its = WU_STATE.sent.items || [];
      if (!its.length) {
        pane.innerHTML = bar + paneEmpty('◎', T('wu.sentEmpty'), T('wu.sentEmptyHint'), '', '');
        bindWarmup(pane);
        return;
      }
      pane.innerHTML = bar + its.map(wuSentCardHtml).join('');
      bindWarmup(pane);
      return;
    }
    var effBlock = warmupEffectHtml(pl.effect || {});
    var list = WU_STATE.threads.filter(function (d) {
      return stg === 'all' ? true : !d.logged;
    });
    if (!list.length) {
      pane.innerHTML = bar + effBlock + paneEmpty('◌', T('wu.pickSub'), T('wu.pickSubHint'), '', '');
      bindWarmup(pane);
      return;
    }
    pane.innerHTML = bar + effBlock + list.map(function (d) {
      var age = d.created_utc ? Math.max(0, Math.round((Date.now() / 1000 - Number(d.created_utc)) / 3600)) : null;
      return '<div class="lead u-opacity-_94" data-wu="' + esc(d.post_id) + '">' +
        '<div class="lead-main"><div class="lead-top">' +
        '<span class="lead-sub">r/' + esc(WU_STATE.sub) + '</span>' +
        (d.flair ? '<span class="mi meta-kw">' + esc(String(d.flair)) + '</span>' : '') +
        '<span class="mi meta-kw">▲ ' + esc(String(d.score || 0)) + '</span>' +
        '<span class="mi meta-kw">💬 ' + esc(String(d.comments_count == null ? 0 : d.comments_count)) + '</span>' +
        (age == null ? '' : '<span class="mi meta-kw">' + esc(T('wu.hoursAgo', { n: age })) + '</span>') +
        '</div>' +
        '<div class="lt"><a href="' + esc(d.url || '#') + '" target="_blank" rel="noopener">' +
        esc(String(d.title || '(untitled)')) + '</a></div>' +
        // 2026-09-23 (owner): 与触达**同构** —— 有草稿就「复制草稿」(主), 没草稿才给「取任务书」
        //   (任务书是给 agent 的, 不该让用户复制任务书)。
        '<div class="card-acts">' +
        (d.draft
          ? '<button class="act" data-wu-copy="' + esc(d.post_id) + '">' + esc(T('wu.copyDraft')) + '</button>'
          : '<button class="act quiet" data-wu-book="' + esc(d.post_id) + '">' + esc(T('wu.taskBook')) + '</button>') +
        '<button class="act quiet" data-wu-refs="' + esc(d.post_id) + '">' + esc(T('wu.refs')) + '</button>' +
        '<button class="act quiet' + (d.logged ? ' on' : '') + '" data-wu-log="' + esc(d.post_id) + '">' +
          esc(wuLoggedLabel(d)) + '</button>' +
        (d.draft ? '<div class="mi u-margin-top-5px">' + esc(String(d.draft).slice(0, 220)) + '</div>' : '') +
        '</div>' + outRefsHtml((WU_STATE.refs || {})[String(d.post_id)]) + '</div></div>';
    }).join('');
    bindWarmup(pane);
  }

  function wuStateTxt(st) {
    return st === 'alive' ? T('wu.stateAlive')
      : st === 'removed' ? T('wu.stateRemoved')
        : st === 'self_deleted' ? T('wu.stateSelf')
          : T('wu.stateUnknown');
  }

  // 已发清单的一张卡 = 「这条评论现在怎么样」: 状态 + 赞数(≈karma) + 有人回 + 复查次数 + 草稿原文。
  //   没有 comment_id 的行明确标「查不了证」并告诉用户怎么补 (再点一次「我已发」粘链接)。
  // 2026-09-24 (owner: "把养号效果接进订阅侧仪表盘, 让养号值不值一眼可见"):
  //   效果卡 = 发了多少 / 存活率 / 累计赞(≈karma) / 有人回 + 分社区 top3 + **最好的几条**(可点开)。
  //   数据 = vibe_warmup_subs 回执里的 effect (服务端零外部请求, 全部来自 6 小时复查的台账)。
  function warmupEffectHtml(eff) {
    eff = eff || {};
    if (eff.error) return '';        // 服务端给了错误就不画卡 (不把原始错误文案端给用户)
    if (!eff.logged) return '';
    var ar = (eff.alive_rate == null ? '—' : Math.round(eff.alive_rate * 100) + '%');
    var chips = [
      T('wu.effPosted', { n: eff.logged }),
      T('wu.effAlive', { p: ar }),
      T('wu.effKarma', { k: eff.score_sum || 0 }),
      T('wu.effReplies', { n: eff.replies_sum || 0 })
    ].map(function (x) { return '<span class="mi meta-kw">' + esc(x) + '</span>'; }).join('');
    var subs = (eff.by_sub || []).slice(0, 3).map(function (b) {
      return 'r/' + String(b.sub || '') + ' ▲' + (b.score_sum || 0) + '/' + (b.n || 0);
    }).join(' · ');
    var best = (eff.best || []).slice(0, 3).map(function (b) {
      var label = esc('r/' + String(b.sub || '') + ' ▲' + (b.score || 0) +
                      (b.replies_n ? ' 💬' + b.replies_n : ''));
      return '<span class="mi meta-kw">' +
        (b.permalink ? '<a href="' + esc(b.permalink) + '" target="_blank" rel="noopener">' + label + '</a>'
                     : label) + '</span>';
    }).join(' ');
    return '<div class="lead u-opacity-_94"><div class="lead-main"><div class="lead-top">' +
      '<span class="lead-sub">' + esc(T('wu.effTitle')) + '</span>' + chips + '</div>' +
      (subs ? '<div class="mi">' + esc(T('wu.effBySub')) + ' ' + esc(subs) + '</div>' : '') +
      (best ? '<div class="mi u-margin-top-5px">' + esc(T('wu.effBest')) + ' ' + best + '</div>' : '') +
      '<div class="mi">' + esc(T('wu.effectNote')) + '</div>' +
      '</div></div>';
  }

  function wuSentCardHtml(it) {
    var st = String(it.state || '');
    var sc = (it.score == null ? 0 : it.score);
    return '<div class="lead u-opacity-_94">' +
      '<div class="lead-main"><div class="lead-top">' +
      '<span class="lead-sub">r/' + esc(String(it.sub || '')) + '</span>' +
      (it.monitored ? '<span class="mi meta-kw">' + esc(wuStateTxt(st)) + '</span>'
        : '<span class="mi meta-kw">' + esc(T('wu.unmonitored')) + '</span>') +
      '<span class="mi meta-kw">▲ ' + esc(String(sc)) + '</span>' +
      '<span class="mi meta-kw">💬 ' + esc(String(it.replies_n == null ? 0 : it.replies_n)) + '</span>' +
      '<span class="mi meta-kw">' + esc(T('wu.checkedN', { n: it.checks_n || 0 })) + '</span>' +
      '<span class="mi meta-kw">' + esc(String(it.declared_at || '')) + '</span>' +
      '</div>' +
      '<div class="lt"><a href="' + esc(it.url || '#') + '" target="_blank" rel="noopener">' +
      esc(String(it.title || it.post_id || '')) + '</a></div>' +
      '<div class="card-acts">' +
      (it.permalink ? '<a class="act quiet" href="' + esc(it.permalink) + '" target="_blank" rel="noopener">' +
        esc(T('wu.openComment')) + '</a>' : '') +
      (it.monitored ? '' : '<span class="mi">' + esc(T('wu.linkHint')) + '</span>') +
      (it.draft ? '<div class="mi u-margin-top-5px">' + esc(String(it.draft).slice(0, 220)) + '</div>' : '') +
      '</div></div></div>';
  }

  function loadWarmupSent() {
    if (WU_STATE.sentBusy) return;
    WU_STATE.sentBusy = true;
    call('vibe_warmup_logged', { sub: WU_STATE.sub || '', days: 30, limit: 50 }).then(function (r) {
      WU_STATE.sentBusy = false;
      WU_STATE.sent = (r && r.data) || { items: [] };
      renderWarmupPane(false);
    }).catch(function () {
      WU_STATE.sentBusy = false;
      WU_STATE.sent = { items: [] };
      renderWarmupPane(false);
    });
  }

  // 2026-09-23: 已发的卡片直接显示"这条现在怎么样" (存活/被删 + 拿到几个赞) —— 与触达的
  //   存活徽章同构; 没 id 的记账只能是"已记录"(查不了证)。
  function wuLoggedLabel(d) {
    if (!d.logged) return T('wu.markDone');
    var st = d.logged_state === 'alive' ? T('wu.stateAlive')
      : d.logged_state === 'removed' ? T('wu.stateRemoved')
        : d.logged_state === 'self_deleted' ? T('wu.stateSelf')
          : (d.logged_state ? T('wu.stateUnknown') : '');
    var sc = (d.logged_score == null || d.logged_score <= 0) ? '' : (' +' + d.logged_score);
    return T('wu.loggedBadge') + (st ? (' · ' + st) : '') + sc;
  }

  // 2026-09-23 (owner: 一屏全是 146 小时前的老帖): 服务端现在**先拉最新帖**再返回;
  //   force=true (点「刷新」) 跳过 TTL, 一定要去拉一次。
  // 2026-09-24 (§3.44): 帖子的**落地逻辑抽成一处** —— 单独拉 (loadWarmupThreads) 与批量读
  //   (vibe_bundle 带回的 thr) 走同一段, 免得出现两套状态写法。
  function wuApplyThreads(r) {
    var d = (r && r.data) || {};
    // 2026-09-24: 养号订阅被暂停时服务端回 paused=true + note —— 界面照样要有"恢复"入口,
    //   所以这里只记状态并让 renderWarmupPane 画暂停态 (而不是空列表)。
    WU_STATE.paused = !!d.paused;
    WU_STATE.pausedNote = d.note || '';
    if (d.subscription) {
      var _pl = WU_STATE.plan || {};
      _pl.subscription = d.subscription;
      WU_STATE.plan = _pl;
    }
    WU_STATE.threads = (d.posts || d.items || []).slice(0, 20);
    WU_STATE.fresh = d.freshness || null;
    WU_STATE.at = Date.now();
    renderWarmupPane(false);
  }

  function loadWarmupThreads(sub, force) {
    var pane = $('warmup-pane');
    WU_STATE.threads = [];
    if (pane) pane.innerHTML = paneHd(T('wu.title'), T('wu.sub'), '') + paneEmpty('◌', T('wu.scanning'), '');
    call('vibe_warmup_threads', { sub: sub, limit: 20, order: 'new', force: !!force })
      .then(wuApplyThreads).catch(function () {
        WU_STATE.threads = [];
        renderWarmupPane(false);
        toast(T('wu.fail'), 'err');
      });
  }

  function bindWarmup(pane) {
    var sel = $('wu-sub');
    if (sel) sel.addEventListener('change', function () {
      WU_STATE.sub = sel.value; WU_STATE.threads = []; WU_STATE.sent = null;
      if (WU_STATE.stage === 'sent') loadWarmupSent(); else loadWarmupThreads(sel.value);
    });
    var sg = $('wu-stage');
    if (sg) sg.addEventListener('change', function () {
      WU_STATE.stage = sg.value;
      if (sg.value === 'sent') { WU_STATE.sent = null; renderWarmupPane(false); }
      else renderWarmupPane(false);
    });
    var tg = $('wu-toggle');
    if (tg) tg.addEventListener('click', function () {
      var sub = (WU_STATE.plan || {}).subscription || {};
      var on = sub.active !== false;          // 现在是"开着" → 点它就是暂停
      tg.disabled = true;
      tg.textContent = T('wu.toggling');
      call('vibe_warmup_status', { enabled: !on }).then(function (r) {
        if (!r || !r.ok) { toast(VibeLang.srv(r, T('common.error')), 'err'); }
        else { toast(on ? T('wu.paused') : T('wu.resumed'), 'ok'); }
        WU_STATE.plan = null; WU_STATE.threads = []; WU_STATE.paused = false;
        renderWarmupPane(true);
        if (!on && WU_STATE.sub) loadWarmupThreads(WU_STATE.sub, false);
      }).catch(function (e) {
        toast((e && e.message) || T('common.error'), 'err');
        renderWarmupPane(false);
      });
    });
    var rc = $('wu-recheck');
    if (rc) rc.addEventListener('click', function () {
      rc.textContent = T('wu.rechecking');
      call('vibe_warmup_subs', { recheck: true }).then(function (r) {
        var d = (r && r.data) || {};
        WU_STATE.plan = d;
        var rn = (d.rechecked || {}).checked || 0;
        toast(T('wu.rechecked', { n: rn, a: (d.rechecked || {}).alive || 0, r: (d.rechecked || {}).removed || 0 }), 'ok');
        renderWarmupPane(false);
        if (WU_STATE.sub) loadWarmupThreads(WU_STATE.sub, false);
      }).catch(function () { toast(T('wu.fail'), 'err'); });
    });
    var rf = $('wu-refresh');
    if (rf) rf.addEventListener('click', function () {
      // 刷新 = 重新拉清单 + **强制重拉最新帖** (否则 TTL 内只回旧快照)
      WU_STATE.plan = null; WU_STATE.threads = []; renderWarmupPane(true);
      if (WU_STATE.sub) loadWarmupThreads(WU_STATE.sub, true);
    });
    pane.querySelectorAll('[data-wu-book]').forEach(function (b) {
      b.addEventListener('click', function () { warmupTaskBook(b.getAttribute('data-wu-book')); });
    });
    pane.querySelectorAll('[data-wu-log]').forEach(function (b) {
      b.addEventListener('click', function () { warmupMarkDone(b.getAttribute('data-wu-log')); });
    });
    pane.querySelectorAll('[data-wu-refs]').forEach(function (b) {
      b.addEventListener('click', function () { warmupShowRefs(b.getAttribute('data-wu-refs')); });
    });
    pane.querySelectorAll('[data-wu-copy]').forEach(function (b) {
      b.addEventListener('click', function () {
        var id = b.getAttribute('data-wu-copy');
        var t = null;
        (WU_STATE.threads || []).forEach(function (x) { if (String(x.post_id) === String(id)) t = x; });
        if (t && t.draft) { outCopy(t.draft); }   // 与触达的「复制草稿」同款 (含 toast)
      });
    });
  }

  function warmupTaskBook(postId) {
    var t = null;
    (WU_STATE.threads || []).forEach(function (x) { if (String(x.post_id) === String(postId)) t = x; });
    if (!t) return;
    call('vibe_warmup_prompt', { sub: WU_STATE.sub, post_id: t.post_id,
      title: t.title || '', body: t.body || '' }).then(function (r) {
      var txt = ((r || {}).data || {}).prompt || '';
      if (!txt) { toast(T('wu.fail'), 'err'); return; }
      outCopy(txt, true);
      toast(T('wu.bookCopied'));
    }).catch(function () { toast(T('wu.fail'), 'err'); });
  }

  // 2026-09-23: 「看参考」= 该帖/同类帖的最高赞回复 (学真人语气; 不抄内容)
  function warmupShowRefs(postId) {
    var t = null;
    (WU_STATE.threads || []).forEach(function (x) { if (String(x.post_id) === String(postId)) t = x; });
    if (!t) return;
    call('vibe_warmup_prompt', { sub: WU_STATE.sub, post_id: t.post_id,
      title: t.title || '', body: t.body || '' }).then(function (r) {
      var refs = ((r || {}).data || {}).refs || [];
      WU_STATE.refs[String(postId)] = refs;
      renderWarmupPane(false);
      if (!refs.length) toast(T('wu.refsEmpty'));
    }).catch(function () { toast(T('wu.fail'), 'err'); });
  }

  // 2026-09-23 (owner 实测踩到): 这个框原来收的是"评论正文", 他粘的是**评论链接** →
  //   链接被存成 draft、comment_id 空 ⇒ 没进监控、界面上看不到任何状态。
  //   现在这个框收**链接**(或 comment_id): 服务端解析出 id + 帖 id 并当场查存活; 草稿它自己有。
  function warmupMarkDone(postId) {
    var txt = window.prompt(T('wu.linkPh'), '');
    if (txt == null) return;
    var s = String(txt || '').trim();
    if (!s) {
      if (!window.confirm(T('wu.noLinkConfirm'))) return;
    }
    call('vibe_warmup_log', { sub: WU_STATE.sub, post_id: String(postId), comment_id: s })
      .then(function (r) {
        if (r && r.ok) {
          var d = (r.data || {});
          if ((d.monitor || {}).enabled) {
            toast(T('wu.monitored', { st: wuStateTxt(String(d.state || '')), sc: (d.score == null ? 0 : d.score) }), 'ok');
          } else {
            // 没解析出 id: 明说"查不了证", 别让用户以为在监控
            toast(T('wu.notMonitored'), 'err');
          }
          WU_STATE.sent = null;
          if (WU_STATE.stage === 'sent') loadWarmupSent(); else loadWarmupThreads(WU_STATE.sub, false);
        } else {
          toast((r && r.error) || T('wu.fail'), 'err');
        }
      }).catch(function () { toast(T('wu.fail'), 'err'); });
  }

  function relPageBar(allLen) {
    var _tot = Number((state.curStats && state.curStats.delivered) || allLen);
    var _pages = Math.max(1, Math.ceil(_tot / REL_PAGE));
    var _p = Math.min(Math.max(1, Number(state.relPage || 1)), _pages);
    return '<div class="flt rel-pg" id="relPg">' +
      '<button class="flt-btn" id="rel-prev"' + (_p <= 1 ? ' disabled' : '') + '>' +
        esc(T('rel.prev')) + '</button>' +
      '<span class="sync">' + esc(T('rel.pageOf', { p: _p, n: _pages, total: _tot })) + '</span>' +
      '<button class="flt-btn" id="rel-next"' + (_p >= _pages ? ' disabled' : '') + '>' +
        esc(T('rel.next')) + '</button></div>';
  }

  function relMoreBar(allLen) {
    var _ordNow = state.relOrder || 'new';
    return '<button class="flt-btn" id="rel-sort">' +
        esc(_ordNow === 'old' ? T('rel.sortOld') : T('rel.sortNew')) + '</button>';
  }

  function renderRelatedPane() {
    var pane = $('related-pane');
    if (!pane) return;
    // 2026-09-06 A (§2.2): 加载中/失败态 — 不伪装成"空"
    // 2026-09-12 P2: 加载中给骨架屏 (不是一行"加载中"文字), 头部始终在位
    if (state.wbDelState === 'loading') {
      pane.innerHTML = paneHd(T('rel.title'), '') + skRows(3);   // 骨架态同样不带说明句
      return;
    }
    if (state.wbDelState === 'err') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loadErr')) + '</b>' +
        '<div class="u-margin-top-8px"><button class="btn ghost sm" id="wb-retry-del">' +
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
    // ── 阶段模型 (2026-09-22 重设计 §3 + 2026-09-23 §3.14): 一条线索只有一个阶段 ──
    //   待处理 → 待确认 → 不宜回 → 已发出 → 已回复 → 已结束; 全部由**行内事实**派生
    //   (服务端零语义)。**单一来源** = relStageOf —— 卡片动作与筛选若各写一套必然漂移。
    var _stage = relStageOf;
    var STAGES = [['pending', T('rel.stPending')], ['declared', T('rel.stDeclared')],
                  ['skip', T('rel.stSkip')],
                  ['sent', T('rel.stSent')], ['replied', T('rel.stReplied')],
                  ['done', T('rel.stDone')]];
    var flt = state.relStage || 'pending';                        // 默认落「待处理」
    var _match = function (d, v) { return _stage(d) === v; };
    // 计数**同源**: 只用服务端全量 counts (页内数字不上屏 —— 否则出现 100 vs 664 并存)
    var _sc = state.relCounts || {};
    var _num = function (k) { return (_sc[k] == null ? null : Number(_sc[k])); };
    var _allN = _num('all');
    var cnt = function (v) {
      if (_allN == null) return all.filter(function (d) { return _match(d, v); }).length;
      var _done = (_num('valid') || 0) + (_num('invalid') || 0) + (_num('contacted') || 0);
      var _sent = _num('sent') || 0;
      var _rep = _num('replied') || 0;
      var _skip = _num('skip') || 0;
      var _dec = _num('declared') || 0;                          // 已声明未确认
      if (v === 'skip') return _skip;
      if (v === 'declared') return _dec;
      if (v === 'replied') return _rep;
      if (v === 'sent') return Math.max(0, _sent - _rep);
      if (v === 'done') return _done;
      // 待处理 = 其余 (含声明过的要扣掉 —— 否则"待确认"的条数会在两处重复计数)
      return Math.max(0, _allN - _skip - _sent - _done - _dec);
    };
    // 2026-09-12 P2: 头部统一 (标题 + 说明 + 服务端/本会话同步 + 刷新)
    // 2026-09-22 (owner: "为什么要有这行说明, 以及需要一个手动刷新按钮?"):
    //   ① 副标题那句说明**与界面重复** (阶段 chip + 建议徽章已经把"这是什么"讲完了) ——
    //      从头部删掉, 改为标题的 title 提示 (悬停可见, 不占版面)。
    //   ② 刷新按钮**仍然必要**: 列表按会话缓存 (F5 不重拉), 而服务端侧会**自动**变化
    //      (runner 每 30 分钟补草稿 / 其他端标记) → 需要一个"重取服务端真相"的出口。
    //      但它不该是一个无信息的按钮: 标签带**数据年龄**(刷新 · 2 分钟前), 用户能自己判断该不该点。
    var _age = function () {
      var at = Number(state.relFetchedAt || 0);
      if (!at) return '';
      var s2 = Math.max(0, Math.floor((Date.now() - at) / 1000));
      if (s2 < 60) return T('rel.agoSec', { n: s2 });
      if (s2 < 3600) return T('rel.agoMin', { n: Math.floor(s2 / 60) });
      return T('rel.agoHour', { n: Math.floor(s2 / 3600) });
    };
    var hd = paneHd(T('rel.title'), '',
      '<span class="sync">' + esc(T('rel.pendingN', { n: all.filter(function (d) {
        return !d.outreach_comment_id || !d.outreach_state || d.outreach_state === 'unknown';
      }).length })) + '</span>' +
      outStatsHtml() +
      // 2026-09-22 (owner: "server 664 · this session 100" 与"已加载 N/共 total"重复):
      //   相关线索面板只留 Refresh —— 同步口径由下面的"已加载 N / 共 total"承担。
      '<button class="act quiet" id="rel-refresh" title="' + esc(T('rel.sub')) + '">' +
        esc(T('rel.refreshAgo', { ago: _age() })) + '</button>');
    // 2026-09-24: 效果卡挂在这里 (bar 被"空列表/筛选空/有列表"三条路径共用 → 一处插入全都有)
    var bar = hd + outEffectHtml() + '<div class="flt" id="relFlt">' + STAGES.map(function (c) {
      return '<button class="flt-btn' + (flt === c[0] ? ' on' : '') + '" data-f="' + c[0] + '">' +
        esc(c[1]) + ' <i>' + cnt(c[0]) + '</i></button>';
    }).join('') + relMoreBar(all.length) + '</div>';
    if (!all.length) {
      pane.innerHTML = bar + paneEmpty('✓', T('lead.deliveredEmpty'), T('recycle.relHint'),
        '', '<button class="act" id="rel-go-pending">' + esc(T('rel.goPending')) + '</button>');
      bindRelFilter(pane);
      bindPaneRefresh('rel-refresh', function () { var s = state.curSub; if (s) loadDelivered(s.id); });
      var gp = $('rel-go-pending');
      if (gp) gp.addEventListener('click', function () { setWbTab('pending'); });
      updateWbTabCounts();
      return;
    }
    var rows = all.filter(function (d) { return _match(d, flt); });
    if (!rows.length) {
      // 2026-09-23 (owner 实测): **chip 是服务端全量计数, 列表只是"本页"** —— 分页下两者
      //   必然不一致: sub 355 唯一那条"待确认"是最老的一行 (ts 09-07, 共 695 行), 落在
      //   **第 7 页**, 于是 tab 空着而 chip 写着 1, 看起来像数据丢了。这里把事实说清,
      //   并给一个**自动翻页查找**的按钮 (找完就停, 不无脑刷满读桶)。
      var _allN2 = Number((state.relCounts && state.relCounts.all) || all.length);
      var _pages2 = Math.max(1, Math.ceil(_allN2 / REL_PAGE));
      var _p2 = Math.min(Math.max(1, Number(state.relPage || 1)), _pages2);
      var _sc2 = state.relScan;
      var _hint = '', _act = '';
      if (_sc2 && _sc2.stage === flt) {
        _hint = T('rel.scanning', { p: _sc2.page, n: _sc2.pages });
      } else if (state.relScanMiss === flt) {
        _hint = T('rel.scanMiss', { n: cnt(flt) });
        _act = '<button class="act" id="rel-scan">' + esc(T('rel.scanAgain')) + '</button>';
      } else if (cnt(flt) > 0) {
        _hint = T('rel.notOnPage', { n: cnt(flt), p: _p2, m: _pages2 });
        _act = '<button class="act" id="rel-scan">' + esc(T('rel.scan')) + '</button>';
      }
      pane.innerHTML = bar + paneEmpty('✓', T('rel.filterEmpty'), _hint, '', _act);
      bindRelFilter(pane);
      bindPaneRefresh('rel-refresh', function () {
        var s = state.curSub; if (s) { state.relScanMiss = null; loadDelivered(s.id); }
      });
      var _sb = $('rel-scan');
      if (_sb) _sb.addEventListener('click', function () { relScanStage(flt); });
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
      var kwLbl = kwTypeLabel(kwType);
      var kwDotCls = kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail');
      var bodyPreview = d.body ? String(d.body).slice(0, 200) : '';
      var sc = d.score != null ? Number(d.score) : null;
      return '<div class="lead u-opacity-_94" data-id="' + d.id + '">' +
        '<div class="lead-main">' +
        '<div class="lead-top">' +
        '<span class="lead-sub">' + subLabel(d.subreddit) + '</span>' +
        outChipHtml(d) +
        (ocTag ? '<span class="u-margin-left-auto">' + ocTag + '</span>' : '') +
        '</div>' +
        '<div class="lt" data-id="' + d.id + '" title="' + esc(d.title || '') + '">' + esc(d.title || '(untitled)') + '</div>' +
        (reason ? '<div class="u-margin-top-03f1ec"><b>' + esc(T('lead.reason')) + ':</b> ' + esc(reasonText(reason)) + '</div>' : '') +
        (bodyPreview ? '<p class="lead-body u-margin-top-5px">' + esc(bodyPreview) + '</p>' : '') +
        outAdviceHtml(d) +
        '<div class="lead-meta">' +
        '<span class="mi meta-kw"><span class="kwdot ' + kwDotCls + '"></span>' + esc(kwLbl) + '</span>' +
        (d.kw ? '<span class="mi meta-kw">' + esc(T('kwmgr.kw')) + ': <b>' + esc(d.kw) + '</b></span>' : '') +
        (sc != null ? '<span class="mi">' + esc(T('lead.score')) + ': <b>' + sc + '</b></span>' : '') +
        (d.delivered_at ? '<span class="mi">' + esc(T('lead.delivered')) + ': <b>' + esc(fmt(d.delivered_at)) + '</b></span>' : '') +
        '</div>' +
        // 统一动作行 (2026-09-12): 状态动作在中性 .act 上, 选中态 = 主色; 导航统一放右侧
        // 2026-09-22 (S4, owner 已批): 动作**按阶段裁剪**, 主动作 = 复制草稿。
        //   待处理 → 复制草稿/取建议; 已发出/已回复 → 标记结果; 不宜回/已结束 → 只读。
        '<div class="card-acts">' + relCardActs(d, oc) +
        (d.url ? '<span class="nav"><a class="act quiet" href="' + esc(normUrl(d.url)) +
          '" target="_blank" rel="noopener">' + esc(T('lead.openReddit')) + '</a></span>' : '') +
        '</div>' +
        '</div></div>';
    }).join('') + relPageBar(all.length);   // S3: 翻页条在列表底部
    pane.querySelectorAll('[data-out-link]').forEach(function (b) {
      b.addEventListener('click', function () { relConfirmLink(Number(b.getAttribute('data-out-link'))); });
    });
    pane.querySelectorAll('[data-out-check]').forEach(function (b) {
      b.addEventListener('click', function () { relCheckNow(Number(b.getAttribute('data-out-check'))); });
    });
    pane.querySelectorAll('.oc-valid').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'valid'); });
    });
    pane.querySelectorAll('.oc-contact').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'contacted'); });
    });
    pane.querySelectorAll('.oc-invalid').forEach(function (b) {
      b.addEventListener('click', function () { markDelivered(Number(b.getAttribute('data-id')), 'invalid'); });
    });
    // 标题/详情按钮 → 详情抽屉 (正文来自 lead_pool, 展示完整)
    pane.querySelectorAll('.lt, .act-detail').forEach(function (n) {
      n.addEventListener('click', function () {
        var id = Number(n.getAttribute('data-id'));
        var found = null;
        state.deliveredHist.forEach(function (x) { if (x.id === id) found = x; });
        if (found) openDeliveredDetail(found);
      });
    });
    bindRelFilter(pane);
    bindRelAdvice(pane);   // P2: 触达建议已合并进本 tab (不再有独立「触达」tab)
    bindPaneRefresh('rel-refresh', function () { var s = state.curSub; if (s) loadDelivered(s.id); });
    updateWbTabCounts();
  }

  // 2026-09-06: 标记状态筛选条绑定 (全部/有效/已触达/无效/未处理)
  // 2026-09-23: 某个阶段的 chip 有数、本页却没有 → 逐页往后找 (找到就停在那一页)。
  //   为什么不做服务端筛选: owner 定过「不把阶段计算搬到服务端」(§10), 阶段是前端从行内
  //   事实派生的; 所以这里只做**客户端翻页**, 并且找完即停, 避免把读桶刷满。
  async function relScanStage(v) {
    var s = state.curSub;
    if (!s) return;
    var _allN = Number((state.relCounts && state.relCounts.all) || state.deliveredHist.length);
    var pages = Math.max(1, Math.ceil(_allN / REL_PAGE));
    state.relScanMiss = null;
    state.relScan = { stage: v, page: 1, pages: pages };
    renderRelatedPane();
    for (var p = 2; p <= pages; p++) {
      state.relScan = { stage: v, page: p, pages: pages };
      await loadDelivered(s.id, false, { offset: (p - 1) * REL_PAGE });
      var hit = (state.deliveredHist || []).some(function (d) { return relStageOf(d) === v; });
      if (hit) {
        state.relPage = p;
        state.relScan = null;
        renderRelatedPane();
        toast(T('rel.foundPage', { p: p }));
        return;
      }
    }
    state.relPage = 1;
    state.relScan = null;
    state.relScanMiss = v;
    await loadDelivered(s.id, false, { offset: 0 });
  }

  // 2026-09-23: 待确认 → 立刻核对一次 (走 vibe_outreach_sent: 服务端去目标帖里找你的评论)。
  //   找到 → 计数从 declared 挪到 sent (前端就地同步); 没找到 → 老实告诉用户还没找到。
  async function relCheckNow(did) {
    try {
      var r = await call('vibe_outreach', { what: 'log', action: 'sent', delivered_id: Number(did) });
      var s = state.curSub;
      if (r && r.found) {
        var c = state.relCounts;
        if (c) {
          if (Number(c.declared || 0) > 0) c.declared = Number(c.declared) - 1;
          c.sent = Number(c.sent || 0) + 1;
        }
        toast(T('rel.checkFound'));
        if (s) loadDelivered(s.id, false, { offset: (Math.max(1, Number(state.relPage || 1)) - 1) * REL_PAGE });
      } else {
        toast(T('rel.checkMiss'));
      }
    } catch (e) { toast(T('rel.checkMiss'), 'err'); }
  }

  // 2026-09-23 (owner: "是的"): 回复被 Reddit 删掉 → 档案里作者变 `[deleted]` → 按用户名
  //   永远认不出。唯一可靠的是用户贴出回复链接, 服务端按 comment_id 查证 (在不在档案、
  //   是否挂在这条帖下), 成立才登记为「已发出」。
  // 2026-09-23 (§3.20): 版块风险闸门 —— 账号"冷"(karma<50 或 年龄<30 天) 且该版块
  //   评论移除率 ≥15% 时, 复制草稿前要用户自己确认一次 (默认取消)。
  //   为什么是"确认"而不是"禁止": 服务端只给证据, 发不发由人判 (但必须让他看见风险)。
  function relColdRiskOk(d) {
    var rate = Number(d && d.sub_removal_rate);
    if (!(rate >= 0.15)) return true;
    var k = PROFILE.karma, a = PROFILE.age;
    var cold = (k == null || Number(k) < 50) || (a == null || Number(a) < 30);
    if (!cold) return true;
    return window.confirm(T('rel.riskConfirm', {
      sub: subLabel(d.subreddit), rate: Math.round(rate * 100) }));
  }

  function relConfirmLink(did) {
    var url = window.prompt(T('rel.linkPrompt'));
    if (!url) return;
    call('vibe_outreach', { what: 'log', action: 'confirm', delivered_id: Number(did), permalink: String(url).trim() })
      .then(function (r) {
        if (r && r.confirmed) {
          var c = state.relCounts;
          if (c) {
            if (Number(c.declared || 0) > 0) c.declared = Number(c.declared) - 1;
            c.sent = Number(c.sent || 0) + 1;
          }
          toast(T('rel.linkOk'));
          var s = state.curSub;
          if (s) loadDelivered(s.id, false, { offset: (Math.max(1, Number(state.relPage || 1)) - 1) * REL_PAGE });
        } else {
          // R14: 服务端错误串一律走 VibeLang.srv; note 是服务端的**人话说明**(不是错误)
          toast((r && r.note) ? r.note : VibeLang.srv(r, T('rel.linkBad')), 'err');
        }
      }, function () { toast(T('rel.linkBad'), 'err'); });
  }

  function bindRelFilter(pane) {
    if (!pane) return;
    var btns = pane.querySelectorAll('#relFlt .flt-btn');
    for (var i = 0; i < btns.length; i++) {
      (function (b) {
        b.addEventListener('click', function () {
          state.relStage = b.getAttribute('data-f') || 'pending';
    state.relScanMiss = null;      // 换阶段清掉"上次扫完没找到"的标记
          state.relPage = 1;                 // 换阶段回到第 1 页
          renderRelatedPane();
        });
      })(btns[i]);
    }
    // 2026-09-22: 时间排序 (新→旧 / 旧→新) + 分页「加载更多」
    var sb = pane.querySelector('#rel-sort');
    if (sb) sb.addEventListener('click', function () {
      var s2 = state.curSub;
      if (!s2) return;
      var next = (state.relOrder === 'old') ? 'new' : 'old';
      state.relOrder = next;
      state.relPage = 1;                     // 换序回到第 1 页 (否则页码与内容会错位)
      loadDelivered(s2.id, false, { order: next, offset: 0 });   // 换序必须从第 0 页重拉
    });
    // 页式翻页: 换页 = 整页替换 (不是追加) —— 队列语义下用户要的是"这一页处理完再翻页"
    var pb = pane.querySelector('#rel-prev');
    if (pb) pb.addEventListener('click', function () {
      var s3 = state.curSub;
      if (!s3 || state.relPage <= 1) return;
      state.relPage = Number(state.relPage || 1) - 1;
      loadDelivered(s3.id, false, { offset: (state.relPage - 1) * REL_PAGE });
    });
    var nb = pane.querySelector('#rel-next');
    if (nb) nb.addEventListener('click', function () {
      var s4 = state.curSub;
      if (!s4) return;
      state.relPage = Number(state.relPage || 1) + 1;
      loadDelivered(s4.id, false, { offset: (state.relPage - 1) * REL_PAGE });
    });
  }

  function openDeliveredDetail(d) {
    var kwType = d.kw_type || 'tail';
    var kwLbl = kwTypeLabel(kwType);
    $('dTitle').textContent = d.title || '(untitled)';
    var ocTxt = d.outcome === 'valid' ? T('lead.outcomeValid')
      : d.outcome === 'invalid' ? T('lead.outcomeInvalid')
      : d.outcome === 'contacted' ? T('lead.outcomeContacted') : '';
    $('dBody').innerHTML =
      '<div class="u-display-1127fb">' +
      '<span class="tag sub">' + subLabel(d.subreddit) + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      (d.kw ? '<span class="tag sub">' + esc(T('kwmgr.kw')) + ': ' + esc(d.kw) + '</span>' : '') +
      (d.score != null ? '<span class="tag sub">' + esc(T('lead.score')) + ' ' + esc(d.score) + '</span>' : '') +
      (d.delivered_at ? '<span class="tag sub">' + esc(fmt(d.delivered_at)) + '</span>' : '') +
      (ocTxt ? '<span class="tag sub">' + esc(ocTxt) + '</span>' : '') +
      '</div>' +
      (d.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(d.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(d.url)) + '</a></div>' : '') +
      (d.reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body u-color-bde9ca">' + esc(reasonText(d.reason)) + '</pre>' : '') +
      '<div class="fld">' + esc(T('lead.body')) + '</div><pre class="body" id="dDelBody">' +
      (d.body ? esc(d.body) : esc(T('wb.loading'))) + '</pre>';
    openDrawer();
    // 2026-09-06: 列表不带全文 → 详情按需取 (vibe_delivered; 顺带记回访)
    if (!d.body && d.id) loadDeliveredBody(d);
  }

  // 2026-09-12: 取正文失败 ≠ 这条没有正文。
  //   以前两者都写"（无正文）", 于是"调用没命中交付行"(本地新插行的 id 还是
  //   lead_pool.id / 记录不存在 / 网络失败) 被伪装成"这条没正文" —— 这正是
  //   "Related 弹窗 body 都是空"看不出来的原因。现在分开: 失败显式说失败 + 给出路。
  function loadDeliveredBody(d) {
    call('vibe_delivered', { lead_id: d.id }).then(function (r) {
      var el = $('dDelBody');
      if (!el) return; // 抽屉已关
      if (!r || r.ok === false) { bodyFail(el, d); return; }
      var bd = (r.data && r.data.body) || '';
      el.textContent = bd || T('lead.noBody');
      if (bd) { d.body = bd; } // 供本次会话后续直接展示
    }).catch(function () {
      var el = $('dDelBody');
      if (el) bodyFail(el, d);
    });
  }

  // 取不到正文时的显式状态 + 出路: 拉权威列表 → 按 url 对准交付行 → 重开详情
  //   (本地插入的行 id 与交付行 id 不同空间; 同步后被服务器行替换, 即可取到正文)
  function bodyFail(el, d) {
    el.textContent = '';
    var wrap = document.createElement('span');
    wrap.className = 'u-display-1127fb';
    var msg = document.createElement('span');
    msg.className = 'u-color-muted';
    msg.textContent = T('lead.bodyFail');
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'act';
    btn.textContent = T('lead.bodySync');
    btn.addEventListener('click', async function () {
      btn.disabled = true;
      btn.textContent = T('common.loading');
      var s = state.curSub;
      if (s) { await loadDelivered(s.id); }
      var found = null;
      state.deliveredHist.forEach(function (x) {
        if (found === null && x.url && d.url && x.url === d.url) found = x;
      });
      if (found) { openDeliveredDetail(found); return; }
      btn.disabled = false;
      btn.textContent = T('lead.bodySync');
    });
    wrap.appendChild(msg);
    wrap.appendChild(btn);
    el.appendChild(wrap);
  }

  // 标记结果 — 2026-09-06 B (乐观 UI): 点击立即上屏 + 按钮禁用 (网络 ~1.2s
  // 后台飞), 失败回滚 + 提示 — 感知延迟趋零
  // 2026-09-22 (S5 收尾): 就地更新其实早就是乐观更新(先上屏再发请求), 缺的是**计数同步** ——
  //   标记之后 chip 上的数字不动, 看起来像"没生效"。这里在本地把 counts 挪一格
  //   (un ↔ valid/contacted/invalid), 成功后不回滚; 失败时反向挪回来。
  function relCountsShift(prev, next) {
    var c = state.relCounts;
    if (!c) return;
    var dec = function (v) { if (c[v] != null && Number(c[v]) > 0) c[v] = Number(c[v]) - 1; };
    var inc = function (v) { if (c[v] != null) c[v] = Number(c[v]) + 1; };
    if (!prev) dec('un'); else dec(prev);
    if (!next) inc('un'); else inc(next);
  }

  async function markDelivered(did, outcome) {
    var s = state.curSub;
    // 2026-09-12: 本地新插行的 id 是 lead_pool.id (不是交付行 id) → 直接标记会
    //   命中 0 行却弹"成功"(静默丢结果)。先拉权威列表, 按 url 对准交付行再标。
    var mine = null;
    state.deliveredHist.forEach(function (d) { if (d.id === did) mine = d; });
    if (mine && mine.local) {
      if (s) {
        await loadDelivered(s.id);
        var canon = null;
        state.deliveredHist.forEach(function (d) {
          if (canon === null && d.url && mine.url && d.url === mine.url) canon = d;
        });
        if (canon && !canon.local) { markDelivered(canon.id, outcome); return; }
      }
      toast(T('lead.bodyFail'), 'err');
      return;
    }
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
      var r = await call('vibe_leads', { mark: [{ lead_id: did, outcome: outcome }] });
      if (r && r.ok) {
        relCountsShift(prev, outcome);   // S5: chip 计数就地跟上 (无需刷新)
        renderRelatedPane();
        // F1 (2026-09-06): invalid → 源词降权信号已入队 (feedback_queued>0) —
        // 下次每日回灌 (consume_feedback) 落 avg_score
        toast(outcome === 'invalid' && (r.feedback_queued || 0) > 0
          ? T('lead.outcomeInvalidFb') : T('lead.outcomeOk'), 'ok');
        wbPersist(); // 2026-09-06 B
      } else {
        throw new Error(VibeLang.srv(r, 'bad resp'));
      }
    } catch (e) {
      // 失败回滚 — 仅当仍是同一订阅才回滚视图; 缓存镜像始终回滚 (原订阅)
      relCountsShift(outcome, prev);     // S5: 失败 → 计数挪回来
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
    // 2026-09-12 P2: 骨架屏 + 头部常驻 (与「相关线索」同一形状)
    if (state.wbRecState === 'loading') {
      pane.innerHTML = paneHd(T('rec.title'), T('rec.sub')) + skRows(3);
      return;
    }
    if (state.wbRecState === 'err') {
      pane.innerHTML = '<div class="empty"><b>' + esc(T('wb.loadErr')) + '</b>' +
        '<div class="u-margin-top-8px"><button class="btn ghost sm" id="wb-retry-rec">' +
        esc(T('wb.retry')) + '</button></div></div>';
      var rb2 = $('wb-retry-rec');
      if (rb2) rb2.addEventListener('click', function () {
        var s3 = state.curSub;
        if (s3) loadRejected(s3.id);
      });
      return;
    }
    var rows = state.recycled;
    var hdRec = paneHd(T('rec.title'), T('rec.sub'),
      syncHint((state.curStats && state.curStats.rejected) || 0, rows.length, 'rec-refresh'));
    if (!rows.length) {
      pane.innerHTML = hdRec + paneEmpty('♻', T('recycle.empty'), T('recycle.hint'));
      bindPaneRefresh('rec-refresh', function () { var s = state.curSub; if (s) loadRejected(s.id); });
      updateWbTabCounts();
      return;
    }
    pane.innerHTML = hdRec + '<div class="deliv-hd u-text-transform-f184b5">' +
      esc(T('recycle.head')) + ' — <span class="u-opacity-_7">' + esc(T('recycle.headNote')) + '</span></div>' +
      rows.map(function (l) {
        var kwType = l.kw_type || 'tail';
        var kwLbl = kwTypeLabel(kwType);
        var kwDotCls = kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail');
        var reason = l.reason || '';
        // 2026-09-06 A: 列表无全文 — 卡预览用后端 body_preview (220) 或本会话全文
        var bodyPreview = (l.body_preview || l.body || '').slice(0, 200);
        return '<div class="lead" data-id="' + l.id + '">' +
          '<div class="lead-main">' +
          '<div class="lead-top">' +
          '<span class="lead-sub">' + subLabel(l.subreddit) + '</span>' +
          '<span class="lead-raw u-margin-left-auto">✗ ' + esc(T('lead.irrelevant')) + ' · ' + l.score + '</span>' +
          '</div>' +
          '<div class="lt" data-id="' + l.id + '" title="' + esc(l.title || '') + '">' + esc(l.title || '(untitled)') + '</div>' +
          (reason ? '<div class="u-margin-top-03f1ec"><b>' + esc(T('lead.reason')) + ':</b> ' + esc(reasonText(reason)) + '</div>' : '') +
          (bodyPreview ? '<p class="lead-body u-margin-top-5px">' + esc(bodyPreview) + '</p>' : '') +
          '<div class="lead-meta">' +
          '<span class="mi meta-kw"><span class="kwdot ' + kwDotCls + '"></span>' + esc(kwLbl) + '</span>' +
          (l.kw ? '<span class="mi meta-kw">' + esc(T('kwmgr.kw')) + ': <b>' + esc(l.kw) + '</b></span>' : '') +
          (l.found_at ? '<span class="mi">' + esc(T('lead.foundAt')) + ': <b>' + esc(fmt(l.found_at)) + '</b></span>' : '') +
          '</div>' +
          // 统一动作行 (2026-09-12): 恢复=可逆动作 (中性), 导航统一放右侧
          '<div class="card-acts">' +
          '<button class="act act-recover" data-id="' + l.id + '">↺ ' + esc(T('recycle.recover')) + '</button>' +
          '<span class="nav">' +
          '<button class="act quiet act-detail" data-id="' + l.id + '">' + esc(T('lead.detail')) + '</button>' +
          (l.url ? '<a class="act quiet" href="' + esc(normUrl(l.url)) + '" target="_blank" rel="noopener">' + esc(T('lead.openReddit')) + '</a>' : '') +
          '</span>' +
          '</div>' +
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
    bindPaneRefresh('rec-refresh', function () { var s = state.curSub; if (s) loadRejected(s.id); });
    updateWbTabCounts();
  }

  function openRecycleDetail(lead) {
    var kwType = lead.kw_type || 'tail';
    var kwLbl = kwTypeLabel(kwType);
    $('dTitle').textContent = lead.title || '(untitled)';
    var hasBody = !!lead.body;
    $('dBody').innerHTML =
      '<div class="u-display-1127fb">' +
      '<span class="tag sub">' + subLabel(lead.subreddit) + '</span>' +
      '<span class="tag ' + esc(kwType === 'competitor' ? 'competitor' : (kwType === 'comment' ? 'comment' : 'tail')) + '">' + esc(kwLbl) + '</span>' +
      '<span class="tag sub">✗ ' + esc(T('lead.irrelevant')) + '</span>' +
      '<span class="tag sub">' + esc(T('lead.score')) + ' ' + esc(lead.score) + '</span>' +
      (lead.found_at ? '<span class="tag sub">' + esc(fmt(lead.found_at)) + '</span>' : '') +
      '</div>' +
      (lead.url ? '<div class="fld">' + esc(T('lead.openReddit')) + '</div><div><a href="' + esc(normUrl(lead.url)) + '" target="_blank" rel="noopener">' + esc(normUrl(lead.url)) + '</a></div>' : '') +
      (lead.reason ? '<div class="fld">' + esc(T('lead.reason')) + '</div><pre class="body u-color-bde9ca">' + esc(reasonText(lead.reason)) + '</pre>' : '') +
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
      call('vibe_leads', { status: 'rejected', include_body: true, limit: 200 }).then(function (r) {
        var el = $('dRecBody');
        if (!el) return; // 抽屉已关
        // 2026-10-19: vibe_rejected_body 已并入 vibe_leads —— 从回收列表里按 id 找这条
        var arr = (r && r.data && r.data.rejected) || [];
        var it = arr.filter(function (x) { return x.id === lead.id; })[0];
        el.textContent = (it && it.body) || T('lead.noBody');
      }).catch(function () {
        var el = $('dRecBody');
        if (el) el.textContent = T('lead.noBody');
      });
    }
  }

  // ── 取消订阅 ─────────────────────────────────────────
  async function handleCancelSub() {
    var s = state.curSub;
    if (!s) return;
    if (!(await confirmDialog({ title: T('sub.cancel'), body: T('sub.cancelConfirm'),
                                okText: T('sub.cancel'), danger: true }))) return;
    call('vibe_subscribe', { action: 'cancel', subscription_id: s.id }).then(function (r) {
      if (r && r.ok) {
        toast(T('sub.cancelledOk'), 'ok');
        backToSubs();
      } else {
        toast(VibeLang.srv(r, T('common.error')), 'err');
      }
    });
  }

  // ── 抽屉 ─────────────────────────────────────────────
  var _drawerLastFocus = null;
  // 2026-09-12 P2: 抽屉焦点锁 —— 打开后 Tab 只在抽屉内循环 (键盘用户不会跑到背后页面)
  function _drawerTrap(e) {
    if (e.key !== 'Tab') return;
    var dr = $('drawer');
    if (!dr || !dr.classList.contains('on')) return;
    var f = dr.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), ' +
      'textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])');
    if (!f.length) return;
    var first = f[0], last = f[f.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
  function openDrawer() {
    _drawerLastFocus = document.activeElement;
    var ov = $('overlay'), dr = $('drawer');
    if (ov) ov.classList.add('on');
    if (dr) dr.classList.add('on');
    document.addEventListener('keydown', _drawerTrap);
    var c = $('dClose');
    if (c) { try { c.focus(); } catch (e) {} }
  }
  function closeDrawer() {
    var ov = $('overlay'), dr = $('drawer');
    if (ov) ov.classList.remove('on');
    if (dr) dr.classList.remove('on');
    document.removeEventListener('keydown', _drawerTrap);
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
    // 工作台 tab (静态 DOM, 绑一次 — 2026-09-11 增 pending; 2026-09-23 增 warmup)
    //   坑: 这里原来是**硬编码清单**, 新加 tab 只改 WB_TABS 是不够的 —— 必须同时加进 tabDefs,
    //   否则按钮根本没绑事件 (表现就是「点了没反应」)。守卫 1ac.p 专门盯这一致性。
    var tabDefs = [
      ['wbTabPending', 'pending'], ['wbTabRelated', 'related'],
      ['wbTabRecycle', 'recycle'], ['wbTabKw', 'kw'], ['wbTabSd', 'sd'],
      ['wbTabWarmup', 'warmup'],
    ];
    tabDefs.forEach(function (d) {
      var el = $(d[0]);
      if (el) el.addEventListener('click', function () { setWbTab(d[1]); });
    });
    // 2026-09-2x: 人切回来就立刻对一次账 (agent 可能在他离开这段时间判掉了卡片)
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) return;
      if (wbTab === 'pending' && state.curSub) pendFetchServer(state.curSub.id, true);
    });
    // 搜索面 (sub 清单) — 2026-09-11 §14
    var sg = $('sfGo');
    if (sg) sg.addEventListener('click', sfSearch);
    var sq = $('sfQ');
    if (sq) sq.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') sfSearch();
    });
    var sfr = $('sfRefresh');
    if (sfr) sfr.addEventListener('click', function () {
      if (!state.curSub) return;
      loadSubFace(state.curSub.id, true).then(function () {
        renderSubFace();
        renderPendingPane();
      });
    });
    // 一键加回"未列入"的历史命中面 (2026-09-12 owner 定调)
    var sfs = $('sfAddStale');
    if (sfs) sfs.addEventListener('click', sfAddStaleAll);
    ['sfList', 'sfResults'].forEach(function (id) {
      var el = $(id);
      if (!el) return;
      el.addEventListener('click', function (ev) {
        var t = ev.target;
        if (!t || !t.className || !t.getAttribute) return;
        var which = t.getAttribute('data-sub');
        if (!which) return;
        if (t.className.indexOf('sf-del') !== -1) sfModify(which, 'remove');
        else if (t.className.indexOf('sf-add') !== -1) sfModify(which, 'add');
      });
    });
    // 词表 tab 内容控件
    var kr = $('kwmgr-refresh');
    if (kr) kr.addEventListener('click', function () {
      if (state.curSub) kwCacheDrop(state.curSub.id); // 手动刷新 → 强制重拉
      renderKwMgr(true);   // 2026-09-19: 顶栏 ↻ = 整个 tab 刷新 (含 Sub 清单)
    });
    // 2026-09-12 优化历史刷新 (与词表同一缓存 — 一起重拉)
    var khr = $('kwmgrHistRefresh');
    if (khr) khr.addEventListener('click', function () {
      if (state.curSub) kwCacheDrop(state.curSub.id);
      renderKwMgr(true);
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
    // 2026-09-11 (app 端去 LLM): 「立即优化」「AI 重生成」两个按钮已移除 —
    // 需求分析与扩词交给用户的 agent (skill 决策循环), 人可手动增删词表/改供需。
    bindSdSave();
    // 待评分 tab: 领取/判定/提交 — 面板 innerHTML 每次重渲, 用事件委托一次绑定
    var pp = $('pending-pane');
    if (pp) {
      pp.addEventListener('click', pendPaneClick);
      pp.addEventListener('change', pendPaneChange);   // 理由输入 (未判定前不落盘)
    }
    // 接入引导 (D3): 复制 MCP 配置 / 复制 key
    var oc = $('onboardCopyCfg');
    if (oc) oc.addEventListener('click', function () { onboardCopy('cfg'); });
    var ok2 = $('onboardCopyKey');
    if (ok2) ok2.addEventListener('click', function () { onboardCopy('key'); });
    // 2026-09-12: 折叠开关 (点一次记住选择)
    var ot = $('onboardToggle');
    if (ot) ot.addEventListener('click', function () {
      var card = $('onboardCard');
      onboardSetOpen(!(card && card.classList.contains('open')), true);
    });
    var sn = $('sideNew');
    if (sn) sn.addEventListener('click', function () {
      backToSubs();
      var d = $('sub-desc');
      if (d) d.focus();
    });
    var sl = $('sideLogout');
    if (sl) sl.addEventListener('click', logout);
    // 健康仪表 (2026-09-08 F1: 侧栏「健康」入口 → view-health)
    var sh = $('sideHealth');
    if (sh) sh.addEventListener('click', openHealth);
    // 邮件提醒开关 (2026-09-12): 点击切换 opt-in/out
    var snf = $('sideNotify');
    if (snf) snf.addEventListener('click', toggleNotify);
    var hr = $('healthRefresh');
    if (hr) hr.addEventListener('click', renderHealth);
  }

  function init() {
    bindEvents();
    if (!window.McpClient) {
      showView('auth');
      var m = $('authNeedKey');
      // 2026-09-12 (owner「英文界面混杂了中文」同类排查): 裸英文 → 走 i18n
      if (m) m.textContent = T('net.clientfail');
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
