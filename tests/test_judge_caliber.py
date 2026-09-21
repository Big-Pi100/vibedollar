#!/usr/bin/env python3
"""判真口径 (judge_prompt.md) 的守卫 —— 口径规则不许被静默改掉。

背景: 2026-09-21 连着 4 次「分歧指向口径而非模型」后, owner 拍板定稿口径并写进
`publish/vibedollar-skill/scripts/judge_prompt.md` + `docs/lead-relevance-caliber-20260921.md`。
本测试钉住其中**最容易被人"顺手改回去"的几条**:
  ① 产品相对 (不许拿帖子自身主题判);
  ② 招募自家首批用户/测试者 = **YES** (owner 裁定);
  ③ 问别人怎么拿到首批用户 = **YES** (owner 裁定);
  ④ 形态不是判据 (显式写成规则);
  ⑤ 边界带 (40-70) 要回 confidence;
  ⑥ 契约不变: verdict = relevant iff score >= 60;
  ⑦ 两份文件必须同时存在并互相指认 (单一真源 + 可执行副本);
  ⑧ sd_gen.md 的 demand_side 定义必须与口径一致 —— 它是**新订阅**搜索面的起点,
     这里漂了, 后面整套词/帖判定都跟着漂 (2026-09-21 新增)。
"""
from __future__ import annotations

import pathlib
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:  # noqa: BLE001
    pass

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAILS = []


def ck(cond, label, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + label
          + ((' -- ' + str(detail)) if (detail and not cond) else ''))
    if not cond:
        FAILS.append(label)


JP = (ROOT / 'publish/vibedollar-skill/scripts/judge_prompt.md').read_text(
    encoding='utf-8', errors='replace')
DOC = (ROOT / 'docs/lead-relevance-caliber-20260921.md').read_text(encoding='utf-8', errors='replace')
SD = (ROOT / 'publish/vibedollar-skill/scripts/sd_gen.md').read_text(encoding='utf-8', errors='replace')


def main():
    print('== 判真口径守卫 ==')
    ck('EVERYTHING IS RELATIVE TO' in JP and 'never mix two products' in JP,
       '① 产品相对 + 不许跨产品混判')
    ck('RECRUITING their first users or testers' in JP and 'NOT disqualifiers' in JP,
       '② 招募自家首批用户/测试者 = YES (owner 裁定)')
    ck('asking others how THEY got' in JP or 'how did you get your first 100 users' in JP,
       '③ 问别人怎么拿到首批用户 = YES')
    ck('THE FORM OF THE POST IS NOT THE CRITERION' in JP,
       '④ 形态不是判据 (显式规则)')
    ck('confidence' in JP and '40-70' in JP,
       '⑤ 边界带 40-70 必须回 confidence')
    ck('score >= 60' in JP or 'score >= 60' in DOC,
       '⑥ 契约不变: relevant iff score >= 60')
    ck('单一真源' in DOC and 'judge_prompt.md' in DOC and 'judge_prompt' in DOC,
       '⑦ 两份文件互相指认 (记录 ↔ 可执行副本)')
    ck('4 次' in DOC or '4次' in DOC,
       '⑦b 记录里保留「4 次翻车都指向口径」的证据 (防口径被随手改回去)')
    ck('recruiting their own first users/testers' in SD,
       '⑧a sd_gen.md demand_side 含「招募自家首批用户/测试者」')
    ck("post's FORM is never the criterion" in SD,
       '⑧b sd_gen.md 显式写明「形态不是判据」')
    ck('judge_prompt.md' in SD,
       '⑧c sd_gen.md 指向 judge_prompt.md (定义不许自成一套)')
    ck('companies that already have a mature/working acquisition system' in SD,
       '⑧d 反向: 「已有成熟获客系统」仍在排除项 (没被顺手删掉)')
    print()
    if FAILS:
        print('FAILED %d:' % len(FAILS))
        for x in FAILS:
            print('  - ' + x)
        return 1
    print('ALL PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())