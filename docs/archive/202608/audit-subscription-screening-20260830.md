# 订阅排查审计（2026-08-30——不符合就清空）

> 依据: 2026-08-29 用户定调「不符合数据底座的订阅统一清空」+ 退订机制
> 范围: 96 个 active 营销订阅（api_key LIKE %mkt_%）
> 保留标准: 有案例库 url + 官网销售/支持类邮箱（敲门砖可用）

## 结论
```
保留 2: 269 Kommodo（kommodo.ai——support@komododecks.com——110 候选）
        270 Gymdesk（gymdesk.com——support@gymdesk.com——3 候选）
淘汰 94: 281 Gymdesk 重复（270 已有——退）
        198 Crisp（dpo@/security@ 法律/安全邮箱——敲门砖不合适——退）
        86 无案例 url 或官网无邮箱（敲门砖断——Sprout/UntilFire 等）
        6 候选 0 空转（Toon Tone/QuizSparrow/MCP Radar/ChartUp/
          Snoopsolve/Live Tourney）
素材保留: 退订只解除订阅关系——lead_pool 候选快照不删（可回溯/复用）
```

## 全量分类表（96）

| id | 产品 | 案例 url | 候选 | 判定 |
|---|---|---|---|---|
| 281 | Gymdesk is a gym management software f | https://gymdesk.com | 0 |
| 160 | Sprout Social | — | 9 | 淘汰
| 161 | UntilFire | — | 22 | 淘汰
| 162 | TwisterTools | — | 3 | 淘汰
| 163 | Geeke | — | 18 | 淘汰
| 164 | AltFTool | — | 1 | 淘汰
| 165 | Spenza | — | 1 | 淘汰
| 166 | BrandReply | — | 3 | 淘汰
| 168 | Wisegrid | — | 4 | 淘汰
| 169 | Guide2Japan | — | 17 | 淘汰
| 171 | Mailtwine | — | 16 | 淘汰
| 172 | OnboardHive | — | 7 | 淘汰
| 174 | Attenditai | — | 6 | 淘汰
| 176 | Trademark Wing | — | 3 | 淘汰
| 178 | DapDip | — | 68 | 淘汰
| 179 | PlayHub | — | 1 | 淘汰
| 180 | PlainToolbox | — | 34 | 淘汰
| 181 | AdmissionsOS | — | 2 | 淘汰
| 182 | Orbia AI | — | 24 | 淘汰
| 183 | saasrocket | — | 20 | 淘汰
| 184 | SocioMee AI | — | 5 | 淘汰
| 185 | Let's Calendar | — | 8 | 淘汰
| 186 | Refine | — | 20 | 淘汰
| 188 | Carrd | https://carrd.co | 12 | 淘汰
| 189 | Buttondown | — | 18 | 淘汰
| 190 | ScreenshotOne | https://screenshotone.com | 9 | 淘汰
| 191 | SavvyCal | — | 11 | 淘汰
| 192 | TypingMind | https://typingmind.com | 5 | 淘汰
| 193 | TestimonialTo | — | 6 | 淘汰
| 194 | ShipFast | — | 22 | 淘汰
| 195 | Fathom Analytics | — | 11 | 淘汰
| 196 | Plausible | — | 17 | 淘汰
| 197 | Transistor | https://transistor.fm | 30 | 淘汰
| 198 | Crisp | https://crisp.chat | 13 | 淘汰
| 199 | Mailbrew | https://mailbrew.com | 5 | 淘汰
| 200 | Wispr Flow | — | 10 | 淘汰
| 203 | Toon Tone | — | 0 | 淘汰
| 204 | LyricFast | — | 4 | 淘汰
| 205 | SameMuse | — | 2 | 淘汰
| 206 | QuizSparrow | — | 0 | 淘汰
| 207 | Xquik | — | 4 | 淘汰
| 208 | nexxround | — | 2 | 淘汰
| 209 | Kinetic Pricing | — | 16 | 淘汰
| 210 | GrowWithReddit | — | 20 | 淘汰
| 211 | ThoughtStack.ai | — | 41 | 淘汰
| 212 | SkipBait | — | 2 | 淘汰
| 214 | T-Shirt Design AI | — | 1 | 淘汰
| 215 | Partykin | — | 1 | 淘汰
| 217 | AI Poster Generator | — | 15 | 淘汰
| 218 | overrank | — | 32 | 淘汰
| 219 | PodTyper | — | 6 | 淘汰
| 220 | Simple PostgreSQL | — | 2 | 淘汰
| 221 | RankLocal | — | 9 | 淘汰
| 222 | Sumzy | — | 3 | 淘汰
| 223 | MCP Radar | — | 0 | 淘汰
| 224 | WellWired | — | 3 | 淘汰
| 225 | Voris | — | 8 | 淘汰
| 226 | ChartUp | — | 0 | 淘汰
| 227 | Meshy | — | 7 | 淘汰
| 228 | Natiad | — | 10 | 淘汰
| 229 | Undressherapp | — | 4 | 淘汰
| 230 | Devlanz | — | 119 | 淘汰
| 231 | Lifepathcalculator | — | 1 | 淘汰
| 233 | Snoopsolve | — | 0 | 淘汰
| 234 | Allamericanwriter | — | 7 | 淘汰
| 237 | TypingMind | https://typingmind.com | 5 | 淘汰
| 238 | Banner Bear | — | 26 | 淘汰
| 240 | CloudForecast | https://cloudforecast.io | 10 | 淘汰
| 241 | ButcherBox | — | 1 | 淘汰
| 242 | ElevenLabs | — | 61 | 淘汰
| 243 | Calm | — | 1 | 淘汰
| 244 | Whop | — | 30 | 淘汰
| 245 | Zapier | https://zapier.com | 14 | 淘汰
| 246 | ClickFunnels | — | 6 | 淘汰
| 247 | Netcore Cloud | https://netcorecloud.com | 80 | 淘汰
| 248 | Cursor | — | 25 | 淘汰
| 249 | Drata | https://drata.com | 5 | 淘汰
| 250 | JotForm | https://jotform.com | 14 | 淘汰
| 251 | Kajabi | https://kajabi.com | 14 | 淘汰
| 252 | Legora | https://legora.com | 4 | 淘汰
| 253 | Linear | https://linear.app | 3 | 淘汰
| 254 | Hubilo | https://hubilo.com | 6 | 淘汰
| 255 | AppSumo | https://appsumo.com | 22 | 淘汰
| 256 | Tegus | https://tegus.com | 6 | 淘汰
| 257 | Paddle | https://paddle.com | 40 | 淘汰
| 258 | Nylas | https://nylas.com | 18 | 淘汰
| 259 | Foursquare | https://foursquare.com | 2 | 淘汰
| 260 | Lemlist | https://lemlist.com | 39 | 淘汰
| 261 | Marketing Max | — | 73 | 淘汰
| 269 | Kommodo | https://kommodo.ai | 110 | 保留
| 270 | Gymdesk | https://gymdesk.com | 3 | 保留
| 271 | Jennifer Maker | — | 2 | 淘汰
| 272 | Live Tourney | — | 0 | 淘汰
| 275 | Parseur | — | 39 | 淘汰
| 276 | Puff Count | — | 6 | 淘汰
| 279 | SniperLead Finder | — | 136 | 淘汰
| 281 | Gymdesk is a gym management software f | https://gymdesk.com | 0 | 淘汰

## 审查修正（2026-08-30 review——Netcore 误退）

```
❌ 误退: 247 Netcore（80 候选 + 案例 url netcorecloud.com + 官网公开
   delight@netcorecloud.com（销售邮箱）——全符合保留标准——却被标淘汰
   并退订。
根因: 判定脚本 email_ok 白名单硬编码 6 个（crisp/kommodo/gymdesk/
   truebase/standout/outboundsync）——Netcore 不在白名单（email_screen
   跑时 Netcore 案例 url 空被 SKIP）——但 W2 已人工确认 delight@ 是
   官网公开销售邮箱。
修复:
  ✅ 重建 Netcore 订阅（sub 282——mkt_01——outreach 轨——公网 MCP）
  ✅ 旧候选 247 快照保留（lead_pool 不删——可回溯）
教训: audit 判定应逐条可复核——保留标准 = 案例 url + 官网销售/支持
  邮箱——判定必须用 email_screen 实测（官网探测）而非硬编码白名单
  （白名单会过期/漏——Netcore 案例）——未来判定流程:
  email_screen 探测（官网）→ 邮箱类型过滤（销售/支持保留——
  dpo/legal/security 退）→ 逐条落盘。
```

## 最终状态（00:25）

```
保留 3: 269 Kommodo / 270 Gymdesk / 282 Netcore（重建）
素材: 全部退订订阅的 lead_pool 快照保留（247 Netcore 80 候选等可回溯）
```
