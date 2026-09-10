function switchTab(id) {
  document.querySelectorAll('.pane').forEach(function (p) { p.style.display = 'none'; });
  document.querySelectorAll('.region-tab').forEach(function (t) {
    t.classList.remove('active');
    if (t.getAttribute('data-tab') === id) t.classList.add('active');
  });
  var pane = document.getElementById(id);
  if (pane) pane.style.display = 'block';
}
function gotoHowTo(ev) {
  if (ev) ev.preventDefault();
  switchTab('china');
  var el = document.getElementById('howto-cn');
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    el.style.borderColor = 'var(--c-accent)';
    el.style.boxShadow = '0 0 0 1px var(--c-accent)';
    setTimeout(function () { el.style.borderColor = ''; el.style.boxShadow = ''; }, 2000);
  }
}
if (window.location.hash === '#howto-cn') {
  window.addEventListener('DOMContentLoaded', function () { gotoHowTo(null); });
}

/* CSP 外置改造 (2026-09-11): 原内联 onclick="switchTab('x')" 由本监听器接管 */
document.querySelectorAll('.region-tab[data-tab]').forEach(function (b) {
  b.addEventListener('click', function () { switchTab(b.getAttribute('data-tab')); });
});
