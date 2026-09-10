document.addEventListener('DOMContentLoaded', function () {
  if (window.VibeLang) window.VibeLang.apply(window.VibeLang.get(), false);
  var th = document.getElementById('themeSwitch');
  if (th && window.VibeTheme) {
    window.VibeTheme.renderSwitcher(th, { labels: {
      midnight: 'Mid', aurora: 'Aura', paper: 'Paper', 'brand-violet': 'Violet' } });
  }
  var l = document.getElementById('langSwitch');
  if (l && window.VibeLang) window.VibeLang.renderSwitcher(l);
});
