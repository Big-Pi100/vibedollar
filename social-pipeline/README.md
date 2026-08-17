# vibedollar 社交内容管线（单案例深解）

> 独立于 CoEvo v2 内容管线的另一条管线。输入 vibedollar 知识库 YAML，输出 vibedollar 品牌（vibedollar.net）的单案例深解社交内容。

## 与 CoEvo v2 管线的区别

| 维度 | CoEvo v2 管线 | 本管线（vibedollar） |
|:--|:--|:--|
| 内容源 | 热搜 + OpenAlex 论文 | vibedollar 知识库（`knowledge/cases/*.yaml`） |
| 内容形态 | 论文驱动的科普文章 | 单案例深解（1 篇 = 1 个案例） |
| 品牌 | CoEvo（珊瑚红 `#ff6b5b`） | vibedollar（紫色 `#7c3aed`） |
| 站点 | blog.keyievolution.fun | vibedollar.net |
| 输出目录 | `blog-published/{slug}/` | `social-pipeline/published/{slug}/` |
| 渲染器 | `full-render-v2.cjs` | `social-image-gen/full-render-vibedollar.cjs`（复制改造） |
| 骨架 | `blog-template/skeleton.html` | `social-pipeline/skeleton-vibedollar.html` |

## 管线流程

```bash
# 1. 生成单篇（案例 id 见 knowledge/cases/index.yaml）
python social-pipeline/article_builder.py --case snag

# 2. 渲染文章页面（skeleton-vibedollar.html）
python social-pipeline/render_article.py --slug snag

# 3. 渲染封面 + 社交卡片（deep 模式，单案例深解）
#    渲染器会自动把增强版 index.html（含 og:image/canonical）同步回 published/{slug}/
node social-pipeline/social-image-gen/full-render-vibedollar.cjs snag 2026-08-16-01 deep

# 4. 批量生成 article.json（全部案例，纯本地零成本）
python social-pipeline/article_builder.py --all
```

> 说明：渲染器要求文章页面先存在（步骤 2 生成）。渲染完成后 `published/{slug}/` 包含：
> article.json、index.html（增强版）、card-01-cover.png、card-02~N.png、card-ending.png、wechat-cover.png、zhihu-cover.png

## 单案例深解文章结构（6 段）

1. 钩子：收入数字 + 创始人反差
2. 创始人故事（founder / story.paragraphs）
3. 产品拆解：做什么、怎么做（build / model）
4. 数据与增长：定价、付费用户、渠道、增长循环
5. 方法论：core_insight / key_quote / risks
6. 行动指南：可复制的教训

## 内容合规

- 页脚标注「Data source: Starter Story」+ 原文链接（沿用 vibedollar 既有做法）
- 数据为公开访谈整理，对外发布前遵守隐私铁律（不暴露内部架构/密钥/真实未公开信息）
