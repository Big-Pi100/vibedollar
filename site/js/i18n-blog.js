window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' },
  'bl.eyebrow': { zh: 'vibedollar 博客 · 需求 · 指南 · 信号', en: 'vibedollar blog &middot; demand &middot; guides &middot; signals' },
  'bl.h1': { zh: '先读需求，再写话术。', en: 'Read the demand before you build the pitch.' },
  'bl.sub': { zh: '在 Reddit 上找第一批客户的指南、工具横向对比，以及正在被真实求购的产品品类的需求信号。', en: 'Guides on finding your first customers on Reddit, side-by-side tool comparisons, and real demand signals from product categories people are asking about right now.' },
  'bl.pt1': { zh: '来自真实帖子的第一批客户打法', en: 'First-customer playbooks from real threads' },
  'bl.pt2': { zh: '从公开帖子里评出的需求信号', en: 'Demand signals scored from public posts' },
  'bl.pt3': { zh: 'Reddit 需求发现工具对比', en: 'Tool comparisons for Reddit discovery' },
  'bl.cta': { zh: '免费开始使用 vibedollar', en: 'Start using vibedollar free' }
};
document.addEventListener('DOMContentLoaded', function () {
  var th = document.getElementById('themeSwitch');
  if (th && window.VibeTheme) window.VibeTheme.renderSwitcher(th, { labels: { midnight: 'Mid', aurora: 'Aura', paper: 'Paper', 'brand-violet': 'Violet' } });
  var l = document.getElementById('langSwitch');
  if (l && window.VibeLang) window.VibeLang.renderSwitcher(l);
});
