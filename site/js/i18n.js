/**
 * vibedollar App — 中英文双语文案表 + 切换器。
 * 用法: I18n.setLang('zh'|'en'); I18n.t('key') 取当前语言文案。
 * 记忆: localStorage 'vibedollar_app_lang'; 默认跟随浏览器 lang (zh → 中文)。
 */
(function (global) {
  'use strict';

  var LANG_STORAGE = 'vibedollar_app_lang';

  var MSG = {
    zh: {
      'app.title': 'vibedollar App',
      'app.tagline': '输入产品描述，发现正在寻找你的客户',
      'nav.account': '账户',
      'nav.home': '首页',
      'nav.pricing': '定价',
      'nav.app': '工作台',
      'nav.about': '关于',

      // auth / key
      'auth.needKey': '需要 API Key 才能使用工作台',
      'auth.register': '还没有 Key？去注册',
      'auth.pasteKey': '粘贴已有 API Key',
      'auth.pastePh': '粘贴 API Key…',
      'auth.submitKey': '进入工作台',
      'auth.invalid': 'Key 无效或已失效，请检查后重试',
      'auth.keySaved': 'Key 已保存',

      // topbar
      'top.balance': '余额',
      'top.tier': '档位',
      'top.quota': '配额',
      'top.logout': '登出',
      'top.used': '已用',
      'top.limit': '上限',
      'top.upgrade': '升级',

      // subscriptions
      'sub.title': '产品订阅',
      'sub.new': '新建订阅',
      'sub.descLabel': '产品描述',
      'sub.descPh': '例如：lawn care scheduling app — 帮助草坪养护公司自动排期与客户提醒的 SaaS 工具，目标用户为美国小型草坪养护团队。可附官网 URL。',
      'sub.descHint': '描述越完整，线索越精准。中文 ≥20 字 或 英文 ≥20 词。',
      'sub.descTooShort': '描述太短：中文需 ≥20 字 或 英文 ≥20 词（产品名 + 一句话定位 + 目标用户）',
      'sub.competitorKw': '包含竞品对比信号（参考）',
      'sub.create': '创建订阅',
      'sub.creating': '创建中…',
      'sub.created': '订阅已创建，后台开始分析 Reddit — 新线索将自动积累',
      'sub.dup': '已订阅此产品',
      'sub.limitReached': '订阅数已达上限，请升级套餐',
      'sub.count': '订阅',
      'sub.active': '运行中',
      'sub.cancelled': '已取消',
      'sub.pending': '待定',
      'sub.newLeads': '新线索',
      'sub.totalLeads': '累计',
      'sub.lastRun': '最近运行',
      'sub.createdAt': '创建',
      'sub.never': '尚未运行',
      'sub.analyzing': '分析中…',
      'sub.open': '查看线索',
      'sub.empty': '还没有订阅 — 输入产品描述开始',
      'sub.cancel': '取消订阅',
      'sub.cancelConfirm': '确定取消此订阅？已积累的线索会保留可继续领取。',
      'sub.cancelledOk': '订阅已取消',

      // leads workbench
      'lead.title': '线索工作台',
      'lead.back': '← 返回订阅',
      'lead.fetch': '领取新线索',
      'lead.fetching': '领取中…',
      'lead.noNew': '当前没有可领取的新线索 — 系统持续监控中，稍后再来',
      'lead.pending': '有 {n} 条已领取待评分 — 评分后可领取下一批',
      'lead.inPool': '待领',
      'lead.todo': '待评分',
      'lead.scored': '已评',
      'lead.relevant': '相关',
      'lead.irrelevant': '不相关',
      'lead.delivered': '已交付',
      'lead.deliveredSection': '已交付 (相关线索 — 标记最终结果)',
      'lead.deliveredEmpty': '暂无已交付线索 — 将线索标记"相关"后进入此区',
      'lead.outcomeValid': '有效 (行动/成交)',
      'lead.outcomeInvalid': '无效',
      'lead.outcomeContacted': '已触达',
      'lead.outcomeOk': '结果已记录',
      'lead.markValid': '标记成交/有效',
      'lead.markInvalid': '标记无效',
      'lead.markContacted': '标记已触达',
      'lead.detail': '详情',
      'lead.openReddit': '在 Reddit 打开原文',
      'lead.reason': '命中理由',
      'lead.body': '正文',
      'lead.foundAt': '发现于',
      'lead.score': '系统评分',
      'lead.intent': '意图',
      'lead.heat': '热度',
      'lead.source': '来源',
      'lead.kwTail': '长尾需求',
      'lead.kwCompetitor': '竞品对比',
      'lead.kwComment': '评论线索',
      'lead.empty': '该订阅还没有线索',
      'lead.fetchPrompt': '暂无待评分线索 — 点击"领取新线索"从候选池领取',
      'lead.emptyHint': '系统持续监控 Reddit，新候选会自动积累',
      'lead.noBody': '（无正文）',
      'lead.scoredOk': '已提交评分',
      'lead.batchHint': '勾选多条后可用批量按钮',

      // scoring batch bar
      'batch.title': '批量操作',
      'batch.selected': '已选 {n} 条',
      'batch.relevant': '批量标记相关',
      'batch.irrelevant': '批量标记不相关',
      'batch.clear': '清除选择',

      // quota / free
      'quota.usedOf': '{used} / {limit}',
      'quota.demo': '免费体验：1,000 条 / 月',
      'quota.out': '本月领取额度已用完 — 超出按 $5/千条（Pro $3.5/千条）从钱包扣费',
      'quota.wallet': '钱包',

      // common
      'common.loading': '加载中…',
      'common.error': '出错了',
      'common.retry': '重试',
      'common.ok': '完成',
      'common.close': '关闭',
      'common.copy': '复制',
      'common.copied': '已复制',
      'common.cancel': '取消',
      'common.confirm': '确认',
      'common.lang': '语言',
      'net.failed': '网络连接失败 — 请检查网络后重试',
    },
    en: {
      'app.title': 'vibedollar App',
      'app.tagline': 'Describe your product, meet the people already looking for it',
      'nav.account': 'Account',
      'nav.home': 'Home',
      'nav.pricing': 'Pricing',
      'nav.app': 'Workbench',
      'nav.about': 'About',

      'auth.needKey': 'An API key is required to use the workbench',
      'auth.register': "Don't have a key? Register",
      'auth.pasteKey': 'Paste your existing API key',
      'auth.pastePh': 'Paste API key…',
      'auth.submitKey': 'Enter workbench',
      'auth.invalid': 'Invalid or expired key — please check and retry',
      'auth.keySaved': 'Key saved',

      'top.balance': 'Balance',
      'top.tier': 'Tier',
      'top.quota': 'Quota',
      'top.logout': 'Log out',
      'top.used': 'used',
      'top.limit': 'limit',
      'top.upgrade': 'Upgrade',

      'sub.title': 'Product subscriptions',
      'sub.new': 'New subscription',
      'sub.descLabel': 'Product description',
      'sub.descPh': 'e.g. lawn care scheduling app — SaaS for lawn care teams to auto-schedule visits and client reminders, targeting small US lawn care crews. Optional website URL.',
      'sub.descHint': 'A complete description means more relevant leads. Chinese ≥20 chars or English ≥20 words.',
      'sub.descTooShort': 'Description too short: Chinese ≥20 chars or English ≥20 words (name + one-line positioning + target users)',
      'sub.competitorKw': 'Include competitor-comparison signals (reference)',
      'sub.create': 'Create subscription',
      'sub.creating': 'Creating…',
      'sub.created': 'Subscription created — analysis of Reddit started, new leads will accumulate',
      'sub.dup': 'Already subscribed to this product',
      'sub.limitReached': 'Subscription limit reached — please upgrade',
      'sub.count': 'subscriptions',
      'sub.active': 'Active',
      'sub.cancelled': 'Cancelled',
      'sub.pending': 'Pending',
      'sub.newLeads': 'New leads',
      'sub.totalLeads': 'Total',
      'sub.lastRun': 'Last run',
      'sub.createdAt': 'Created',
      'sub.never': 'Not run yet',
      'sub.analyzing': 'Analyzing…',
      'sub.open': 'View leads',
      'sub.empty': 'No subscriptions yet — describe your product to start',
      'sub.cancel': 'Cancel subscription',
      'sub.cancelConfirm': 'Cancel this subscription? Accumulated leads are kept and can still be fetched.',
      'sub.cancelledOk': 'Subscription cancelled',

      'lead.title': 'Leads workbench',
      'lead.back': '← Back to subscriptions',
      'lead.fetch': 'Fetch new leads',
      'lead.fetching': 'Fetching…',
      'lead.noNew': 'No new leads available yet — monitoring continues, check back later',
      'lead.pending': '{n} fetched leads awaiting your score — score them to unlock the next batch',
      'lead.inPool': 'ready',
      'lead.todo': 'to score',
      'lead.scored': 'scored',
      'lead.relevant': 'Relevant',
      'lead.irrelevant': 'Irrelevant',
      'lead.delivered': 'Delivered',
      'lead.deliveredSection': 'Delivered (relevant leads — record final outcome)',
      'lead.deliveredEmpty': 'No delivered leads yet — mark leads "relevant" to move them here',
      'lead.outcomeValid': 'Valid (action/deal)',
      'lead.outcomeInvalid': 'Invalid',
      'lead.outcomeContacted': 'Contacted',
      'lead.outcomeOk': 'Outcome recorded',
      'lead.markValid': 'Mark valid/action',
      'lead.markInvalid': 'Mark invalid',
      'lead.markContacted': 'Mark contacted',
      'lead.detail': 'Details',
      'lead.openReddit': 'Open on Reddit',
      'lead.reason': 'Why it matches',
      'lead.body': 'Body',
      'lead.foundAt': 'Found',
      'lead.score': 'Score',
      'lead.intent': 'Intent',
      'lead.heat': 'Heat',
      'lead.source': 'Source',
      'lead.kwTail': 'long-tail need',
      'lead.kwCompetitor': 'competitor compare',
      'lead.kwComment': 'comment lead',
      'lead.empty': 'No leads for this subscription yet',
      'lead.fetchPrompt': 'No leads to score — click "Fetch new leads" to claim from the pool',
      'lead.emptyHint': 'Monitoring continues — new candidates accumulate automatically',
      'lead.noBody': '(no body)',
      'lead.scoredOk': 'Score submitted',
      'lead.batchHint': 'Check multiple rows to use batch actions',

      'batch.title': 'Batch actions',
      'batch.selected': '{n} selected',
      'batch.relevant': 'Mark all relevant',
      'batch.irrelevant': 'Mark all irrelevant',
      'batch.clear': 'Clear selection',

      'quota.usedOf': '{used} / {limit}',
      'quota.demo': 'Free: 1,000 leads / month',
      'quota.out': 'Monthly allowance used — extra leads billed $5 per 1,000 ($3.50 on Pro) from wallet',
      'quota.wallet': 'Wallet',

      'common.loading': 'Loading…',
      'common.error': 'Something went wrong',
      'common.retry': 'Retry',
      'common.ok': 'Done',
      'common.close': 'Close',
      'common.copy': 'Copy',
      'common.copied': 'Copied',
      'common.cancel': 'Cancel',
      'common.confirm': 'Confirm',
      'common.lang': 'Language',
      'net.failed': 'Network error — check your connection and retry',
    },
  };

  // 自举: 加载即按 detect 定语言 — 不依赖调用方 setLang (防 app.js 异常时
  // cur 恒 'zh' 且按钮不亮 — 2026-09-03 用户: 刷新后无语言态)
  var cur = detect();
  // 若 localStorage 有显式选择, detect 已覆盖; 否则跟随浏览器

  function detect() {
    var saved = '';
    try {
      saved = localStorage.getItem(LANG_STORAGE) || '';
    } catch (e) { /* ignore */ }
    if (saved === 'zh' || saved === 'en') {
      return saved;
    }
    var nav = (typeof navigator !== 'undefined' && navigator.language) || '';
    return nav.toLowerCase().indexOf('zh') === 0 ? 'zh' : 'en';
  }

  function setLang(lang) {
    cur = lang === 'zh' || lang === 'en' ? lang : 'zh';
    try {
      localStorage.setItem(LANG_STORAGE, cur);
    } catch (e) { /* ignore */ }
    return cur;
  }

  /** 取文案; {n} 占位替换。 */
  function t(key, vars) {
    var table = MSG[cur] || MSG.zh;
    var s = table[key] != null ? table[key] : (MSG.zh[key] != null ? MSG.zh[key] : key);
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        s = s.split('{' + k + '}').join(String(vars[k]));
      });
    }
    return s;
  }

  function getLang() {
    return cur;
  }

  global.I18n = { setLang: setLang, t: t, getLang: getLang, detect: detect };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = global.I18n;
  }
})(typeof window !== 'undefined' ? window : globalThis);
