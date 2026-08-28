// stream-deepseek.mjs — pi-ai 兼容 streamFn 直连 DeepSeek (chat completions SSE)
// 避免 pi-ai openai-completions api 与 DeepSeek 的兼容问题 (2026-08-22)

export async function* streamDeepseek(model, context, options = {}) {
  const apiKey = process.env.DEEPSEEK_API_KEY || "";
  const tools = (options.tools || []).map((t) => ({
    type: "function",
    function: { name: t.name, description: t.description, parameters: t.inputSchema || {} },
  }));

  // context.messages → OpenAI 格式
  const msgs = [];
  for (const m of context.messages || []) {
    if (m.role === "system") { msgs.push({ role: "system", content: m.content }); continue; }
    if (m.role === "toolResult") {
      const txt = typeof m.content === "string" ? m.content : JSON.stringify(m.content);
      msgs.push({ role: "tool", tool_call_id: m.toolCallId || "", content: String(txt).slice(0, 8000) });
      continue;
    }
    // user / assistant
    let text = "";
    const toolCalls = [];
    if (typeof m.content === "string") {
      text = m.content;
    } else if (Array.isArray(m.content)) {
      for (const p of m.content) {
        if (p?.type === "text") text += p.text || "";
        if (p?.type === "toolCall") {
          toolCalls.push({
            id: p.toolCallId,
            type: "function",
            function: { name: p.toolCall.name, arguments: typeof p.toolCall.arguments === "string" ? p.toolCall.arguments : JSON.stringify(p.toolCall.arguments) },
          });
        }
      }
    }
    const msg = { role: m.role, content: text || null };
    if (toolCalls.length) msg.tool_calls = toolCalls;
    msgs.push(msg);
  }

  const body = {
    model: "deepseek-chat",
    messages: msgs,
    stream: true,
    max_tokens: 2048,
    ...(tools.length ? { tools, tool_choice: "auto" } : {}),
  };

  let resp;
  try {
    resp = await fetch("https://api.deepseek.com/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${apiKey}` },
      body: JSON.stringify(body),
      signal: options.signal,
    });
  } catch (e) {
    yield { type: "error", reason: "error", error: { role: "assistant", content: [], stopReason: "error", errorMessage: String(e), timestamp: Date.now() } };
    return;
  }
  if (!resp.ok) {
    const errText = (await resp.text()).slice(0, 300);
    yield { type: "error", reason: "error", error: { role: "assistant", content: [], stopReason: "error", errorMessage: `HTTP ${resp.status}: ${errText}`, timestamp: Date.now() } };
    return;
  }

  // SSE 解析
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let text = "";
  let toolCalls = [];
  const partial = () => ({ role: "assistant", content: text ? [{ type: "text", text }] : [] });

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const line of lines) {
        const s = line.trim();
        if (!s.startsWith("data:")) continue;
        const data = s.slice(5).trim();
        if (data === "[DONE]") continue;
        let j;
        try { j = JSON.parse(data); } catch { continue; }
        const delta = j.choices?.[0]?.delta || {};
        if (delta.content) {
          text += delta.content;
          yield { type: "text_delta", contentIndex: 0, delta: delta.content, partial: partial() };
        }
        for (const tc of delta.tool_calls || []) {
          const idx = tc.index || 0;
          toolCalls[idx] ??= { id: tc.id || `call_${idx}`, type: "function", function: { name: "", arguments: "" } };
          if (tc.function?.name) toolCalls[idx].function.name += tc.function.name;
          if (tc.function?.arguments) toolCalls[idx].function.arguments += tc.function.arguments;
          yield { type: "toolcall_delta", contentIndex: 0, delta: tc.function?.name || tc.function?.arguments || "", partial: partial() };
        }
      }
    }
  } catch (e) {
    yield { type: "error", reason: "error", error: { role: "assistant", content: [], stopReason: "error", errorMessage: String(e), timestamp: Date.now() } };
    return;
  }

  const content = [];
  if (text) content.push({ type: "text", text });
  for (const tc of toolCalls) {
    content.push({ type: "toolCall", toolCallId: tc.id, toolCall: { name: tc.function.name, arguments: tc.function.arguments } });
  }
  const message = { role: "assistant", content, stopReason: toolCalls.length ? "toolUse" : "stop", usage: { totalTokens: 0 }, timestamp: Date.now() };
  yield { type: "done", reason: toolCalls.length ? "toolUse" : "stop", message };
}
