#!/bin/bash
# 找 (测试/内部 key, 该 key 的订阅) 里真有已交付线索的组合
sudo -u postgres psql -d vibedollar -tA -c "SELECT k.api_key, k.account_kind, d.sub_id, count(*) AS n FROM delivered_log d JOIN api_keys k ON k.api_key = d.api_key JOIN product_subs s ON s.api_key = d.api_key AND s.id = d.sub_id WHERE k.account_kind IN ('test','internal') GROUP BY k.api_key, k.account_kind, d.sub_id ORDER BY count(*) DESC LIMIT 5"
echo "--- 另: 有交付的 key 总览 (不限 kind, 只列 kind 与数量, 不泄露 key) ---"
sudo -u postgres psql -d vibedollar -tA -c "SELECT k.account_kind, count(DISTINCT d.api_key) AS keys_with_delivered, count(*) AS delivered_rows FROM delivered_log d JOIN api_keys k ON k.api_key=d.api_key GROUP BY 1"
