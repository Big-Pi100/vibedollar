"""creem_payment 测试包。

存在 __init__.py 使 pytest 不把本目录插入 sys.path (基于目录无 __init__.py 才插入),
避免与 payment/tests/conftest.py 的同名 `conftest` 模块在顶层 import 时互相遮蔽。
测试模块一律用 creem_payment.tests.conftest 包路径导入公共夹具。
"""
