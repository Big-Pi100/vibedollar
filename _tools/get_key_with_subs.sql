SELECT k.api_key, k.account_kind, k.tier, count(s.id) AS subs
FROM api_keys k JOIN product_subs s ON s.api_key = k.api_key
WHERE k.status='active'
GROUP BY k.api_key, k.account_kind, k.tier
ORDER BY count(s.id) DESC, k.account_kind LIMIT 5;
