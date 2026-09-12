/* vibe 语言系统 (2026-09-04) — 全站 zh/en, 自动(IP/浏览器)+手动, localStorage 'vibe-lang'
   用法:
     <html lang="zh|en"> (由本文件 DOMContentLoaded 前尽早内联设置也可)
     <link vibe.css>  <script src="/js/lang.js" defer></script>
   页面注册文案:
     window.VibeLangTexts = { 'key': {zh:'中文', en:'English'} };
     HTML: <span data-i18n="key"></span>
   lang.js 会在就绪后: 应用语言 → 遍历 [data-i18n] 填充 → 触发 onLangChange.
   页面可选 window.onVibeLang(lang) 做动态区重渲染 (如 app 的 I18n). */
(function () {
  var KEY = 'vibe-lang';
  var GEO_URL = 'https://ipwho.is/';   // 免 key GeoIP (失败降级 navigator.language)

  function detect() {
    try { var s = localStorage.getItem(KEY); if (s === 'zh' || s === 'en') return s; } catch (e) {}
    var nav = ((navigator.language) || 'en').toLowerCase();
    if (nav.indexOf('zh') === 0) return 'zh';
    return 'en'; // 非中文浏览器默认 en; IP 结果异步可再覆盖
  }
  function dec(s) {
    // 2026-09-12 (owner「中英混杂」排查中发现): 字典值里写过 HTML 实体
    // (如 &middot; &rsquo; &ley;)，而这里用 textContent 赋值 —— 实体**不会被解析**,
    // 会字面显示成 "&middot;"。全站字典有 21 处这种值。赋值前先解码,
    // 让"写实体"和"写真字符"两种写法都能正确显示。
    if (s.indexOf('&') === -1) return s;
    var el = document.createElement('textarea');
    el.innerHTML = s;
    return el.value;
  }
  function apply(lang, silent) {
    document.documentElement.setAttribute('lang', lang);
    document.documentElement.setAttribute('data-lang', lang);
    if (!silent) {
      var map = window.VibeLangTexts || {};
      var els = document.querySelectorAll('[data-i18n]');
      for (var i = 0; i < els.length; i++) {
        var k = els[i].getAttribute('data-i18n');
        var v = map[k] ? map[k][lang] : '';
        if (v) els[i].textContent = dec(v);
      }
      // 2026-09-12: 占位符也能 i18n (data-i18n-ph) —— 此前 placeholder 只能靠 JS
      // 逐个硬编码设置, 漏一个就表现为"中英文混杂"(owner 反馈: 下拉菜单/输入框占位符)。
      var phs = document.querySelectorAll('[data-i18n-ph]');
      for (var j = 0; j < phs.length; j++) {
        var pk = phs[j].getAttribute('data-i18n-ph');
        var pv = map[pk] ? map[pk][lang] : '';
        if (pv) phs[j].setAttribute('placeholder', dec(pv));
      }
      if (typeof window.onVibeLang === 'function') { try { window.onVibeLang(lang); } catch (e) {} }
    }
  }
  function set(lang) {
    if (lang !== 'zh' && lang !== 'en') return false;
    try { localStorage.setItem(KEY, lang); } catch (e) {}
    apply(lang, false);
    window.dispatchEvent(new CustomEvent('vibe-lang', { detail: { lang: lang } }));
    return true;
  }
  function renderSwitcher(el) {
    if (!el) return;
    var cur = detect();
    el.classList.add('vibe-lang-sw');
    el.innerHTML =
      '<button type="button" class="vibe-lang-btn' + (cur === 'zh' ? ' on' : '') +
      '" data-lang="zh">中</button>' +
      '<button type="button" class="vibe-lang-btn' + (cur === 'en' ? ' on' : '') +
      '" data-lang="en">EN</button>';
    el.querySelectorAll('.vibe-lang-btn').forEach(function (b) {
      b.addEventListener('click', function () {
        var l = b.getAttribute('data-lang');
        set(l);
        el.querySelectorAll('.vibe-lang-btn').forEach(function (x) {
          x.classList.toggle('on', x === b);
        });
      });
    });
  }
  // 就绪前先应用 (避免英文闪) — silent: 只设 html lang/data-lang 属性
  apply(detect(), true);
  // DOM 就绪后真正应用一次文案: 让 localStorage 的语言偏好跨页生效。
  // (否则刷新/新开页面只设属性, 界面文字停留在 HTML 默认语言 —
  //   表现为"每个页面语言状态独立")
  function applyVisible() {
    apply(detect(), false);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', applyVisible);
  } else {
    applyVisible();
  }
  // 异步 IP 探测 (无手动偏好时) — 大陆/港/澳/台/新加坡 → zh
  // 2026-09-05: 结果缓存 24h (vibe-geo) — 否则每页切换都请求 ipwho.is (~1s)
  var GEO_CACHE_KEY = 'vibe-geo';
  var GEO_CACHE_MS = 24 * 60 * 60 * 1000;
  function cachedGeo() {
    try {
      var raw = localStorage.getItem(GEO_CACHE_KEY);
      if (!raw) return null;
      var c = JSON.parse(raw);
      if (c && c.t && (Date.now() - c.t) < GEO_CACHE_MS) return c.v;
    } catch (e) { /* ignore */ }
    return null;
  }
  function cacheGeo(v) {
    try { localStorage.setItem(GEO_CACHE_KEY, JSON.stringify({ t: Date.now(), v: v })); } catch (e) {}
  }
  try {
    if (!localStorage.getItem(KEY)) {
      var geo = cachedGeo();
      if (geo) {
        set(geo);
      } else {
        var ctl = new AbortController(); var to = setTimeout(function () { ctl.abort(); }, 2000);
        fetch(GEO_URL, { signal: ctl.signal }).then(function (r) { return r.json(); }).then(function (j) {
          clearTimeout(to);
          var zh = !!(j && (j.country_code === 'CN' || j.country_code === 'HK' ||
                            j.country_code === 'MO' || j.country_code === 'TW' ||
                            j.country_code === 'SG'));
          cacheGeo(zh ? 'zh' : 'en');
          set(zh ? 'zh' : 'en');
        }).catch(function () { clearTimeout(to); });
      }
    }
  } catch (e) {}
  function get() { return detect(); }
  // 2026-09-12 (owner「英文界面混杂了中文」): 服务端文案以中文为主 ——
  // `_err()` 返回 {error: <中文>, hint: <英文>}，**没有 error_en**。
  // 前端此前写 `r.error || r.error_en`（中文优先 + 回退到不存在的字段）→ EN 界面
  // 的错误提示全是中文。统一走这里按当前语言取：EN → error_en/message_en/hint，
  // ZH → error/message；都没有才用调用方给的本地化兜底文案。
  function srv(x, fallback) {
    if (!x) return fallback || '';
    var en = detect() === 'en';
    var detail = en
      ? (x.error_en || x.message_en || x.hint || '')
      : (x.error || x.message || '');
    return detail || fallback || '';
  }
  function t(key, vars) {
    var map = window.VibeLangTexts || {};
    var m = map[key] || {};
    var cur = detect();
    var s = (m[cur] !== undefined ? m[cur] : m.en) || key;
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        s = s.split('{' + k + '}').join(String(vars[k]));
      });
    }
    return s;
  }
  window.VibeLang = { get: get, t: t, srv: srv, set: set, apply: apply,
                      renderSwitcher: renderSwitcher };
})();
