window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' },
  'us.h': { zh: '付款成功', en: 'Payment received' },
  'us.p': { zh: '你的付款正在处理中。', en: 'Your payment is being processed.' },
  'us.p2': { zh: '套餐会自动生效，通常在一分钟内。如果没立即看到，请打开账户页再确认一次。', en: 'Your plan is applied automatically, usually within a minute. If you don\u2019t see it right away, open your account page and check again.' },
  'us.go': { zh: '前往我的账户', en: 'Go to my account' },
  'us.back': { zh: '返回定价', en: 'Back to pricing' },
  'us.foot': { zh: '套餐自动生效 · 通常在一分钟内', en: 'tier applies automatically &middot; usually within a minute' }
};
document.addEventListener('DOMContentLoaded', function () {
  var th = document.getElementById('themeSwitch');
  if (th && window.VibeTheme) {
    window.VibeTheme.renderSwitcher(th, { labels: {
      midnight: 'Mid', aurora: 'Aura', paper: 'Paper', 'brand-violet': 'Violet' } });
  }
  var l = document.getElementById('langSwitch');
  if (l && window.VibeLang) window.VibeLang.renderSwitcher(l);
});
