/* vibe.css 主题切换 (2026-09-04) — 持久化 localStorage 'vibe-theme'
   用法: 页面 <head> 尽早内联:
     <script>try{if(localStorage.getItem('vibe-theme'))document.documentElement
       .setAttribute('data-theme',localStorage.getItem('vibe-theme'));}catch(e){}</script>
   再引入本文件 (默认 fallback midnight)。控件:
     window.VibeTheme.list() → ['midnight','aurora','paper','brand-violet']
     window.VibeTheme.set(name) / .get() / .renderSwitcher(el, opts)
   renderSwitcher: 在小控件里渲染胶囊按钮组 (点击切换并持久化)。 */
(function () {
  var KEY = 'vibe-theme';
  var THEMES = ['midnight', 'aurora', 'paper', 'brand-violet'];
  var DEFAULT = 'midnight';

  function get() {
    try { var v = localStorage.getItem(KEY); } catch (e) { return DEFAULT; }
    return (v && THEMES.indexOf(v) >= 0) ? v : DEFAULT;
  }
  function set(name) {
    if (THEMES.indexOf(name) < 0) return false;
    try { localStorage.setItem(KEY, name); } catch (e) {}
    document.documentElement.setAttribute('data-theme', name);
    window.dispatchEvent(new CustomEvent('vibe-theme', { detail: { theme: name } }));
    return true;
  }
  function renderSwitcher(el, opts) {
    if (!el) return;
    opts = opts || {};
    var cur = get();
    el.innerHTML = THEMES.map(function (t) {
      var label = opts.labels && opts.labels[t] ? opts.labels[t] : t;
      return '<button type="button" class="vibe-theme-btn' +
        (t === cur ? ' on' : '') + '" data-theme="' + t + '">' +
        label.replace(/[<>&]/g, '') + '</button>';
    }).join('');
    el.classList.add('vibe-theme-sw');
    el.querySelectorAll('.vibe-theme-btn').forEach(function (b) {
      b.addEventListener('click', function () {
        set(b.getAttribute('data-theme'));
        el.querySelectorAll('.vibe-theme-btn').forEach(function (x) {
          x.classList.toggle('on', x === b);
        });
      });
    });
  }

  document.documentElement.setAttribute('data-theme', get());
  window.VibeTheme = { get: get, set: set, list: function () { return THEMES.slice(); },
                       renderSwitcher: renderSwitcher };
})();
