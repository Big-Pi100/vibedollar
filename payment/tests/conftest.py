"""vibedollar 支付网关测试公共 fixtures。

生成临时 RSA 密钥对 / 临时 payments.db / 构造微信回调报文 (签名头 + AES-GCM 加密 resource),
供 test_wechat_sign / test_wechat_notify / test_order_flow 复用。

所有测试零网络: 微信 API 通过 monkeypatch 假实现, 内部接口用 FakeInternal。
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# 让 payment 目录内的模块可直接 import (绝对导入约定, 无 __init__.py)
PAYMENT_DIR = Path(__file__).resolve().parents[1]
if str(PAYMENT_DIR) not in sys.path:
    sys.path.insert(0, str(PAYMENT_DIR))

from config import Settings  # noqa: E402
from db import OrderStore  # noqa: E402
from internal_client import SetTierResult  # noqa: E402
from wechat_pay import WechatPayClient  # noqa: E402

# 测试用固定商户参数 (非真实凭据, 仅用于本地验证算法)
MCH_ID = "1114056630"
APP_ID = "wx4f90b0f2c9f46504"
API_V3_KEY = "0123456789abcdef0123456789abcdef"  # 32 字节
CERT_SERIAL = "TEST_SERIAL_NO"
PUB_KEY_ID = "PUB_KEY_ID_TEST"
NOTIFY_URL = "https://pay.keyievolution.fun/api/pay/notify"
INTERNAL_TOKEN = "test-internal-token"


@pytest.fixture
def rsa_keypair(tmp_path):
    """生成临时 RSA 2048 密钥对 (商户私钥 PKCS8 + 微信支付公钥)。"""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_path = tmp_path / "apiclient_key.pem"
    pub_path = tmp_path / "pub_key.pem"
    priv_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    pub_path.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return {"private_key": key, "priv_path": priv_path, "pub_path": pub_path}


@pytest.fixture
def settings(tmp_path, rsa_keypair):
    """指向临时 DB/证书的网关配置。"""
    return Settings(
        mch_id=MCH_ID,
        app_id=APP_ID,
        api_v3_key=API_V3_KEY,
        api_client_cert_path=str(rsa_keypair["priv_path"]),
        cert_serial_no=CERT_SERIAL,
        pub_key_path=str(rsa_keypair["pub_path"]),
        pub_key_id=PUB_KEY_ID,
        notify_url=NOTIFY_URL,
        internal_base_url="http://internal.test",
        internal_token=INTERNAL_TOKEN,
        cny_per_usd=7.2,
        tier_prices={"starter": 39.0, "pro": 79.0},
        db_path=str(tmp_path / "payments.db"),
    )


@pytest.fixture
def store(settings):
    """临时 OrderStore (payments.db)。"""
    return OrderStore(settings.db_path)


@pytest.fixture
def wechat(settings):
    """真实 WechatPayClient (验签/解密用临时密钥, 下单/查询由用例 monkeypatch)。"""
    return WechatPayClient(
        mch_id=settings.mch_id,
        app_id=settings.app_id,
        api_v3_key=settings.api_v3_key,
        api_client_cert_path=settings.api_client_cert_path,
        cert_serial_no=settings.cert_serial_no,
        pub_key_path=settings.pub_key_path,
        pub_key_id=settings.pub_key_id,
        notify_url=settings.notify_url,
    )


class FakeInternal:
    """可编程的内部置 tier 客户端 (记录调用, 返回预设结果)。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.result = SetTierResult(ok=True, status_code=200, error="")

    async def set_tier(self, api_key: str, tier: str, provider_sub_id: str = "") -> SetTierResult:
        self.calls.append((api_key, tier, provider_sub_id))
        return self.result


def sign_notify_body(private_key, body: str, timestamp: str | None = None,
                     nonce: str | None = None) -> tuple[str, str, str]:
    """构造微信回调验签串 `timestamp\nnonce\nbody\n` 并签名, 返回 (ts, nonce, sig_b64)。"""
    ts = timestamp or str(int(time.time()))
    nc = nonce or os.urandom(16).hex()
    sign_str = f"{ts}\n{nc}\n{body}\n"
    signature = private_key.sign(sign_str.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return ts, nc, base64.b64encode(signature).decode("utf-8")


def encrypt_resource(api_v3_key: str, payload: dict, nonce_str: str | None = None) -> dict:
    """模拟微信: AES-256-GCM 加密 resource (nonce 12 字节原始字符串)。"""
    nonce = (nonce_str or "abcdefghijkl").encode("utf-8")  # 12 字节
    aad = b"transaction"
    ciphertext = AESGCM(api_v3_key.encode("utf-8")).encrypt(
        nonce, json.dumps(payload, separators=(",", ":")).encode("utf-8"), aad
    )
    return {
        "ciphertext": base64.b64encode(ciphertext).decode("utf-8"),
        "nonce": nonce.decode("utf-8"),
        "associated_data": aad.decode("utf-8"),
    }


def build_notify(
    rsa_keypair: dict,
    api_v3_key: str,
    *,
    out_trade_no: str,
    transaction_id: str,
    mch_id: str,
    app_id: str,
    amount_cents: int,
    event_type: str = "TRANSACTION.SUCCESS",
) -> tuple[dict, str, dict]:
    """构造完整微信回调 (签名头 + 加密 body), 返回 (headers, body, decrypted_payload)。"""
    resource_payload = {
        "out_trade_no": out_trade_no,
        "transaction_id": transaction_id,
        "trade_type": "NATIVE",
        "trade_state": "SUCCESS",
        "mchid": mch_id,
        "appid": app_id,
        "amount": {"total": amount_cents, "payer_total": amount_cents, "currency": "CNY"},
        "success_time": "2026-08-10T12:00:00+08:00",
    }
    resource = encrypt_resource(api_v3_key, resource_payload)
    body = json.dumps(
        {
            "id": f"EV-{out_trade_no}",
            "create_time": "2026-08-10T12:00:00+08:00",
            "event_type": event_type,
            "resource_type": "encrypt-resource",
            "summary": "支付成功",
            "resource": resource,
        },
        separators=(",", ":"),
    )
    ts, nonce, signature = sign_notify_body(rsa_keypair["private_key"], body)
    headers = {
        "wechatpay-signature": signature,
        "wechatpay-timestamp": ts,
        "wechatpay-nonce": nonce,
    }
    return headers, body, resource_payload
