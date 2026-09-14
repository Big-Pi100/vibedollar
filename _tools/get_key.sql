SELECT api_key FROM api_keys
WHERE account_kind IN ('test','internal') AND status='active'
ORDER BY last_active_at DESC NULLS LAST LIMIT 1;
