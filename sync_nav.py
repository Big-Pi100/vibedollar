# -*- coding: utf-8 -*-
"""
vibedollar 导航单一真值源同步脚本 (2026-09-05)
================================================
- 模板: site-nav-template.html  (repo 根, 不部署)
- 对每个目标页面: 定位 <header ...>...</header> 并替换为模板渲染结果
  (按页面注入 aria-current="page")
- app.html 特例: 保留工作台语言切换 #langSw (i18n.js 驱动), 无主题切换
用法: python sync_nav.py [--check]
"""
import glob
import io
import re
import sys

TEMPLATE = 'site-nav-template.html'

# 页面 -> 当前项 key (与模板 <a href> 匹配)
ACTIVE = {
    'site/index.html': '/',
    'site/pricing.html': '/pricing.html',
    'site/about.html': '/about.html',
    'site/account.html': '/account.html',
    'site/app.html': '/app.html',
    'site/blog/index.html': '/blog/',
    'site/404.html': None,
    'site/terms.html': None,
    'site/privacy.html': None,
    'site/upgrade-success.html': None,
}
# blog 文章页: 自动归入 /blog/
for f in glob.glob('site/blog/*/index.html'):
    ACTIVE[f] = '/blog/'
# blog 生成模板
ACTIVE['site/blog/reddit-customer-discovery-tools/index.template.html'] = '/blog/'
# 排序保证稳定
FILES = sorted(ACTIVE.keys())

APP_HEADER = '''<header class="site-hdr">
  <div class="hdr-in">
    <a class="brand" href="/">vibedollar<span class="dot"></span></a>
    <nav aria-label="Main">
      <a href="/">Home</a>
      <a href="/pricing.html">Pricing</a>
      <a href="/about.html">About</a>
      <a href="/blog/">Blog</a>
      <a href="/app.html" aria-current="page">App</a>
      <a href="/account.html">Account</a>
    </nav>
    <div class="langsw" id="langSw">
      <button data-lang="zh">中文</button><button data-lang="en">EN</button>
    </div>
  </div>
</header>'''


def render(active_key):
    tpl = io.open(TEMPLATE, encoding='utf-8').read()
    if active_key is None:
        return tpl
    # 在匹配 href 的 <a> 上注入 aria-current="page"
    pat = re.compile(r'<a href="' + re.escape(active_key) + r'"')
    m = pat.search(tpl)
    if not m:
        raise SystemExit('active key not in template: %r' % active_key)
    tpl = pat.sub('<a href="%s" aria-current="page"' % active_key, tpl, count=1)
    return tpl


def current_header(s):
    """返回 (开始, 结束) 若存在 <header ...>...</header>, 否则 None"""
    m = re.search(r'<header\b[^>]*>.*?</header>', s, re.S)
    if m:
        return m.start(), m.end()
    return None


def replace_header(s, new_hdr):
    pos = current_header(s)
    if pos:
        return s[:pos[0]] + new_hdr + s[pos[1]:]
    # 无 header: 插到 <body ...> 之后
    m = re.search(r'<body[^>]*>', s)
    if not m:
        raise SystemExit('no <body>')
    return s[:m.end()] + '\n' + new_hdr + '\n' + s[m.end():]


def main():
    check_only = '--check' in sys.argv
    changed = []
    for f in FILES:
        if not f.endswith('.html'):
            continue
        s = io.open(f, encoding='utf-8').read()
        if f == 'site/app.html':
            new = APP_HEADER
        else:
            new = render(ACTIVE.get(f))
        new = new.rstrip('\n')
        out = replace_header(s, new)
        if out != s:
            if check_only:
                changed.append(f)
            else:
                io.open(f, 'w', encoding='utf-8', newline='').write(out)
                changed.append(f)
    print(('NEEDS-SYNC %d' if check_only else 'SYNCED %d') % len(changed))
    for f in changed:
        print('  ', f)


if __name__ == '__main__':
    main()
