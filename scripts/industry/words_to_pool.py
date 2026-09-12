"""[2026-09-12 已下线] 行业词入词池 —— 两侧依赖都已清理。

历史用途 (2026-08-25): `industry_keywords` → `word_queue` 聚合，
ref_count = 引用产品数 (经 `product_industries`) —— 供词搜调度排期。

为什么下线 (owner 定调「都清理」，见 docs/pg-schema-producers-consumers-
20260912.md §4.7):
  · `word_queue` 已 DROP —— 词搜排期腿 2026-09-09 退役后该表无任何决策读取者；
  · 行业词链 (`industries` / `industry_keywords` / `product_industries`) 已 DROP
    —— 唯一生产消费方帖驱动 (`post_driven_match`) 自 2026-08-28 起 `if False`。

如需恢复整条链 (阶段 3 重建时)，按顺序:
  1. `scripts/industry/seed_words.py`        # 建 industries / industry_keywords
  2. `scripts/industry/map_products.py`      # 建 product_industries
  3. `scripts/industry/optimize_industry_words.py --retire`
  4. 本脚本 (需先把 word_queue 建表与 word_pool.add_kw/remove_kw 的 ref_count
     联动从 git 历史恢复 —— 见 docs 里记的恢复步骤)
具体建表语句与字段含义见文档 §4.7 / §3。

本文件保留仅为记录"链是怎么接的"；直接运行会退出 2（避免误以为还能工作）。
"""
import sys

if __name__ == "__main__":
    print("已下线: 行业词入词池 (word_queue 与 industry_keywords/product_industries "
          "均已于 2026-09-12 清理)。恢复步骤见本文件 docstring。")
    sys.exit(2)
