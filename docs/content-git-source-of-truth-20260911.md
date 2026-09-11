# blog 内容进 git：git 成为真源（2026-09-11）

> 背景：营销发布链（`marketing_flow → content_publisher --publish`）是**直接写服务器站点目录**
> `/opt/vibedollar/site/blog/<slug>/` 的，而且**不提交 git**。而 CI 部署是从 git 出发 rsync 到
> 同一目录 —— 两边一旦不一致，就会重演"内容被覆盖/消失"那一类事故（2026-08-31 首页覆盖）。
> 主理人定调：**加 commit，让 git 成为 blog 真源**。

## 1. 设计

服务器上的 `/opt/vibedollar/site` **不是** git 工作区（它是 CI rsync 过来的部署目录），
所以不动它，另建一个**发布专用克隆**：

```
/opt/vibedollar-ops/git/vibedollar      ← git 工作区（只用于提交/推送，不被 web 直接服务）
        ▲
        │ content_publisher._git_sync_publish() 发布后同步这 4 个路径:
        │   site/blog（文章页 + 目录页）/ site/sitemap.xml / site/llms.txt / site/index.html
        │
/opt/vibedollar/site                     ← 线上站点目录（发布器照旧直接写，立即生效）
```

发布流程（`--publish <id>`）现在是：

1. 生成文章页 → 写 `/opt/vibedollar/site/blog/<slug>/`（照旧，立即上线）
2. 内链注册（llms.txt / 首页 footer）、hot 订阅登记
3. 索引管线：`gen_blog_index.py`（补齐模式）→ `gen_sitemap.py` → `push_indexnow.py`
4. **新增** `_git_sync_publish()`：`git fetch` → `reset --hard origin/main` → 从站点目录把这 4 个
   路径拷进克隆 → `git add` → `git commit -m "content: publish <slug> (article #<id>)"` →
   `git push origin HEAD:main`
5. 状态写回 `articles.status='published'`，并在 `decisions` 里留下 git 结果

设计要点：
- **失败不阻断**：任何一步失败只返回原因、记进 decisions，文章已经上线（站点目录是即时生效的）；
  下次发布或人工跑一次即可补上 git。
- **对齐而非合并**：克隆只用于发布，所以每次先 `fetch + reset --hard origin/main`，不会产生
  冲突或分叉。
- **开关**：`VIBE_PUBLISH_GIT=0` 临时关闭；`VIBE_PUBLISH_REPO=<path>` 换克隆路径。

## 2. 一次性凭据（需要主理人在 GitHub 点一下）

服务器上的发布克隆用的是**专用 deploy key**（与 admin / CI 的 key 分开，权限最小化）：

- 私钥：`/home/ubuntu/.ssh/vibedollar_publish_ed25519`（服务器上，600 权限）
- 公钥（**需要加到 GitHub**）：

```
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEIC+m6kJOuxQfP4H9ztrtgRy2Xqj/FP0wt5n0D3RKJ+ vibedollar-publish-20260911
```

添加方式：GitHub 仓库 → **Settings → Deploy keys → Add deploy key** → 粘上面的公钥 →
**勾选 "Allow write access"** → Add。指纹 `SHA256:CwfdMORkbMwazC/RzBBu2LIzhiY7Eks25CjU19Q3yoo`。

克隆侧已配好使用这把 key（`core.sshCommand = ssh -i …/vibedollar_publish_ed25519 -o StrictHostKeyChecking=no`）。

## 3. 验证

| 检查 | 结果 |
|---|---|
| 克隆建立（离线 bundle 传输，不依赖 GitHub 凭据） | `/opt/vibedollar-ops/git/vibedollar`，工作区干净 |
| `py_compile content_publisher.py` | 通过 |
| 发布专用 key 未注册时的降级路径 | `ok=False, note=git fetch 失败: … Permission denied (publickey)` —— 只告警，发文不受影响 |
| **key 注册后（2026-09-11 主理人添加 "Blog Deploy"）** | `git fetch` 成功（335e743 → 7b09569）；**写权限用临时分支验证**：`push origin HEAD:refs/heads/test-publish-key` 成功并随即删除，远端只剩 `main` |
| **同步函数实跑** | `_git_sync_publish()` → `ok=True, note="无差异 (已在 git 中)"` —— 即**线上站点的 `site/blog`、`sitemap.xml`、`llms.txt`、`index.html` 与 git 逐字一致**（git 与生产已对齐） |
| CI 同步 | `scripts/gen_blog_index.py`、`scripts/content_publisher.py` 已加入 CI 的 scripts 同步与 py_compile 清单（此前靠手工 scp，服务器上缺文件/版本落后） |

> 仍未走到的一步：**真发布时的 commit + push**。写权限与同步都单独验证过，剩下的是"有 diff 时提交并推送"
> 这三个 git 调用；下一次真实发文即为最终验证，`decisions` 与发布日志会记下 `git: 已提交并推送`
> 或失败原因（失败不阻断发布）。

## 4. 回滚

```bash
# 停止入库(临时): 在发布环境设 VIBE_PUBLISH_GIT=0
# 彻底撤掉: 从 GitHub 删除该 deploy key; 克隆可留在原地(不影响线上)
sudo rm -rf /opt/vibedollar-ops/git/vibedollar
```

## 5. 相关文件

- `scripts/content_publisher.py`（新增 `_git_sync_publish()` 与 `_PUBLISH_GIT_PATHS`）
- `.github/workflows/deploy.yml`（scripts 同步清单补 `gen_blog_index.py` + `content_publisher.py`）
- 服务器：`/opt/vibedollar-ops/git/vibedollar`、`~/.ssh/vibedollar_publish_ed25519{,.pub}`
