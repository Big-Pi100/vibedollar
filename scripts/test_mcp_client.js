#!/usr/bin/env node
/**
 * mcp-client.js 单元测试（Node, 零网络 — 用 Mock fetch）。
 *
 * 覆盖:
 *   1. initialize: SSE 响应 + Mcp-Session-Id 头捕获
 *   2. tools/call: JSON 响应 → callTool 自动 JSON.parse result.content[0].text
 *   3. tools/call: SSE 响应（多 data 行 + event: message 帧）
 *   4. 会话失效 (-32001): 自动重建 initialize 后重试一次
 *   5. HTTP 非 2xx → McpHttpError
 *   6. isError=true → McpToolError
 *
 * 运行: node scripts/test_mcp_client.js   (或 node site/js/mcp-client 所在路径)
 */
'use strict';

const path = require('path');
const { McpClient, McpHttpError, McpToolError, McpRpcError } = require(path.join(__dirname, '..', 'site', 'js', 'mcp-client.js'));

let passed = 0;
let failed = 0;

function assert(cond, msg) {
  if (cond) {
    passed += 1;
    console.log('  ok -', msg);
  } else {
    failed += 1;
    console.error('  FAIL -', msg);
  }
}

function sseFrame(obj) {
  return 'event: message\r\ndata: ' + JSON.stringify(obj) + '\r\n\r\n';
}

function jsonFrame(obj) {
  return JSON.stringify(obj);
}

function makeFetch(routes, sessionHeaderValue) {
  // routes: [{match: (url, init)=>bool, contentType, body, status, headers}]
  return async function mockFetch(url, init) {
    for (const r of routes) {
      if (r.match(url, init)) {
        const headers = new Headers({ 'Content-Type': r.contentType || 'application/json' });
        if (r.headers) {
          Object.keys(r.headers).forEach((k) => headers.set(k, r.headers[k]));
        }
        return {
          ok: r.status == null ? true : r.status >= 200 && r.status < 300,
          status: r.status == null ? 200 : r.status,
          headers,
          text: async () => (typeof r.body === 'function' ? r.body() : r.body),
        };
      }
    }
    throw new Error('unexpected fetch: ' + url + ' ' + JSON.stringify(init && init.body));
  };
}

async function main() {
  // ── 1. initialize SSE + session header ──────────────────────────
  console.log('T1: initialize (SSE + Mcp-Session-Id)');
  {
    const fetchImpl = makeFetch([
      {
        match: (u, init) => u === 'https://mcp.test/mcp' && JSON.parse(init.body).method === 'initialize',
        contentType: 'text/event-stream',
        headers: { 'Mcp-Session-Id': 'sess-abc-123' },
        body: sseFrame({
          jsonrpc: '2.0',
          id: 1,
          result: { protocolVersion: '2025-03-26', capabilities: {}, serverInfo: { name: 'vibedollar', version: '3.4.6' } },
        }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    const res = await c.initialize();
    assert(res.protocolVersion === '2025-03-26', 'initialize returns result.protocolVersion');
    assert(c.sessionId === 'sess-abc-123', 'session id captured from response header');
  }

  // ── 2. tools/call JSON → callTool parse ─────────────────────────
  console.log('T2: tools/call (JSON content-type)');
  {
    const fetchImpl = makeFetch([
      {
        match: (u, init) => {
          const body = JSON.parse(init.body);
          return body.method === 'tools/call' && body.params.name === 'vibe_balance';
        },
        contentType: 'application/json',
        body: jsonFrame({
          jsonrpc: '2.0',
          id: 2,
          result: {
            content: [{ type: 'text', text: JSON.stringify({ ok: true, tier: 'free', credit_usd: 0 }) }],
            isError: false,
          },
        }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    c.sessionId = 'sess-abc-123';
    const out = await c.callTool('vibe_balance', {});
    assert(out.ok === true && out.tier === 'free', 'callTool parses content[0].text into object');
    // 确认请求头携带 session id
  }

  // ── 3. tools/call SSE（event: message 帧）───────────────────────
  console.log('T3: tools/call (SSE frame)');
  {
    const fetchImpl = makeFetch([
      {
        match: () => true,
        contentType: 'text/event-stream',
        body: sseFrame({
          jsonrpc: '2.0',
          id: 3,
          result: {
            content: [{ type: 'text', text: JSON.stringify({ ok: true, api_key: 'vibedollar_xxx' }) }],
            isError: false,
          },
        }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    const out = await c.callTool('vibe_register', { email: 'a@b.com' });
    assert(out.ok === true && out.api_key === 'vibedollar_xxx', 'SSE frame parsed and content unwrapped');
  }

  // ── 4. 会话失效自动重建 ─────────────────────────────────────────
  console.log('T4: session not found → re-init + retry once');
  {
    let initCount = 0;
    const fetchImpl = makeFetch([
      {
        match: (u, init) => {
          const body = JSON.parse(init.body);
          return body.method === 'initialize';
        },
        contentType: 'text/event-stream',
        headers: { 'Mcp-Session-Id': 'sess-new-456' },
        body: () =>
          sseFrame({
            jsonrpc: '2.0',
            id: ++initCount,
            result: { protocolVersion: '2025-03-26', capabilities: {}, serverInfo: {} },
          }),
      },
      {
        match: (u, init) => {
          const body = JSON.parse(init.body);
          return body.method === 'tools/call';
        },
        contentType: 'application/json',
        body: (() => {
          let calls = 0;
          return () => {
            calls += 1;
            if (calls === 1) {
              return jsonFrame({ jsonrpc: '2.0', id: 9, error: { code: -32001, message: 'Session not found' } });
            }
            return jsonFrame({
              jsonrpc: '2.0',
              id: 10,
              result: { content: [{ type: 'text', text: JSON.stringify({ ok: true, retried: true }) }], isError: false },
            });
          };
        })(),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    await c.initialize(); // 真实用法: 先建会话
    const out = await c.callTool('vibe_balance', {});
    assert(out.ok === true && out.retried === true, 'auto re-init and retry succeeded');
    assert(initCount >= 2, 'initialize was called twice (original + rebuild)');
  }

  // ── 5. HTTP 非 2xx → McpHttpError ───────────────────────────────
  console.log('T5: HTTP 500 → McpHttpError');
  {
    const fetchImpl = makeFetch([
      {
        match: () => true,
        status: 500,
        contentType: 'application/json',
        body: jsonFrame({ error: 'boom' }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    let threw = null;
    try {
      await c.callTool('vibe_balance', {});
    } catch (e) {
      threw = e;
    }
    assert(threw instanceof McpHttpError, 'threw McpHttpError');
    assert(threw && threw.status === 500, 'status=500 captured');
  }

  // ── 6. isError=true → McpToolError ──────────────────────────────
  console.log('T6: isError=true → McpToolError');
  {
    const fetchImpl = makeFetch([
      {
        match: () => true,
        contentType: 'application/json',
        body: jsonFrame({
          jsonrpc: '2.0',
          id: 1,
          result: { content: [{ type: 'text', text: 'bad args' }], isError: true },
        }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    let threw = null;
    try {
      await c.callTool('vibe_balance', {});
    } catch (e) {
      threw = e;
    }
    assert(threw instanceof McpToolError, 'threw McpToolError');
  }

  // ── 7. 业务错误 {ok:false} 不抛, 正常返回 ───────────────────────
  console.log('T7: business error {ok:false} returns object');
  {
    const fetchImpl = makeFetch([
      {
        match: () => true,
        contentType: 'application/json',
        body: jsonFrame({
          jsonrpc: '2.0',
          id: 1,
          result: {
            content: [{ type: 'text', text: JSON.stringify({ ok: false, error: 'email already registered' }) }],
            isError: false,
          },
        }),
      },
    ]);
    global.fetch = fetchImpl;
    const c = new McpClient('https://mcp.test/mcp');
    const out = await c.callTool('vibe_register', { email: 'a@b.com' });
    assert(out.ok === false && out.error === 'email already registered', 'business error surfaced as object');
  }

  console.log('\nRESULT: ' + passed + ' passed, ' + failed + ' failed');
  process.exit(failed === 0 ? 0 : 1);
}

main().catch((e) => {
  console.error('TEST CRASH:', e);
  process.exit(1);
});
