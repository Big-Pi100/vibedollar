/**
 * vibedollar MCP JSON-RPC over Streamable HTTP 客户端（浏览器版）。
 *
 * 协议要点（架构设计 §4.1）:
 *   - POST 到 {MCP_ENDPOINT}; 请求头: Content-Type: application/json,
 *     Accept: application/json, text/event-stream（服务端要求同时接受两种格式）
 *   - 先 initialize; 从响应头读取 Mcp-Session-Id 并缓存, 后续 tools/call 携带
 *   - 响应可能是单 JSON（Content-Type: application/json）或 SSE 分帧
 *     （text/event-stream, 形如 `event: message\r\ndata: {...}\r\n\r\n`）;
 *     _parseResponseBody() 双解析
 *   - 会话失效（-32001 session not found 等）→ 自动重建 initialize 后重试一次
 *   - 工具返回值包在 result.content[0].text（字符串）, callTool() 自动 JSON.parse
 *
 * 浏览器全局导出: window.McpClient / window.McpError 等;
 * Node 测试导出: module.exports。
 */
(function (global) {
  'use strict';

  var SESSION_NOT_FOUND_CODES = [-32001, -32002];

  /** 统一错误基类。 */
  function McpError(message) {
    this.name = 'McpError';
    this.message = message || '';
    if (Error.captureStackTrace) {
      Error.captureStackTrace(this, McpError);
    } else {
      this.stack = new Error(message).stack;
    }
  }
  McpError.prototype = Object.create(Error.prototype);
  McpError.prototype.constructor = McpError;

  /** 网络层失败（fetch 抛错 / 非 2xx）。 */
  function McpTransportError(message) {
    this.name = 'McpTransportError';
    this.message = message || 'MCP transport error';
    this.stack = new Error(this.message).stack;
  }
  McpTransportError.prototype = Object.create(McpError.prototype);
  McpTransportError.prototype.constructor = McpTransportError;

  /** HTTP 非 2xx。 */
  function McpHttpError(status, body) {
    this.name = 'McpHttpError';
    this.status = status;
    this.body = body;
    this.message = 'MCP HTTP ' + status;
    this.stack = new Error(this.message).stack;
  }
  McpHttpError.prototype = Object.create(McpError.prototype);
  McpHttpError.prototype.constructor = McpHttpError;

  /** 响应体解析失败。 */
  function McpParseError(message) {
    this.name = 'McpParseError';
    this.message = message || 'MCP parse error';
    this.stack = new Error(this.message).stack;
  }
  McpParseError.prototype = Object.create(McpError.prototype);
  McpParseError.prototype.constructor = McpParseError;

  /** JSON-RPC error 帧（含会话失效）。 */
  function McpRpcError(code, message, data) {
    this.name = 'McpRpcError';
    this.code = code;
    this.message = message || ('MCP RPC error ' + code);
    this.data = data;
    this.stack = new Error(this.message).stack;
  }
  McpRpcError.prototype = Object.create(McpError.prototype);
  McpRpcError.prototype.constructor = McpRpcError;

  /** 工具 isError=true（参数校验失败等; 正常业务错误以 {ok:false} 返回, 不抛）。 */
  function McpToolError(tool, message) {
    this.name = 'McpToolError';
    this.tool = tool;
    this.message = 'tool "' + tool + '" failed: ' + message;
    this.stack = new Error(this.message).stack;
  }
  McpToolError.prototype = Object.create(McpError.prototype);
  McpToolError.prototype.constructor = McpToolError;

  /**
   * MCP Streamable HTTP 客户端。
   *
   * @param {string} endpoint  MCP HTTP 端点（如 https://mcp.vibedollar.net/mcp）
   * @param {Object} [options]
   * @param {Object} [options.clientInfo]  initialize 的 clientInfo
   * @param {string} [options.protocolVersion]  协议版本, 默认 2025-03-26
   * @param {Function|Object} [options.headers]  每次请求附加的请求头
   *        （函数返回对象, 或静态对象）; 用于携带 Authorization: Bearer <api_key>
   * @param {number} [options.timeoutMs]  fetch 超时, 默认 30000
   */
  function McpClient(endpoint, options) {
    options = options || {};
    this.endpoint = endpoint;
    this.sessionId = null;
    this.nextId = 1;
    this.initialized = false;
    this.clientInfo = options.clientInfo || { name: 'vibedollar-web', version: '1.0' };
    this.protocolVersion = options.protocolVersion || '2025-03-26';
    this.extraHeaders = options.headers || {};
    this.timeoutMs = options.timeoutMs || 30000;
  }

  /** 显式初始化（重置会话, 失败可重试; 并发调用去重 — 只初始化一次）。 */
  McpClient.prototype.initialize = async function () {
    if (this._initPromise) {
      return this._initPromise;
    }
    this.sessionId = null;
    this._initPromise = (async () => {
      var result = await this._request(
        'initialize',
        {
          protocolVersion: this.protocolVersion,
          capabilities: {},
          clientInfo: this.clientInfo,
        },
        { retryOnSession: false }
      );
      this.initialized = true;
      // 可选通知: 告知服务端客户端已完成初始化（失败不阻塞）
      try {
        await this._sendNotification('notifications/initialized', {});
      } catch (e) {
        /* 忽略 */
      }
      return result && result.result ? result.result : {};
    })();
    try {
      return await this._initPromise;
    } finally {
      this._initPromise = null; // 完成后清除, 失败后可重试
    }
  };

  /**
   * 调用 MCP 工具并自动解包。
   * @param {string} name  工具名（如 vibe_register）
   * @param {Object} [args]  工具参数
   * @returns {Promise<Object>}  result.content[0].text 的 JSON.parse 结果
   *         （如 {ok:true, api_key:...}）; 业务错误以 {ok:false} 返回, 不抛异常
   */
  McpClient.prototype.callTool = async function (name, args) {
    var msg = await this._request('tools/call', { name: name, arguments: args || {} });
    var result = msg.result || {};
    var text = this._contentText(result);
    if (result.isError) {
      throw new McpToolError(name, text || 'isError=true');
    }
    if (!text) {
      return {};
    }
    try {
      return JSON.parse(text);
    } catch (e) {
      // 工具返回非 JSON 文本（不预期, 兜底为可读错误对象）
      return { ok: false, error: text };
    }
  };

  /** 内部: 发送一条 JSON-RPC 请求, 返回解析后的消息帧。 */
  McpClient.prototype._request = async function (method, params, opts) {
    opts = opts || {};
    // 初始化屏障: 除 initialize 自身外, 所有请求必须先完成 initialize —
    // 否则 FastMCP 对无 Mcp-Session-Id 的 tools/call 返回 HTTP 400
    // (刷新页面时 loadBalance 抢先发请求的竞态根因, 2026-08-30)
    if (method !== 'initialize' && !this.initialized) {
      await this.initialize();
    }
    var retryOnSession = opts.retryOnSession !== false;
    var id = this.nextId++;
    var body = { jsonrpc: '2.0', id: id, method: method, params: params || {} };

    var headers = this._buildHeaders();
    var resp;
    try {
      resp = await this._fetchWithTimeout(body, headers);
    } catch (err) {
      throw new McpTransportError('network error: ' + (err && err.message ? err.message : err));
    }

    this._captureSessionId(resp.headers);

    var contentType = resp.headers.get('content-type') || '';
    var text = await resp.text();

    if (!resp.ok) {
      var errBody = null;
      try {
        errBody = this._parseResponseBody(contentType, text);
      } catch (e) {
        /* 保留原始文本 */
      }
      throw new McpHttpError(resp.status, errBody !== null ? errBody : text);
    }

    var msg;
    try {
      msg = this._parseResponseBody(contentType, text);
    } catch (e) {
      throw new McpParseError('failed to parse MCP response: ' + e.message);
    }

    if (msg && msg.error) {
      var code = msg.error.code;
      if (retryOnSession && SESSION_NOT_FOUND_CODES.indexOf(code) !== -1) {
        // 会话失效: 重建 initialize 后重试一次
        await this._request(
          'initialize',
          {
            protocolVersion: this.protocolVersion,
            capabilities: {},
            clientInfo: this.clientInfo,
          },
          { retryOnSession: false }
        );
        this.initialized = true;
        return this._request(method, params, { retryOnSession: false });
      }
      throw new McpRpcError(code, msg.error.message || ('MCP RPC error ' + code), msg.error.data);
    }
    return msg;
  };

  /** 内部: 发送 JSON-RPC 通知（无 id, 不等待响应）。 */
  McpClient.prototype._sendNotification = async function (method, params) {
    var body = { jsonrpc: '2.0', method: method, params: params || {} };
    var headers = this._buildHeaders();
    await this._fetchWithTimeout(body, headers);
  };

  /** 组装请求头（合并用户附加头）。 */
  McpClient.prototype._buildHeaders = function () {
    var headers = {
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
    };
    if (this.sessionId) {
      headers['Mcp-Session-Id'] = this.sessionId;
    }
    var extra = this.extraHeaders;
    if (typeof extra === 'function') {
      extra = extra();
    }
    if (extra && typeof extra === 'object') {
      Object.keys(extra).forEach(function (k) {
        if (extra[k] != null && extra[k] !== '') {
          headers[k] = extra[k];
        }
      });
    }
    return headers;
  };

  /** fetch 封装（AbortController 超时; 不携带 cookie）。 */
  McpClient.prototype._fetchWithTimeout = function (body, headers) {
    var endpoint = this.endpoint;
    var timeoutMs = this.timeoutMs;
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    if (controller) {
      timer = setTimeout(function () {
        controller.abort();
      }, timeoutMs);
    }
    var init = {
      method: 'POST',
      headers: headers,
      body: JSON.stringify(body),
      credentials: 'omit',
      cache: 'no-store',
    };
    if (controller) {
      init.signal = controller.signal;
    }
    return fetch(endpoint, init).then(
      function (resp) {
        if (timer) {
          clearTimeout(timer);
        }
        return resp;
      },
      function (err) {
        if (timer) {
          clearTimeout(timer);
        }
        throw err;
      }
    );
  };

  /** 从响应头捕获会话 id（Streamable HTTP 规范: Mcp-Session-Id）。 */
  McpClient.prototype._captureSessionId = function (respHeaders) {
    if (!respHeaders) {
      return;
    }
    var sid = null;
    if (typeof respHeaders.get === 'function') {
      sid = respHeaders.get('mcp-session-id');
    }
    if (!sid && respHeaders.forEach) {
      // 兼容大小写变体
      respHeaders.forEach(function (v, k) {
        if (k.toLowerCase() === 'mcp-session-id' && !sid) {
          sid = v;
        }
      });
    }
    if (sid) {
      this.sessionId = sid;
    }
  };

  /**
   * 响应体双解析:
   *  - text/event-stream → 按空行切块, 每块收集 `data:` 行（SSE 多行用 \n 拼接）,
   *    返回首个含 jsonrpc 的可解析 JSON;
   *  - 其他（application/json）→ 整体 JSON.parse。
   */
  McpClient.prototype._parseResponseBody = function (contentType, text) {
    var ct = String(contentType || '').toLowerCase();
    if (ct.indexOf('text/event-stream') !== -1) {
      var blocks = String(text).split(/\r?\n\r?\n/);
      for (var i = 0; i < blocks.length; i++) {
        var dataLines = [];
        var lines = blocks[i].split(/\r?\n/);
        for (var j = 0; j < lines.length; j++) {
          var line = lines[j];
          if (line.indexOf('data:') === 0) {
            dataLines.push(line.slice(5).replace(/^\s+/, ''));
          }
        }
        if (dataLines.length === 0) {
          continue;
        }
        var payload = dataLines.join('\n');
        try {
          var parsed = JSON.parse(payload);
          if (parsed && parsed.jsonrpc) {
            return parsed;
          }
        } catch (e) {
          /* 继续尝试下一块 */
        }
      }
      throw new McpParseError('no valid JSON-RPC message in SSE response');
    }
    return JSON.parse(String(text));
  };

  /** 取 result.content[] 里第一个 text 内容。 */
  McpClient.prototype._contentText = function (result) {
    var content = result && result.content;
    if (Array.isArray(content)) {
      for (var i = 0; i < content.length; i++) {
        var item = content[i];
        if (item && item.type === 'text' && typeof item.text === 'string') {
          return item.text;
        }
      }
    }
    return '';
  };

  // ── 导出 ──────────────────────────────────────────────
  var api = {
    McpClient: McpClient,
    McpError: McpError,
    McpTransportError: McpTransportError,
    McpHttpError: McpHttpError,
    McpParseError: McpParseError,
    McpRpcError: McpRpcError,
    McpToolError: McpToolError,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  if (global) {
    global.McpClient = McpClient;
    global.McpError = McpError;
    global.McpTransportError = McpTransportError;
    global.McpHttpError = McpHttpError;
    global.McpParseError = McpParseError;
    global.McpRpcError = McpRpcError;
    global.McpToolError = McpToolError;
  }
})(typeof window !== 'undefined' ? window : globalThis);
