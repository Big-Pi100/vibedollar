#!/usr/bin/env python3
"""对比 M3 NeedInverter vs M2 KeywordExpander 输出"""
import sys, os
sys.path.insert(0, '.')
from pipeline.modules.need_inverter import analyze_need
from pipeline.modules.keyword_expander import expand_keywords
from pipeline.config import Config
from pathlib import Path

cfg = Config(deepseek_key=os.getenv('DEEPSEEK_API_KEY', ''), prompt_dir=Path('prompts'))

print('=== M3 NeedInverter (需求反转) ===')
try:
    r = analyze_need('team wiki tool for small teams', config=cfg)
    print('need:', str(r.need)[:70])
    print('constraint:', str(r.constraint)[:70])
    print('persona:', str(r.persona)[:70])
    print('keywords:', r.keywords[:8])
except Exception as e:
    print('M3 异常:', repr(e)[:150])

print()
print('=== M2 KeywordExpander (现状 vibe_reddit 用) ===')
ks = expand_keywords(seed='team wiki tool for small teams')
flat = list(dict.fromkeys(
    list(ks.pain_signals or []) + list(ks.demand_signals or []) +
    list(ks.intent_signals or []) + list(ks.competitor_signals or []) +
    list(ks.broad_keywords or [])))
print('关键词:', flat[:8])
