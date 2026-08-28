@echo off
REM ============================================================
REM vibedollar 每日任务脚本: 批量导入 + Phase 2 enrich 补全/故事 (Windows)
REM 用法: 双击本文件，或在命令行运行 scripts\run_batch.bat
REM
REM 每日任务链路（docs/system_design.md §2.2）:
REM   ① 批量导入（断点续跑，data\batch_import_progress.json）
REM   ② 增量 enrich（_write_case 成功后自动回调，本脚本无需单独调用）
REM   ③ 存量回填:
REM        enrich_cases.py --scan-fields  --limit 30 --tier all        （字段补全）
REM        enrich_cases.py --scan-stories --limit 30                   （Tier1 故事重写）
REM   ④ git commit + push → CI 自动部署（.github/workflows/deploy.yml）
REM
REM 说明:
REM   - 顺序执行: batch 完成后才跑 enrich（保证增量回调先落库、存量回填接续）
REM   - enrich 用独立 checkpoint data\enrich_progress.json，与 batch checkpoint 互不干扰
REM   - enrich 会调用 LLM，预算按 config.daily_enrich_limit=30 封顶（约 60 次/日）
REM   - 输出分别记入 data\batch_import.log 与 data\enrich.log
REM ============================================================
cd /d "%~dp0\.."

echo [%date% %time%] ===== vibedollar daily: batch import ===== >> data\batch_import.log
python pipeline/vibe_product_demo.py --batch >> data\batch_import.log 2>&1

echo [%date% %time%] ===== enrich: scan-fields (limit 30, tier all) ===== >> data\enrich.log
python pipeline/enrich_cases.py --scan-fields --limit 30 --tier all >> data\enrich.log 2>&1

echo [%date% %time%] ===== enrich: scan-stories (limit 30, tier high_value) ===== >> data\enrich.log
python pipeline/enrich_cases.py --scan-stories --limit 30 >> data\enrich.log 2>&1

echo [%date% %time%] ===== git commit + push (CI deploy) ===== >> data\batch_import.log
git add knowledge data site
git commit -m "chore: daily batch import + enrich" || echo "no changes to commit"
git push
echo Done. Logs: data\batch_import.log, data\enrich.log
