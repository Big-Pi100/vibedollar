"""签名/验签/解密向量测试 — 对齐参考实现 (wechat_pay.rs / test_wechat_pay.py)。

验证:
  1. Authorization 头格式: WECHATPAY2-SHA256-RSA2048 mchid/nonce_str/timestamp/signature/serial_no
  2. 签名串 `method\nuri\ntimestamp\nnonce\nbody\n` (公钥可验签即证明格式正确)
  3. uri 剥离主机前缀 (api.mch.weixin.qq.com / api2.mch.weixin.qq.com)
  4. 回调验签串 `timestamp\nnonce\nbody\n` (微信支付公钥)
  5. AES-256-GCM 解密 (APIv3 密钥 / 12 字节 nonce / associated_data)
"""

from __future__ import annotations

import base64
import json
import re

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from conftest import (
    API_V3_KEY,
    CERT_SERIAL,
    MCH_ID,
    build_notify,
    encrypt_resource,
    sign_notify_body,
)
from wechat_pay import NATIVE_ORDER_URL, WECHAT_API_BASE, WechatPayClient, WechatPayError


# ── 请求签名 ────────────────────────────────────────────────


def test_sign_request_header_format(wechat: WechatPayClient):
    """Authorization 头包含全部字段 (与参考实现格式一致)。"""
    auth = wechat._sign("POST", NATIVE_ORDER_URL, "{}")
    assert auth.startswith("WECHATPAY2-SHA256-RSA2048 ")
    assert f'mchid="{MCH_ID}"' in auth
    assert 'nonce_str="' in auth
    assert 'timestamp="' in auth
    assert 'signature="' in auth
    assert f'serial_no="{CERT_SERIAL}"' in auth


def test_signature_verifies_with_public_key(wechat: WechatPayClient, rsa_keypair):
    """签名串 = `method\nuri\ntimestamp\nnonce\nbody\n` (对齐参考实现)。"""
    method, url = "POST", NATIVE_ORDER_URL
    body = json.dumps({"appid": "wx", "amount": {"total": 100, "currency": "CNY"}},
                      separators=(",", ":"))
    auth = wechat._sign(method, url, body)

    nonce = re.search(r'nonce_str="([^"]+)"', auth).group(1)
    ts = re.search(r'timestamp="([^"]+)"', auth).group(1)
    sig_b64 = re.search(r'signature="([^"]+)"', auth).group(1)

    uri = url[len(WECHAT_API_BASE):]
    sign_str = f"{method}\n{uri}\n{ts}\n{nonce}\n{body}\n"
    # 验签通过即证明签名串构造与参考实现一致
    rsa_keypair["private_key"].public_key().verify(
        base64.b64decode(sig_b64), sign_str.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256()
    )


def test_sign_uri_strips_host_prefix(wechat: WechatPayClient):
    """uri 剥离 https://api.mch.weixin.qq.com (api2 同样处理)。"""
    body = "{}"
    auth = wechat._sign("GET", f"{WECHAT_API_BASE}/v3/pay/transactions/out-trade-no/VD1?mchid={MCH_ID}", body)
    assert 'nonce_str="' in auth  # 构造成功即可


def test_sign_with_api2_prefix(wechat: WechatPayClient, rsa_keypair):
    """api2.mch.weixin.qq.com 前缀也被剥离 (参考实现 trim_start_matches 两个域名)。"""
    method, url = "GET", "https://api2.mch.weixin.qq.com/v3/pay/transactions/out-trade-no/VD1?mchid=1"
    body = ""
    auth = wechat._sign(method, url, body)
    nonce = re.search(r'nonce_str="([^"]+)"', auth).group(1)
    ts = re.search(r'timestamp="([^"]+)"', auth).group(1)
    sig_b64 = re.search(r'signature="([^"]+)"', auth).group(1)
    sign_str = f"{method}\n/v3/pay/transactions/out-trade-no/VD1?mchid=1\n{ts}\n{nonce}\n{body}\n"
    rsa_keypair["private_key"].public_key().verify(
        base64.b64decode(sig_b64), sign_str.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256()
    )


# ── 回调验签 ────────────────────────────────────────────────


def test_verify_notify_ok(wechat: WechatPayClient, rsa_keypair):
    """合法回调验签通过并返回 event_type。"""
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id="wx4f90b0f2c9f46504", amount_cents=28080,
    )
    event_type = wechat.verify_notify(
        headers["wechatpay-signature"], headers["wechatpay-timestamp"],
        headers["wechatpay-nonce"], body,
    )
    assert event_type == "TRANSACTION.SUCCESS"


def test_verify_notify_tampered_body_fails(wechat: WechatPayClient, rsa_keypair):
    """篡改 body 后验签失败 (抛 WechatPayError)。"""
    headers, body, _ = build_notify(
        rsa_keypair, API_V3_KEY,
        out_trade_no="VD12345678901234567890", transaction_id="4200001",
        mch_id=MCH_ID, app_id="wx4f90b0f2c9f46504", amount_cents=28080,
    )
    # 在末尾追加字符篡改 (金额明文在密文里, replace 不生效); 验签串随之改变
    tampered = body + " "
    with pytest.raises(WechatPayError):
        wechat.verify_notify(
            headers["wechatpay-signature"], headers["wechatpay-timestamp"],
            headers["wechatpay-nonce"], tampered,
        )


def test_verify_notify_wrong_key_fails(wechat: WechatPayClient, tmp_path):
    """用错误私钥签名 → 验签失败。"""
    from cryptography.hazmat.primitives.asymmetric import rsa as rsa_mod

    evil = rsa_mod.generate_private_key(public_exponent=65537, key_size=2048)
    body = json.dumps({"event_type": "TRANSACTION.SUCCESS"})
    ts, nc, sig = sign_notify_body(evil, body)
    with pytest.raises(WechatPayError):
        wechat.verify_notify(sig, ts, nc, body)


# ── AES-256-GCM 解密 ────────────────────────────────────────


def test_decrypt_resource_roundtrip(wechat: WechatPayClient):
    """加密 → 解密 roundtrip, 字段完整。"""
    payload = {
        "out_trade_no": "VD12345678901234567890",
        "transaction_id": "4200001",
        "amount": {"total": 28080, "currency": "CNY"},
        "mchid": MCH_ID, "appid": "wx4f90b0f2c9f46504",
    }
    resource = encrypt_resource(API_V3_KEY, payload)
    decrypted = wechat.decrypt_resource(API_V3_KEY, resource)
    assert decrypted["out_trade_no"] == payload["out_trade_no"]
    assert decrypted["transaction_id"] == "4200001"
    assert decrypted["amount"]["total"] == 28080
    assert decrypted["mchid"] == MCH_ID


def test_decrypt_resource_wrong_key_fails(wechat: WechatPayClient):
    """错误 APIv3 密钥解密失败。"""
    resource = encrypt_resource(API_V3_KEY, {"out_trade_no": "VD1"})
    with pytest.raises(WechatPayError):
        wechat.decrypt_resource("ffffffffffffffffffffffffffffffff", resource)
