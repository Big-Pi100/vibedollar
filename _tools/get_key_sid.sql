-- 找 (测试/内部 key, 该 key 的某个订阅) 里**真有已交付线索**的组合
SELECT k.api_key, k.account_kind, d.sub_id, count(*) AS n
FROM delivered_log d
JOIN api_keys k ON k.api_key = d.api_key
JOIN product_subs s ON s.api_key = d.api_key AND s.id = d.sub_id
WHERE k.account_kind IN ('test', 'internal')
GROUP BY k.api_key, k.account_kind, d.sub_id
ORDER BY count(*) DESC LIMIT 5;
