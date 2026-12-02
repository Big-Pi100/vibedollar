"""引擎模块包。

开源精简（vibelocal）只保留 `hypothesis_generator` 一个模块：`pipeline.modules`
下其余文件（keyword_expander / knowledge_service / case_discoverer /
reddit_collector / need_inverter / benchmark_analyzer / solution_generator /
grill_validator）属于已下线 SaaS 的 V1 假设链，vibelocal 不引用，已随仓库精简移除。

⚠️ 本包 `__init__` 刻意**不再 re-export** 任何子模块 —— 以前这里是
`from .keyword_expander import expand_keywords` 等三行，任一被删文件都会让
`import pipeline.modules.hypothesis_generator` 连带失败。现在按需
`from pipeline.modules.hypothesis_generator import ...` 显式导入。
"""
