#!/usr/bin/env python3
"""debug why_question LLM 返回结构"""
import sys, os, json
sys.path.insert(0, '.')
from pipeline.llm import call_llm, load_prompt
from pipeline.config import Config
from pathlib import Path

cfg = Config(deepseek_key=os.getenv('DEEPSEEK_API_KEY', ''), prompt_dir=Path('prompts'))
prompt = load_prompt("why_question.md", config=cfg)
ctx = "level: 1\ntask: analyze this product from multiple angles and find who needs it and why\n\nproduct: team wiki tool for small teams"
result = call_llm(prompt, ctx, cfg)
print('result type:', type(result).__name__)
if isinstance(result, dict):
    print('keys:', list(result.keys()))
    print('has error:', result.get('error'))
    hyps = result.get('hypotheses')
    print('hypotheses type:', type(hyps).__name__, 'len:', len(hyps) if isinstance(hyps, list) else 'n/a')
    if isinstance(hyps, list) and hyps:
        print('H1 keys:', list(hyps[0].keys()))
        print('H1 search_keywords:', hyps[0].get('search_keywords', [])[:3])
else:
    print(str(result)[:200])
