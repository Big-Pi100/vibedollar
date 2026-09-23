#!/usr/bin/env node
// vibedollar-ops runner — pi-mono Agent 壳 (cron 触发型, 非常驻)
// 用法: node runner.mjs <task>    task = inspect | backup-logs | backup-data | rotate
// 读 SOUL.md + AGENTS.md 作 systemPrompt, 工具 = bash (调 scripts/ 下既定脚本)
import { readFileSync } from "node:fs";
import { execSync } from "node:child_process";
import { Agent } from "@earendil-works/pi-agent-core";
import { streamDeepseek } from "./stream-deepseek.mjs";

const OPS = "/opt/vibedollar-ops";
const task = process.argv[2] || "inspect";

// ---- DeepSeek 直连 (自定义 streamFn) ----
const deepseekModel = { id: "deepseek-chat", name: "DeepSeek Chat" };

// ---- bash 工具 (只执行 scripts/ 下既定脚本) ----
const bashTool = {
  name: "bash",
  description: "在运维机上执行 /opt/vibedollar-ops/scripts/ 下的既定运维脚本",
  inputSchema: {
    type: "object",
    properties: {
      script: { type: "string", description: "脚本名: inspect.py | backup.sh | rotate.sh" },
      args: { type: "string", description: "参数 (如 'logs'/'data'; inspect.py 用 --quiet)" },
    },
    required: ["script", "args"],
  },
  execute: async ({ script, args }) => {
    const allowed = new Set(["inspect.py", "backup.sh", "rotate.sh"]);
    if (!allowed.has(script)) return { ok: false, err: `script 不在白名单: ${script}` };
    try {
      const out = execSync(
        `cd ${OPS} && timeout 150 python3 scripts/${script} ${args} 2>&1 || timeout 150 bash scripts/${script} ${args} 2>&1`,
        { encoding: "utf-8", timeout: 160000 }
      );
      return { ok: true, output: out.slice(0, 4000) };
    } catch (e) {
      return { ok: false, err: String(e.message || e).slice(0, 800) };
    }
  },
};

// ---- 任务定义 ----
const TASKS = {
  inspect: "执行巡检: bash 工具调用 inspect.py 参数 '--quiet'。确认输出含报告, 总结关键状态(服务/心跳/数据/异常), 150 字内。",
  "backup-logs": "执行日志备份: bash 调用 backup.sh 参数 'logs'。确认 run_log 与 services.log 备份成功, 50 字内。",
  "backup-data": "执行数据备份: bash 调用 backup.sh 参数 'data'。确认 2 个 DB 与 site 备份成功, 50 字内。",
  rotate: "执行备份轮转: bash 调用 rotate.sh 参数 ''。确认 7 天保留策略执行, 50 字内。",
};

// ---- 确定性执行 (2026-08-22 修复: LLM 决策不稳, 任务先直执行脚本) ----
// 任务映射 → 实际脚本命令 (保证巡检/备份必然执行)
const SCRIPT_MAP = {
  inspect: `python3 ${OPS}/scripts/inspect.py`,
  "backup-logs": `bash ${OPS}/scripts/backup.sh logs`,
  "backup-data": `bash ${OPS}/scripts/backup.sh data`,
  rotate: `bash ${OPS}/scripts/rotate.sh`,
};
const runResult = (() => {
  try {
    // 2026-09-23: inspect.py 内部的 ops_check 已涨到 128-152s (post_store 622 万行), 外层这两个
    //   超时必须跟着放宽 —— 否则内层放宽了、外层还是 280s 砍掉, 巡检照样静默失败。
    const out = execSync(`cd ${OPS} && timeout 420 ${SCRIPT_MAP[task] || SCRIPT_MAP.inspect} 2>&1`,
      { encoding: "utf-8", timeout: 440000 });
    return { ok: true, out: out.slice(-3000) };
  } catch (e) {
    return { ok: false, out: String(e.message || e).slice(-1000) };
  }
})();

// ---- 组装 ----
const soul = readFileSync(`${OPS}/agent/SOUL.md`, "utf-8");
const agents = readFileSync(`${OPS}/agent/AGENTS.md`, "utf-8");
const systemPrompt = `${soul}\n\n${agents}\n\n当前任务: ${TASKS[task] || TASKS.inspect}`;
const model = deepseekModel;

const agent = new Agent({
  streamFn: (m, ctx, opts) => streamDeepseek(m, ctx, { ...opts, tools: [bashTool] }),
  initialState: {
    systemPrompt,
    model,
    thinkingLevel: "low",
    tools: [bashTool],
    messages: [],
  },
});

// agent 读执行结果 → 智能总结 (执行已保证, agent 负责分析与摘要)
await agent.prompt(
  `任务 ${task} 已确定性执行。执行输出摘要:\n${runResult.out.slice(0, 1500)}\n\n请总结执行结果(150 字内): 成功/失败、关键状态、异常项。`
);
const { readdirSync } = await import("node:fs");
const latest = readdirSync(OPS + "/reports")
  .filter((f) => f.endsWith(".md")).sort().at(-1);
process.stdout.write(`[vibedollar-ops] 任务 ${task} ${runResult.ok ? "✅" : "❌"} | 报告: reports/${latest || "(无)"}\n`);
process.stdout.write(`执行摘要: ${runResult.out.split("\n").slice(-4).join(" | ").slice(0, 400)}\n`);
// agent 总结文本
const lastMsg = agent.state.messages.at(-1);
const c = lastMsg?.content;
const txt = Array.isArray(c)
  ? c.map((p) => p?.text || "").join("").trim()
  : typeof c === "string" ? c : "";
if (txt) process.stdout.write(txt + "\n");
