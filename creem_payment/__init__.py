"""vibedollar Creem.io 支付服务包 (境外 VPS, 127.0.0.1:8780)。

职责: Creem Checkout 创建 + Webhook 验签/事件分发 → 复用本机 internal_api 置 tier。
与 payment/ (国内微信网关) 完全隔离; 本包内模块一律用 creem_payment.xxx 绝对导入,
避免与 payment/ 的同名模块 (config / internal_client) 在测试会话中冲突。
"""
