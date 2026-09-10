window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' }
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
