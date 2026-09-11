/**
 * site-verify 公共小工具：随机调试端口 + 硬超时看门狗。
 *
 * 为什么需要（2026-09-11 实测）：脚本原先用固定端口（9333-9341）且没有总超时，
 * 上一次运行异常退出后残留的 Chrome 会占着端口 → 下一次运行卡在等 DevTools 上，
 * 一直挂着直到外层 600s 超时（看起来像"功能测试挂了"，其实是端口冲突 + 无看门狗）。
 */
const net = require('net');

/** 取一个空闲端口（在 9300-9899 之间探测）。 */
function freePort() {
  return new Promise((resolve) => {
    const tryPort = (p) => {
      const srv = net.createServer();
      srv.once('error', () => { srv.close(); tryPort(p >= 9899 ? 9300 : p + 1); });
      srv.once('listening', () => srv.close(() => resolve(p)));
      srv.listen(p, '127.0.0.1');
    };
    tryPort(9300 + Math.floor(Math.random() * 500));
  });
}

/**
 * 硬超时看门狗：到点打印原因、杀掉 Chrome、非零退出。
 * 定时器 unref，正常结束时不会拖住进程。
 */
function watchdog(ms, chrome, label) {
  const t = setTimeout(() => {
    console.error(`[TIMEOUT] ${label} 超过 ${Math.round(ms / 1000)}s 未完成 — 杀掉 Chrome 并以 1 退出`);
    try { chrome.kill('SIGKILL'); } catch (e) { /* ignore */ }
    process.exit(1);
  }, ms);
  if (t.unref) t.unref();
  return t;
}

module.exports = { freePort, watchdog };
