# 对外文案优化待办（2026-10-21 重建）

> 原清单文件已丢失（memory 有记录，文件不存在）。本清单按**当前实际扫描**重建，
> 不引用旧结论。与旧记录的差异见文末。

## 一、已达标（不用再动）

| 项 | 结果 | 验证方式 |
|---|---|---|
| 定价一致 | `TIER_LIMITS` / `payment/config.py` / `site/pricing.html` / SKILL frontmatter 四处一致：Free 1,000 · Starter $19(5,000) · Pro $79(30,000)；人民币 ¥99 / ¥399 | 读代码 + grep 页面 |
| AI 营销腔词 | **0 处**（delve / leverage / seamless / robust / cutting-edge / elevate / unlock the power / in today's / it's worth noting） | grep -i |
| 旧工具名 | **0 处**（本轮修掉最后 3 处，见下） | grep 全部已删名 |

## 二、本轮已修（功能性错误优先于文风）

| 文件 | 问题 | 处理 |
|---|---|---|
| `README.md` L41 | 表格写 `vibe_register / vibe_verify` —— `vibe_verify` 已并入 `vibe_register(mode=verify)` | 改为单工具并说明 `mode` |
| `README.md` L45 | `vibe_submit_score` —— 已改名 `vibe_score`，且与下一行完全重复 | 删该行，内容合并进 `vibe_score` |
| `README.md` L43/47 | `vibe_subscribe` 出现两次（两套描述） | 合并为一行 |
| `README.md` L31 | 正文引用 `vibe_submit_score` | 改 `vibe_score` |

结果：工具表 **9 行 → 7 行**，无重复、无已删工具名。

## 三、进度（2026-10-21 已执行）

| 范围 | 清理前 | 现在 |
|---|--:|--:|
| 站点 HTML | 47（字符 27 + `&mdash;` 20）| **0** |
| skill 包正文 | 313 | **17**（全在 `data/sd_*.md`）|
| 根 README | 1 | **0** |
| 代码块（不动） | 27 | 26 |

**剩余 17 处 = `data/sd_345.md`(6) / `sd_355.md`(6) / `sd_362.md`(5)**：
真实订阅样例，owner 之前明确定过「内容不换」，所以标点也没动，等确认。

### 实际替换原则（不是机械替换）

| 语境 | 换成 | 例 |
|---|---|---|
| 引出解释/列举 | `: ` | `Where leads come from: posts/comments...` |
| 转折/补充条件 | `; ` | `TARGET_LANG: [en, zh]; the same language throughout` |
| 并列插入 | `, ` | `(a direct demand post, ...), alongside...` |
| 独立完整句 | `. ` | `The demand is already there. We surface it.` |
| 插入语 | 括号 | `(both sides are users; ...)` |
| `<title>` 分隔 | `\|` | `Terms of Service \| vibedollar` |
| 中文语境 | `，` / `：` | `（参考，按需加载）` |
| 表格里单独的 `\| — \|` | **不动** | 那是"无"的占位符，不是标点 |

### ⚠️ 自动替换试过，不可接受

第一版用「em dash 统一换逗号」，产出 `replacement ,  the sd`（双空格）+ 逗号堆砌，
可读性反而下降。**已回滚，改按行逐条指定标点**（SKILL.md 168 处分三批）。

## 四、原计划（已完成，留档）

### P1 对外页面 —— 访客第一眼，改动风险低

| 文件 | em dash（正文） | 备注 |
|---|--:|---|
| `site/app.html` | 13 | 应用界面文案。改前确认不破坏 JS 模板字符串 |
| `site/terms.html` | 5 | 法律文本：只换标点，**不改语义**，逐句改 |
| `site/privacy.html` | 3 | 同上 |
| `site/index.html` | 3 | 首页上一轮清过 20 处，余下是后续新增段落 |
| `site/pricing.html` | 1 | |
| `site/account.html` | 1 | |
| `site/404.html` | 1 | |
| **小计** | **27** | |

### P2 skill 包 —— agent 会读的全部 md，共 20 个文件 / 正文 313 处

⚠️ **口径说明**：上一版清单只统计了 4 个根文件就下结论，实际 `scripts/` 和 `references/` 才是大户。
下表是全包 `glob('**/*.md')` 扫出来的真实分布（代码块内的 27 处**一律不动**，改了可能变语义）。

| 文件 | 正文 | 代码块 | 性质 |
|---|--:|--:|---|
| `SKILL.md` | **169** | 20 | 主手册，**最不能出错** |
| `README.md` | 19 | 0 | 仓库门面 |
| `scripts/sd_gen.md` | 19 | 0 | agent 工作流脚本 |
| `scripts/kw_opt.md` | 16 | 0 | 同上 |
| `scripts/kw_init.md` | 15 | 0 | 同上 |
| `references/billing.md` | 12 | 0 | 计费说明 |
| `scripts/judge_prompt.md` | 11 | 0 | 提示词模板 |
| `scripts/eng_sys_core.md` | 7 | 0 | |
| `SKILL-DESIGN-GUIDE.md` | 6 | 0 | 设计说明 |
| `data/sd_345.md` / `sd_355.md` | 6 + 6 | 0 | 真实订阅样例（owner 已决定保留内容） |
| `data/sd_362.md` | 5 | 0 | |
| `scripts/kw_mine.md` | 5 | 0 | |
| `references/use-cases.md` | 4 | 1 | |
| `README.zh-CN.md` | 3 | 0 | |
| `references/billing.zh-CN.md` | 3 | 0 | |
| `SKILL.zh-CN.md` | 2 | 2 | |
| `references/mcp-config.md` | 2 | 0 | |
| `references/use-cases.zh-CN.md` | 2 | 0 | |
| `scripts/jev_gen.md` | 1 | 4 | |
| **合计** | **313** | **27** | |

**分批策略**（不许一次改完）：

1. `SKILL.md` 按章节切（如 §〇-§二 / §三-§五 / §六-§九），每批改完立刻跑两条守卫
2. `scripts/*.md` 与 `references/*.md` 按文件改，一次 2-3 个
3. `data/sd_*.md` 是真实订阅样例，**内容 owner 已定保留**，改标点前先问

每批必跑：

```bash
python scripts/check_skill_doc_calls.py          # 文档里的工具调用与真实签名一致
python tests/test_doc_contract_guards.py         # 契约守卫
```

### P3 根 README

`README.md` 正文 1 处。中文「——」不算违规，只有英文 em dash 计入。

## 五、部署流程（本轮踩到坑，已修脚本）

1. `humanizer` 过一遍（去 AI 味，不删信息）
2. **em dash 清零**（硬约束；中文破折号不在此列）
3. 保留关键词（如 `find customers on Reddit`，SEO 用）
4. 部署验证：`bash scripts/deploy_manual.sh frontend` / `bash scripts/deploy_manual.sh skill`
5. 改了 JS/CSS 必须 bump 页面 `?v=`，再跑 `python scripts/check_asset_versions.py --update`

## 六、复验命令（用 glob 全扫，别用固定文件列表）

```bash
python - <<'EOF'
import io, re, glob, os
SOLO = re.compile(r'(?<!—)—(?!—)')          # 单独 em dash；两个连用是中文破折号，跳过
def scan(f):
    s = io.open(f, encoding='utf-8', newline='').read()
    in_code, prose, code = False, 0, 0
    for line in s.split('\n'):
        if line.strip().startswith('```'):
            in_code = not in_code
            continue
        n = len(SOLO.findall(line))
        if n:
            if in_code: code += n
            else: prose += n
    return prose, code
targets = ['README.md'] + sorted(glob.glob('publish/vibedollar-skill/**/*.md', recursive=True)) \
          + sorted(glob.glob('site/*.html'))
tp = tc = 0
for f in targets:
    p, c = scan(f)
    tp, tc = tp + p, tc + c
    if p or c:
        print("%-46s 正文 %3d  代码块 %3d" % (os.path.relpath(f), p, c))
print("-" * 62)
print("合计 正文 %d / 代码块 %d" % (tp, tc))
EOF
```

当前基线（2026-10-21）：**正文 341 / 代码块 27**（含根 README 的 1 处）。

## 七、与旧记录的差异（旧清单已不可信，别照抄）

| 旧记录说 | 当前实际 |
|---|---|
| 「P2 blog 旧文 8 篇」 | `site/blog/` 只有 **1 篇** |
| 「P1 定价页 / about 正文待优化」 | 两者各 **1 处**，基本已清 |
| 「P2 SKILL 全文」 | SKILL.md 169 处，但**全包合计 313 处**，`scripts/` + `references/` 占 144 处 |
| 「P3 README 全文」 | 正文只剩 **1 处** |
| （旧清单没提） | `scripts/*.md` 是 agent 的工作流脚本，7 个文件合计 74 处，优先级应高于 `SKILL-DESIGN-GUIDE.md` |
