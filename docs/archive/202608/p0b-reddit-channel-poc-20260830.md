# P0b PoC 报告：Reddit 抽验通道验证（2026-08-30）

> 目标: 验证"帖存活探测 + 互动抓取"通道可行性（设计 P0b——一验两用）
> 结论: ✅ **Arctic Shift API 通道可行**——存活判定 + 互动数据同通道成立

---

## 一、结论摘要

| 项 | 结果 |
|---|---|
| **通道** | Arctic Shift API（arctic-shift.photon-reddit.com）——VPS 可达（生产环境）——匿名 + UA 伪装（现有采集基建同款） |
| **存活判定** | ✅ `posts/ids?ids=t3_x` → `removed_by_category` 字段：`None`=存活 / 有值=被删（reddit/moderator/automod_filtered/deleted 分类）——**批量 6/6 判定正确** |
| **区分度实证** | SaaS 100 帖 46 条带 removed 标记（46%）、notebooklm 37%——被删帖标记率高、字段明确 |
| **互动数据** | ✅ score/num_comments 同字段可取——**D6 一验两用成立**（无需二次验证） |
| **本地直连** | ❌ 本地（大陆网络）直连 www.reddit.com 超时——**通道必须跑在 VPS**（Bc 同机部署天然满足） |
| **Reddit 官方通道** | ❌ 网页 `.json` 端点被拦（返回 HTML 壳）；old.reddit Blocked；OAuth 需注册 app（不必要——Arctic Shift 够用） |

## 二、实测数据

### 1. 存活判定（posts/ids 批量——A2 选材流程模拟）
```
posts/ids?ids=t3_1vbucp0,t3_1vbu1le,...  (6 条混样)
  → 被删(reddit)     id=1vbucp0  removed_by_category='reddit'
  → 被删(moderator)  id=1vbu1le  removed_by_category='moderator'
  → 被删(reddit)     id=1vbu16s  removed_by_category='reddit'
  → 存活            id=1vbuhur  removed_by_category=None  score=2 comments=2
  → 存活            id=1vbufly  removed_by_category=None  score=2 comments=0
  → 存活            id=1vbud7s  removed_by_category=None  score=1 comments=0
```

### 2. removed_by_category 分布（SaaS 30 天历史 100 帖）
```
reddit: 24 | moderator: 20 | automod_filtered: 1 | deleted: 1  (共 46 被删)
```

### 3. 端点可用性
| 端点 | 用途 | 结果 |
|---|---|---|
| `/api/posts/search?subreddit=X&limit=N` | 候选搜索 | ✅（不支持 sort_type/time_range 组合——默认排序可用） |
| `/api/posts/ids?ids=t3_x,t3_y` | **按 id 批量存活判定（A2/B2 用）** | ✅ 6/6 全返回 |
| `/api/comments/search?link_id=t3_x` | 评论互动（D6 深挖） | 未测（同通道——实施时验） |
| removed 过滤参数 | 直接查被删帖 | ❌ 400（不支持——不影响判定——用 ids 查后判断字段） |

## 三、接入建议

```
A2 邮件草稿（选材存活抽验）:
  证据选材（vibe_leads 候选——有 post_id）→ posts/ids 批量查
  → removed_by_category=None 保留 / 有值剔除（死链不进口）→
  只留存活候选进邮件
  ⚠️ 实时性补偿: Arctic Shift 是镜像——删除标记更新有延迟——
  选材期判定足够（邮件准备期）——发送前关键证据可复查一次——
  保留人工抽验兜底（六-b⑤——被删帖人工复核）

B2 内容发布（发布前证据闸）:
  文章证据帖 posts/ids 复查 → 被删拦截（不降级——A5）

D6 分发监控:
  同通道 posts/ids → score/num_comments（发帖后互动抓取）——
  一验两用落地（无需二次验证）

实现: 抽验函数封装（复用 arctic_shift_provider 的 _get/UA 伪装——
  全局信号量防 422——接入 A2/B2/D6）
```

## 四、设计文档修正

设计 P0b 原文"Arctic Shift 不能判存活（历史镜像——被删帖仍返回）"——
**已实证不成立**（removed_by_category 字段可判）。修正为:
"Arctic Shift **可判存活**（posts/ids → removed_by_category 字段——
None=存活/有值=被删——区分度实证 46%）——**通道选定**——
接入 A2 选材剔除死链 + B2 发布闸 + D6 互动（一验两用已确认）"

## 五、遗留

- [ ] 评论互动端点（comments/search）实施时验证（D6 深挖——非阻塞）
- [ ] 镜像删除标记更新延迟量化（可选——选材期判定够用）
- [ ] 抽验函数封装（复用 provider——接入 A2/B2/D6）→ P1 实施

*验证脚本: scripts/p0b_probe_arctic.py / p0b_find_removed.py / p0b_verify_removed.py（VPS /tmp 运行）*
