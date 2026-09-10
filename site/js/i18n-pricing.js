window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' },
  'p.eyebrow': { zh: '定价 · 按领取线索计费', en: 'pricing &middot; billed per lead you claim' },
  'p.p1a': { zh: '简单的定价。', en: 'Simple pricing.' },
  'p.p1b': { zh: '按领取的线索计费。', en: 'Pay per lead you claim.' },
  'p.sub': { zh: 'vibedollar 是面向独立开发者的需求发现数据服务，以 MCP（Model Context Protocol）远程 API 形式提供。注册获取 API key 后，用订阅或钱包充值解锁领取额度。线索在**首次领取**时计费——评分、重复查看、导出都免费。', en: 'vibedollar is a demand-discovery data service for indie developers, delivered as a remote API over the Model Context Protocol (MCP). Register for an API key, then unlock lead allowance with a subscription or a wallet top-up. A lead is billed when you first claim it &mdash; scoring, re-reading and exporting are free.' },
  'p.pt1': { zh: '按你领取的线索计费——不按月付希望', en: 'Billed per lead you claim &mdash; never per month of hope' },
  'p.pt2': { zh: '评分、重复查看、导出永远免费', en: 'Scoring, re-reading and exports are always free' },
  'p.pt3': { zh: '每日上限超出顺延次日 · 随时可取消', en: 'Daily cap carries over to the next day &middot; cancel anytime' },
  'p.flbody': { zh: '愿意为真正能找到客户的工具付费——按领取的线索付费可以，按月付希望不行。', en: 'Happy to pay for a tool that actually finds customers &mdash; as long as I pay for the leads I take, not for a month of hope.' },
  'p.foot': { zh: '免费 1,000 条/月 · 无需绑卡 · 评分免费', en: 'Free 1,000 leads/mo &middot; no card required &middot; scoring is free' },
  'p.cta': { zh: '免费注册，立即开始', en: 'Get started, it\u2019s free to register' },
  'p.tabg': { zh: '全球（美元）', en: 'Global (USD)' },
  'p.tabc': { zh: '中国（人民币 / 微信）', en: 'China (CNY / WeChat)' }
};
/* 语言切换 → 默认对应支付区 (en=Global, zh=China) — 手动切栏仍可用 */
window.onVibeLang = function (lang) {
  switchTab(lang === 'zh' ? 'china' : 'global');
};
document.addEventListener('DOMContentLoaded', function () {
  var th = document.getElementById('themeSwitch');
  if (th && window.VibeTheme) {
    window.VibeTheme.renderSwitcher(th, { labels: {
      midnight: 'Mid', aurora: 'Aura', paper: 'Paper', 'brand-violet': 'Violet' } });
  }
  var l = document.getElementById('langSwitch');
  if (l && window.VibeLang) {
    window.VibeLang.renderSwitcher(l);
    switchTab(window.VibeLang.get() === 'zh' ? 'china' : 'global');
  }
});
