# AOCI 操作手册（vibedollar）

> 这份文件是**人写的**，不会被 AOCI 自动重写（`AGENTS.md` 里的 `aoci:begin/end` 段是 `aoci init`
> 生成的通用合同，`analyze` 会刷新它，**不要往里加项目特定内容**）。
>
> 内容全部来自 2026-10-19 第一次落地时的真实操作，包括踩过的坑。

---

## 一、日常闭环（改完代码后）

> ⚠️ **CLI 里没有 `aoci maintain`、也没有 `aoci overview`**（rc21 实测均报 `unknown command`）。
> `maintain` / `overview` 都是 **MCP 工具**名（`aoci_maintain` / `aoci_overview`），不要当命令敲。

### 1. 拿候选（只能走 MCP）

对象改完、到最终稳定状态后再调，不要在中间状态反复调。

```jsonc
mcp__aoci__aoci_maintain({})
// → code_plan.batch_id                         整批提交时填进 code_batch_id
// → candidates[].candidate_id / path / source_sha256   原样保留，一个字都别手打
```

### 2. 整批作者化后一次提交（MCP）

```jsonc
mcp__aoci__aoci_update_entry({
  code_batch_id: "<code_plan.batch_id>",   // 不是 authoring_batch.batch_identity，两者不是一个东西
  entries: [{ candidate_id, path, source_sha256, new_entry }]
})
```

`remaining` 非零 → 立刻再调 `aoci_maintain`，直到 `remaining=0`（中间不问用户）。

### 3. 证明对齐（CLI）

```bash
aoci verify && aoci check
aoci index agent guide --agent codex   # --agent 必填，取值 codex | claude | cursor
# 期望 stage=aligned complete=true next_action=none
```

CLI 侧另有三个入口，**都不签发候选身份**：
- `aoci index update` —— 只看漂移**分类**（changed / new / pending_curation / skipped_missing …）
- `aoci update-entry --path … --entry … --source-sha256 …` —— 单条直写，该 hash 仍须来自 `aoci_maintain`
- 批量走 staged 协议：`aoci index entries check` → `diff` → `apply`（`recover` 收尾）

**判定标准**：`check` 输出「✓ 可提交（Entries 漂移/待策展/字典/格式/草稿 五净）」才算干净。

### 什么时候**不该**调 aoci_maintain

- 纯只读问答、分析、版本核验
- 受管对象还在改动中（会拿到一批马上又失效的候选）
- 已经 `aligned=true` 且 `refresh_status=refresh_not_required`

---

## 二、条目怎么写（FRAS v2）

### 格式

```
文件名[标签]: F:职责 | R:关系 | A:锚点 | S:不可推论的事实
```

**文件名写裸名，不写目录前缀** —— AOCI 按段目录（`===E:/vibedollar/xxx/===`）自动拼路径。
写了前缀会告警「条目文件名含目录前缀，已归一为裸文件名」（不阻断，但没必要）。

### 标签 = A + B + C + E

| 位 | 含义 | 常用值 |
|---|---|---|
| **A 层** | C 共享基础 / **E 入口边界** / **A 应用编排** / **D 领域逻辑** / K 算法 / M 中间件 / **P 持久化** / **I 集成适配** / R 运行基础 / L 库 / **F 声明配置** / **O 运维交付** / **T 测试验证** / S 文档规范 / X 开发工具 / Z 其他 | |
| **B 模块** | G 跨域通用 / U 用户交互 / **B 核心业务** / **D 数据状态** / I 身份权限 / **N 网络协议** / M 消息事件 / S 安全隐私 / **C 配置策略** / **O 可观测性** / R 可靠性恢复 / P 性能资源 / **W 流程调度** / **A 分析智能** / V 构建发布 / **Q 质量保障** | |
| **C 重要度** | 9 最高 → 1 最低 | 核心链路 9，工具/守卫 8，一次性脚本 6，文档 3–7 |
| **E 规模** | **L >400 行 / M 200–400 / S 100–200 / T <100**（按 `grep -c ''` 的实际行数） | 必须与行数一致，否则 verify 报「E 规模档位错配」 |

**易错点**：`sub_pull.py` 是 `[DW9L]`（领域逻辑 + 流程调度），**不是** `[CG9L]`。
A 层不是"越通用越好"，要按对象的真实角色选。取 Header 看字典，不要凭记忆。

### 字段配额（超了会被拒）

| 字段 | 上限 |
|---|---|
| F | ≤ 160 字 |
| R | ≤ 360 字 / 8 项 |
| A | ≤ 400 字 / 6 项 |
| **S** | **按 C 档位**：C9–8 ≤ 600 字（**token 上限 200**）、C7–4 ≤ 200（token 上限 80）、C3–1 ≤ 50 |

> S 的 token 按 UTF-8 字节 / 3 计，一个中日韩汉字 ≈ 1 token。
> 超了会报 `entry_field_budget_exceeded`，要求**压缩语义**——不是机械截断。

### S 字段的准入（最容易写歪的一栏）

只写**不可推论、且能防止错误**的事实。具体来说：

- ✅ 真实踩过的坑（带日期与实测数字最有说服力）
- ✅ 违反直觉的约束（"上游不支持按分数排序"、"水的位是 `>=` 语义，重取边界那条是刻意的"）
- ✅ 双真源/废弃副本（"真值在 site/deploy/，本文件已废弃"）
- ✅ 平台/环境限制（"`--check` 只能在对端机跑"）
- ❌ 从 F/R/A 能推出来的东西
- ❌ 泛泛的"要注意质量"

**对 C7+ 对象写 `S:-` 前**，必须先在真正决定行为的地方找过一圈（实现、拦截器、SQL、配置、
模板），确认没有会让人踩的东西。**没看就写 `S:-` 与编造同等错误。**

---

## 三、Scope（作用域）变更流程

> 这是一条**必走人工审批**的路径，且有一个致命时序陷阱。

```bash
# 1. 改 .aoci/config.json（exclude_dirs 或 managed_scope.rules）
# 2. 生成变更单
aoci scope activate

# 3. 【必须由真人执行】审批 + 应用
aoci scope approve --preview-file <...> --actor <id> --out-file <...>
aoci scope apply   --preview-file <...> --approval-file <...>
```

> **两种审批产物别混**（2026-10-21 对 `--help` 实测）：
> - `--approval-file` 收 `managed-scope-change-approval/v2`（常规路径，上面这条）
> - `--authorization-file` 收 `aoci-policy-bound-approval/v1`（**项目启用了 policy-bound 审批时**才用它，
>   两者不是同一份产物，传错会校验失败）
> 你的项目走哪种，看 `.aoci/config.json` 的 policy 配置，不要靠猜。

### ⚠️ 时序陷阱（我栽过一次）

**`scope activate` 生成 preview 之后，到 `scope apply` 完成之前，不能修改任何文件、
不能 git commit。**

第一次失败就是因为在生成 preview 后提交了一次 commit，Git HEAD 变了，
`apply` 报 `managed_scope_replay_mismatch`（replay 校验把 HEAD 算进了指纹）。

### 规则语法（踩过的坑）

- **`exclude_dirs` 是「任意层级同名目录」匹配，不是路径前缀！**
  写 `pipeline` 会把 `vibedollar_v2/pipeline/` 一起排掉（实测误伤 44 个核心文件）。
  → 要只排顶层，用 `managed_scope.rules` 的 glob：`pipeline/**`
- `rule_id` 必须**四段式**（`vibedollar-top-pipeline-exclude`），两段式报
  `managed_scope_rule_metadata_invalid`；且需要 `created_by` 字段
- **`order` 数字越大优先级越高**（不是越小越优先）

### 当前作用域（2026-10-19 定稿）

| 角色 | 数量 | 内容 |
|---|--:|---|
| index | **117** | `vibedollar_v2/` 全部 48 + 根目录 30 + 核心 scripts 39 |
| observe | 2,516 | `scripts/` 下 171 个一次性/运维脚本（跟踪指纹但不写条目） |
| exclude | 2,143 | `_tools/`、`tests/`、`pipeline/`、`docs/`、`knowledge/`、`data/` 等 |

---

## 四、overview + attestation（建立"认知可靠"收据）

```bash
aoci_overview                      # 按 chunk_tokens=7000 自动分块
# → continuation_required=true 时，原样带 next_cursor 继续，直到 completed=true
#   中途不得用 search / get_entries / scope 补齐
```

113 条 ≈ 12,619 tokens → 2 块。

### 提交

`host_delivery_confirmation`（`body_sha256` + `body_bytes` + `end_marker_observed`）
与 `model_cognition_attestation` 可**一次提交**，也可分两次（服务端记住已到的一半）。

### Challenge 答题的命门：ordinal 怎么数

**challenge ordinal = 正式 Entry 序列的 1-based 位置。**

**不计数**：Header、注释行、空行、`===路径===` 段头、`AOCI Cognition Asset` 行、
Chunk Marker、Receipt、Metadata。

只数真正的条目行（`文件名[标签]: F:...`）。数错了后面全错。

### 判定与档位

| 结果 | 条件 |
|---|---|
| `pass` | ≥80% ordinal 完全正确，且对象身份至多失手一处 |
| `partial` | 未达上述，但信封身份正确 |
| `fail` | 信封身份不符，或全错 |

通过后 `cognition_level=4` / `cognition_governed` / `model_full_cognition_reliable=true`。

---

## 五、校验拦下的四类真实错误（2026-10-19 实测）

都被精确指出、且只允许改指定字段、其余候选逐字节不变：

| 错误码 | 现象 | 怎么改 |
|---|---|---|
| `code_candidate_id_mismatch` | candidate_id 抄错一位（`4e3` vs `4a2`） | 从 maintain 响应原样复制，别手打 |
| `impact_object_identity_invalid` | 条目里写了目录前缀（`pipeline/__init__.py`） | 改裸文件名（`__init__.py`） |
| `entry_field_budget_exceeded` | S 222 tokens > C9 档位 200 | 压缩语义重写，不要截断 |
| E 规模档位错配（verify 告警） | 106 行标成 T | 改 S；或用 `maintain(intent=cognition_optimization)` 走复核 |

> `cognition_optimization` 是 aligned 状态下唯一允许复核已存在条目的入口，
> 用完 `optimization.state=complete` 且 `replaced` 计数加一。

---

## 六、工具链前置

- 二进制：`E:/AOCI-CODE/build/aoci.exe`（rc21；本机无 Go，从官方 release 下载）
- MCP 配置：`~/.workbuddy/mcp.json` 里的 `aoci` 项，
  **路径必须用正斜杠**（Git Bash 的 MSYS 转换会把 `E:\\...` 变成 `E://...`）
- 本机测试 MCP 握手要保持 stdin 打开：`{ printf '...'; sleep 10; } | aoci mcp`

---

## 七、已知遗留

- `vibedollar_v2/docs/home_v2_preview.png` 是二进制，AOCI 跳过（`code_skipped: binary`）
- 条目里刻意保留了带日期的历史事实（如 2026-09-06 移除 SQLite 双后端、
  2026-09-17 丢可执行位事故）——它们不是漂移，是防重复踩坑的证据，**不要当过期信息删掉**
