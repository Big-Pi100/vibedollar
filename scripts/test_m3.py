#!/usr/bin/env python3
"""测试 M3 need_inverter 是否可运行"""
import sys, os, traceback
sys.path.insert(0, '.')
try:
    from pipeline.modules.need_inverter import analyze_need
    from pipeline.config import Config
    from pathlib import Path
    cfg = Config(deepseek_key=os.getenv('DEEPSEEK_API_KEY', ''), prompt_dir=Path('prompts'))
    print('config OK', flush=True)
    r = analyze_need('team wiki tool', config=cfg)
    print('M3 RESULT need:', r.need[:50], flush=True)
    print('M3 RESULT keywords:', list(r.keywords)[:5], flush=True)
except Exception:
    traceback.print_exc()
