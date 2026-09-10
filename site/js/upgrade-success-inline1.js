(function () {
  'use strict';
  try {
    var plan = sessionStorage.getItem('vibedollar_plan');
    if (plan) {
      var plans = {
        starter: { name: 'Starter', price: '$19/mo' },
        pro: { name: 'Pro', price: '$79/mo' },
        // welcome_credit 仅存量订单回执 (入口已禁); 无价 = 不回显金额
        welcome_credit: { name: 'Welcome Credit', price: '' },
        // 充值可能是美元 (Creem) 也可能是人民币 (微信) → 不回显 USD 区间, 避免误读
        topup: { name: 'Wallet Top Up', price: '' },
      };
      var info = plans[plan];
      if (info) {
        var line = document.getElementById('plan-line');
        if (line) {
          line.textContent = 'Your ' + info.name + (info.price ? ' (' + info.price + ')' : '') +
            ' payment was received and is being applied.';
        }
        var badge = document.getElementById('plan-badge');
        var badgeWrap = document.getElementById('plan-badge-wrap');
        if (badge) {
          badge.textContent = info.name + (info.price ? ' · ' + info.price : '');
        }
        if (badgeWrap) {
          badgeWrap.style.display = 'block';
        }
      }
      sessionStorage.removeItem('vibedollar_plan');
    }
  } catch (e) {
    /* ignore */
  }
})();
