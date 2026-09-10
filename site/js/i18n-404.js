window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' },
  'e404.eyebrow': { zh: '404 · 迷失在信息流里', en: '404 &middot; lost in the feed' },
  'e404.h1': { zh: '页面不存在', en: 'Page not found' },
  'e404.p': { zh: '你要找的页面不存在——或者已经移动了。', en: 'The page you\u2019re looking for doesn\u2019t exist — or it moved.' },
  'e404.p2': { zh: '也许你要找的客户正在 Reddit 上？', en: 'Maybe the customer you\u2019re looking for is on Reddit instead?' },
  'e404.home': { zh: '返回 vibedollar', en: 'Back to vibedollar' },
  'e404.blog': { zh: '阅读博客', en: 'Read the blog' },
  'e404.cardh': { zh: '这里没有东西', en: 'Nothing here' },
  'e404.cardp': { zh: '这个地址没有页面、没有主题、也没有信号。试试首页或浏览博客。', en: 'No page, no thread, no signal at this address. Try the homepage or browse the blog.' }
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
