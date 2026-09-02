// system_review — 系统级审视 workflow（固化于 2026-08-31）
//
// 用法: workflow 调用，args 传入:
//   { "target": "审视目标（功能/模块/文档描述）",
//     "files": ["相关文件路径（可选——子 agent 自行读取）"],
//     "context": "补充上下文（可选）" }
//
// 流程: 六问并行（每问一个独立子 agent 读文件核实）→ 汇总 agent 产出审视报告。
// 原则（docs/process/system-review-checklist.md）:
//   - 区分 open_item（答不出——不猜测）与 gap（答出但未实现）
//   - 每条缺口给出落地出路: 落文档 / 落任务 / 落机制
//   - 报告供用户裁判（对齐 D5 人工审批——审视框架按采纳率迭代）
//
// 脚本本体不含 args（args 是运行时输入）——本文件是可复用模板。

const { target = "", files = [], context = "" } = args || {};

if (!target) {
  throw new Error("缺少 args.target —— 必须指明审视目标");
}

const QUESTIONS = [
  { key: "input", title: "① 入料", ask: "它从哪来？所有输入源都接上了吗？有没有漏掉的真实数据源？" },
  { key: "output", title: "② 出料", ask: "它的产出流向谁？有没有遗漏的消费者/下游流程？" },
  { key: "selfloop", title: "③ 自身", ask: "它自身有反馈/优化闭环吗？还是单向管道（如 usage 计数≠有效性）？" },
  { key: "ownership", title: "④ 归属", ask: "它属于哪个系统（内部 vs 产品）？边界清晰吗？数据流向明确吗？" },
  { key: "overlap", title: "⑤ 重叠", ask: "系统里已有类似能力/流程吗？会冲突或重复吗？边界怎么划？" },
  { key: "role", title: "⑥ 角色", ask: "我方（营销自动化）在这里是消费者还是开发者？有角色漂移吗？" },
];

const schema = {
  type: "object",
  properties: {
    question: { type: "string" },
    findings: {
      type: "array",
      items: {
        type: "object",
        properties: {
          issue: { type: "string" },
          severity: { enum: ["critical", "major", "minor", "ok"] },
          detail: { type: "string" },
        },
        required: ["issue", "severity"],
        additionalProperties: false,
      },
    },
    open_items: { type: "array", items: { type: "string" } },
    verdict: { type: "string" },
  },
  required: ["question", "findings", "open_items", "verdict"],
  additionalProperties: false,
};

phase("六问并行审视");
const results = await parallel(
  QUESTIONS.map((q) => () =>
    agent(
      `你是系统架构审视员。对以下目标做【${q.title}】维度的审视。

审视目标: ${target}
相关文件: ${files.join("、") || "（未指定——自行探查工作区）"}
补充上下文: ${context || "（无）"}

你的问题: ${q.ask}

方法（严格遵守）:
- 先读相关文件/文档确认事实——不要凭记忆、不要编造
- 区分两类输出: 答不出 = open_items（明确写"无法确认"——不猜测）;
  答出但"未实现/未设计/未接" = 缺口（severity 非 ok）
- 只做本维度，不要跨维度发散

输出: 本维度发现（issue+severity+detail）+ 开放项 + 一句话结论。`,
      { schema, label: q.title, phase: "六问并行审视" }
    )
  )
);

phase("汇总审视报告");
const final_report = await agent(
  `你是系统审视汇总员。整合 6 个维度的审视结果，产出最终系统审视报告。

审视目标: ${target}

六个维度的发现（JSON）:
${JSON.stringify(results, null, 2)}

输出要求（markdown 报告，中文）:
1. 总体判断——是否存在系统级问题（1 段）
2. 缺口清单——按严重度排序（critical/major/minor），每条含: 缺口、证据、影响
3. 每条缺口的落地建议——落文档 / 落任务 / 落机制（三选一或组合，注明落点）
4. 开放项——无法确认的事实（需用户/主程序确认）
5. 引用 docs/process/system-review-checklist.md 六问——标注哪些维度命中缺口`,
  { label: "汇总", phase: "汇总审视报告" }
);

return {
  target,
  date: new Date().toISOString().slice(0, 10),
  per_question: results,
  final_report,
};
