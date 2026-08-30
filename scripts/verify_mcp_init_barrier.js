/* 验证 MCP 初始化屏障修复 — mock FastMCP: 无 session 的 tools/call → 400
 * 运行: node verify_mcp_init_barrier.js
 * 期望: 3 个断言全过 — ① 未显式 initialize 直接 callTool 成功(自动初始化)
 *       ② 并发 callTool 只 initialize 一次 ③ 显式 initialize 后正常
 */
'use strict';
const { McpClient } = require('./mcp-client.js');

let initCount = 0;
let callWithoutSessionCount = 0;

// mock fetch: 模拟 FastMCP 行为
global.fetch = async (url, init) => {
  const body = JSON.parse(init.body);
  const headers = init.headers || {};
  const hasSession = !!(headers['Mcp-Session-Id'] || headers['mcp-session-id']);

  if (body.method === 'initialize') {
    initCount++;
    return new Response(
      JSON.stringify({ jsonrpc: '2.0', id: body.id, result: { protocolVersion: '2025-03-26' } }),
      { status: 200, headers: { 'Content-Type': 'application/json', 'Mcp-Session-Id': 'S1' } }
    );
  }
  if (body.method === 'tools/call') {
    if (!hasSession) {
      callWithoutSessionCount++;
      return new Response('no session', { status: 400, headers: { 'Content-Type': 'text/plain' } });
    }
    return new Response(
      JSON.stringify({ jsonrpc: '2.0', id: body.id, result: { content: [{ type: 'text', text: '{"ok":true}' }] } }),
      { status: 200, headers: { 'Content-Type': 'application/json', 'Mcp-Session-Id': 'S1' } }
    );
  }
  // notifications/initialized → 202
  return new Response('', { status: 202, headers: { 'Content-Type': 'text/plain' } });
};

(async () => {
  // ① 不显式 initialize, 直接 callTool — 修复后应自动初始化成功
  const c1 = new McpClient('http://mock/mcp');
  const r1 = await c1.callTool('vibe_balance', {});
  console.log('① 直接 callTool:', JSON.stringify(r1), '| initCount =', initCount);
  if (!r1.ok) throw new Error('FAIL: callTool 未自动初始化');
  if (callWithoutSessionCount !== 0) throw new Error('FAIL: 存在无 session 的 tools/call (' + callWithoutSessionCount + ')');

  // ② 并发 callTool — initialize 只应执行一次
  const c2 = new McpClient('http://mock/mcp');
  const before = initCount;
  const results = await Promise.all([
    c2.callTool('vibe_balance', {}),
    c2.callTool('vibe_leads', {}),
    c2.callTool('vibe_balance', {}),
  ]);
  console.log('② 并发 callTool 全部成功:', results.every(r => r.ok), '| initCount 增量 =', initCount - before);
  if (initCount - before !== 1) throw new Error('FAIL: 并发时 initialize 执行了 ' + (initCount - before) + ' 次');
  if (callWithoutSessionCount !== 0) throw new Error('FAIL: 并发时出现无 session 调用');

  // ③ 显式 initialize 后 callTool — 不重复初始化
  const c3 = new McpClient('http://mock/mcp');
  const before3 = initCount;
  await c3.initialize();
  await c3.callTool('vibe_balance', {});
  console.log('③ 显式 initialize 后 callTool:', 'ok | initCount 增量 =', initCount - before3);
  if (initCount - before3 !== 1) throw new Error('FAIL: 显式 initialize 后重复初始化');
  if (callWithoutSessionCount !== 0) throw new Error('FAIL: ③ 出现无 session 调用');

  console.log('\n✅ 全部通过: 初始化屏障 + 并发去重生效, 无 session 的 tools/call = 0');
})().catch((e) => { console.error('❌', e.message); process.exit(1); });
