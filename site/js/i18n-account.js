/* 页面文案字典 (静态可见文案 — 动态 JS 消息双语为下一步) */
window.VibeLangTexts = {
  'nav.home': { zh: '首页', en: 'Home' }, 'nav.pricing': { zh: '定价', en: 'Pricing' },
  'nav.about': { zh: '关于', en: 'About' }, 'nav.blog': { zh: '博客', en: 'Blog' },
  'nav.app': { zh: '应用', en: 'App' }, 'nav.account': { zh: '账户', en: 'Account' },
  'ac.eyebrow': { zh: 'Reddit 需求 · 实时', en: 'Reddit demand &middot; in real time' },
  'ac.pitch1a': { zh: '你的下一位客户，正在 Reddit 上', en: 'Your next customers are already' },
  'ac.pitch1b': { zh: '抱怨你的问题。', en: 'complaining on Reddit.' },
  'ac.sub': { zh: 'vibedollar 把这些帖子变成带评分的线索。免费注册——线索在你首次领取时计费，评分免费。', en: 'vibedollar turns those threads into scored leads. Register free — a lead is billed when you claim it, and scoring is free.' },
  'ac.pt1': { zh: '一次描述你的产品', en: 'Describe your product once' },
  'ac.pt2': { zh: '我们持续监控并给你参考评分', en: 'We monitor continuously and pre-score candidates' },
  'ac.pt3': { zh: '直接触达已经在求购的人', en: 'Reach people already asking for it' },
  'ac.foot': { zh: '免费 · 每月 1,000 条领取额度 · 按首次领取计费', en: 'free &middot; 1,000 claimed leads/mo &middot; billed per claim' },
  'ac.s1': { zh: '注册', en: 'Register' }, 'ac.s2': { zh: '验证', en: 'Verify' },
  'ac.s3': { zh: '账户', en: 'Account' }, 'ac.s4': { zh: '付费', en: 'Pay' },
  'ac.reg.h': { zh: '注册', en: 'Register' },
  'ac.reg.p': { zh: '输入邮箱，我们会发送 6 位验证码。', en: 'Enter your email; we&rsquo;ll send you a 6-digit verification code.' },
  'ac.reg.email': { zh: '邮箱地址', en: 'Email address' },
  'ac.reg.send': { zh: '发送验证码', en: 'Send verification code' },
  'ac.reg.havekey': { zh: '已有 API key？改为直接输入', en: 'Already have an API key? Enter it instead' },
  'ac.reg.paste': { zh: '粘贴你的 API key', en: 'Paste your API key' },
  'ac.reg.cont': { zh: '继续', en: 'Continue' },
  'ac.reg.lost': { zh: '丢失了 API key？找回', en: 'Lost your API key? Recover it' },
  'ac.verify.h': { zh: '验证邮箱', en: 'Verify your email' },
  'ac.verify.code': { zh: '验证码', en: 'Verification code' },
  'ac.verify.go': { zh: '验证', en: 'Verify' },
  'ac.verify.resend': { zh: '重发验证码', en: 'Resend code' },
  'ac.pay.h': { zh: '解锁套餐', en: 'Unlock a plan' },
  'ac.pay.p': { zh: '选择套餐，用卡（全球）或微信（中国）支付。付款后自动生效。', en: 'Pick a plan, then pay with a card (global) or WeChat (China). Your tier is applied automatically.' },
  'ac.cancel.h': { zh: '如何取消', en: 'How to cancel' },
  'ac.cancel.p1': { zh: '产品订阅：调用 vibe_unsubscribe（已积累线索保留）。', en: 'Product subscriptions: use vibe_unsubscribe (accumulated leads are kept).' },
  'ac.cancel.p2': { zh: '付费套餐（Starter/Pro）：在支付平台取消。当前周期结束后降为免费档；已领取的候选线索保留。', en: 'Paid plans (Starter/Pro): cancel via the payment platform. Your tier stays until the current period ends, then downgrades to free; leads you already claimed are kept.' },
  'ft.right': { zh: '帮你找到正在找你的人', en: 'find customers already looking for you' },
  'ft.terms': { zh: '服务条款', en: 'Terms of Service' },
  'ft.privacy': { zh: '隐私政策', en: 'Privacy Policy' },
  'ft.support': { zh: '支持', en: 'Support' },
  /* JS 动态文案 */
  'ac.show': { zh: '显示', en: 'Show' }, 'ac.hide': { zh: '隐藏', en: 'Hide' },
  'ac.resendt': { zh: '重发', en: 'Resend' },
  'ac.loading': { zh: '加载账户…', en: 'Loading account…' },
  'ac.clientfail': { zh: '客户端初始化失败，请刷新页面。', en: 'Client failed to initialize. Please reload the page.' },
  'ac.neterr': { zh: '网络错误：', en: 'Network error: ' },
  'ac.claimed': { zh: '已领取——一次性新用户福利', en: 'Claimed — one-time new-user credit' },
  'ac.onetime': { zh: '一次性钱包充值', en: 'One-time wallet top-up' }
};
document.addEventListener('DOMContentLoaded', function () {
  var t = document.getElementById('themeSwitch');
  if (t && window.VibeTheme) {
    window.VibeTheme.renderSwitcher(t, { labels: {
      midnight: 'Mid', aurora: 'Aura', paper: 'Paper', 'brand-violet': 'Violet' } });
  }
  var l = document.getElementById('langSwitch');
  if (l && window.VibeLang) window.VibeLang.renderSwitcher(l);
});
