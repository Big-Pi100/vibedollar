"""微信支付 API v3 核心封装 — 签名 / 统一下单 / 公钥验签 / AES-256-GCM 解密 / 订单查询。

算法与 CoEvo 已验证参考实现 (wechat_pay.rs / pay_handlers.rs) 1:1 对齐:
  - 请求签名: WECHATPAY2-SHA256-RSA2048, 签名串 `{method}\n{uri}\n{timestamp}\n{nonce}\n{body}\n`
  - 回调验签: 微信支付公钥 (pub_key.pem), 验签串 `{timestamp}\n{nonce}\n{body}\n`
  - 解密:     AEAD_AES_256_GCM, key=APIv3 密钥 (32 字节), nonce 12 字节, aad=associated_data
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

WECHAT_API_BASE = "https://api.mch.weixin.qq.com"
NATIVE_ORDER_URL = f"{WECHAT_API_BASE}/v3/pay/transactions/native"
QUERY_ORDER_TPL = f"{WECHAT_API_BASE}/v3/pay/transactions/out-trade-no/{{out_trade_no}}?mchid={{mch_id}}"

# 签名/验签头前缀 (与参考实现一致)
_AUTH_PREFIX = "WECHATPAY2-SHA256-RSA2048"

# 北京时间固定 UTC+8 (中国无夏令时), 用于生成微信要求的 RFC3339 time_expire
CST = timezone(timedelta(hours=8))


class WechatPayError(Exception):
    """微信支付 API / 验签 / 解密错误。"""


@dataclass
class NativeOrderResp:
    """Native 统一下单响应 (prepay_id 可能为空, code_url 为二维码内容)。"""

    prepay_id: str
    code_url: str


class WechatPayClient:
    """微信支付 v3 客户端 (公钥模式)。

    类图: WechatPayClient (create_native_order / query_order / verify_notify /
    decrypt_resource / _sign / _load_private_key / _load_public_key)
    """

    def __init__(
        self,
        mch_id: str,
        app_id: str,
        api_v3_key: str,
        api_client_cert_path: str,
        cert_serial_no: str,
        pub_key_path: str,
        pub_key_id: str,
        notify_url: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._mch_id = mch_id
        self._app_id = app_id
        self._api_v3_key = api_v3_key
        self._api_client_cert_path = api_client_cert_path
        self._cert_serial_no = cert_serial_no
        self._pub_key_path = pub_key_path
        self._pub_key_id = pub_key_id
        self._notify_url = notify_url
        # 连接复用; 测试可注入 MockTransport
        self._http = http_client or httpx.AsyncClient(timeout=10.0)

    # ── 密钥加载 ────────────────────────────────────────────
    def _load_private_key(self) -> RSAPrivateKey:
        try:
            with open(self._api_client_cert_path, "rb") as f:
                return serialization.load_pem_private_key(f.read(), password=None)  # type: ignore[return-value]
        except Exception as e:  # noqa: BLE001 — 统一转业务异常
            raise WechatPayError(f"读取商户私钥失败: {e}") from e

    def _load_public_key(self) -> RSAPublicKey:
        try:
            with open(self._pub_key_path, "rb") as f:
                return serialization.load_pem_public_key(f.read())  # type: ignore[return-value]
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"读取微信支付公钥失败: {e}") from e

    # ── 请求签名 ────────────────────────────────────────────
    def _sign(self, method: str, url: str, body: str) -> str:
        """生成 WECHATPAY2-SHA256-RSA2048 Authorization 头 (与 wechat_pay.rs 一致)。"""
        timestamp = str(int(time.time()))
        nonce = os.urandom(16).hex()  # 32 位 hex 随机串

        # uri = url 去掉主机前缀 (参考实现 trim_start_matches)
        uri = url
        for prefix in ("https://api.mch.weixin.qq.com", "https://api2.mch.weixin.qq.com"):
            if uri.startswith(prefix):
                uri = uri[len(prefix):]
                break

        sign_str = f"{method}\n{uri}\n{timestamp}\n{nonce}\n{body}\n"
        signature = self._load_private_key().sign(
            sign_str.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256()
        )
        signature_b64 = base64.b64encode(signature).decode("utf-8")

        return (
            f'{_AUTH_PREFIX} mchid="{self._mch_id}",nonce_str="{nonce}",'
            f'timestamp="{timestamp}",signature="{signature_b64}",serial_no="{self._cert_serial_no}"'
        )

    def _auth_headers(self, authorization: str) -> dict[str, str]:
        return {
            "Authorization": authorization,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "vibedollar-pay/1.0",
            "Wechatpay-Serial": self._pub_key_id,  # 公钥模式: 请求头用公钥ID
        }

    # ── 统一下单 ────────────────────────────────────────────
    async def create_native_order(
        self,
        out_trade_no: str,
        description: str,
        amount_cents: int,
        time_expire: str | None = None,
    ) -> NativeOrderResp:
        """Native 统一下单; amount_cents 单位: 分 (int)。

        请求体/请求头与参考实现 native_order 完全一致。
        """
        if time_expire is None:
            # 微信支付 v3 要求 RFC3339 格式且必须带时区偏移 (如 2026-08-10T15:00:40+08:00)。
            # 紧凑格式 yyyyMMddHHmmss 会被真实 API 以 PARAM_ERROR 拒绝 (生产已复现)。
            time_expire = (datetime.now(CST) + timedelta(minutes=30)).isoformat(
                timespec="seconds"
            )

        body = json.dumps(
            {
                "appid": self._app_id,
                "mchid": self._mch_id,
                "description": description,
                "out_trade_no": out_trade_no,
                "time_expire": time_expire,
                "notify_url": self._notify_url,
                "amount": {"total": int(amount_cents), "currency": "CNY"},
            },
            separators=(",", ":"),
        )
        authorization = self._sign("POST", NATIVE_ORDER_URL, body)

        try:
            resp = await self._http.post(
                NATIVE_ORDER_URL, headers=self._auth_headers(authorization), content=body
            )
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"HTTP 请求失败: {e}") from e

        if resp.status_code >= 300:
            raise WechatPayError(
                f"微信支付 API 错误 ({resp.status_code}): {resp.text[:500]}"
            )
        try:
            data = resp.json()
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"响应 JSON 解析失败: {e}") from e

        return NativeOrderResp(
            prepay_id=data.get("prepay_id", "") or "",
            code_url=data.get("code_url", "") or "",
        )

    # ── 订单查询 ────────────────────────────────────────────
    async def query_order(self, out_trade_no: str) -> str:
        """查询微信订单状态, 返回 trade_state (SUCCESS/NOTPAY/CLOSED/...)。

        404 (订单不存在/未支付) 按参考实现映射为 NOTPAY。
        """
        url = QUERY_ORDER_TPL.format(out_trade_no=out_trade_no, mch_id=self._mch_id)
        authorization = self._sign("GET", url, "")

        try:
            resp = await self._http.get(url, headers=self._auth_headers(authorization))
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"HTTP 请求失败: {e}") from e

        if resp.status_code == 404:
            return "NOTPAY"
        if resp.status_code >= 300:
            raise WechatPayError(
                f"微信查询失败 ({resp.status_code}): {resp.text[:500]}"
            )
        try:
            return resp.json().get("trade_state", "NOTPAY") or "NOTPAY"
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"响应 JSON 解析失败: {e}") from e

    # ── 回调验签 (微信支付公钥模式) ─────────────────────────
    def verify_notify(
        self,
        wechatpay_signature: str,
        wechatpay_timestamp: str,
        wechatpay_nonce: str,
        body: str,
    ) -> str:
        """验证回调签名, 返回 event_type (如 TRANSACTION.SUCCESS)。

        验签串 = `{timestamp}\n{nonce}\n{body}\n` (与 wechat_pay.rs::verify_notify 一致)。
        """
        sign_str = f"{wechatpay_timestamp}\n{wechatpay_nonce}\n{body}\n"
        try:
            signature = base64.b64decode(wechatpay_signature)
            self._load_public_key().verify(
                signature, sign_str.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256()
            )
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"签名验证失败: {e}") from e

        try:
            data = json.loads(body)
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"JSON 解析失败: {e}") from e
        return data.get("event_type", "") or ""

    # ── AES-256-GCM 解密 ────────────────────────────────────
    def decrypt_resource(self, api_v3_key: str, resource: dict) -> dict:
        """解密回调 resource (AEAD_AES_256_GCM)。

        与 pay_handlers.rs::decrypt_aes_256_gcm 一致:
          key=APIv3 密钥字节, nonce=12 字节, aad=associated_data, ciphertext base64 解码。
        """
        try:
            ciphertext = base64.b64decode(resource["ciphertext"])
            nonce = resource["nonce"].encode("utf-8")  # 微信下发为 12 字节原始字符串
            aad = (resource.get("associated_data") or "").encode("utf-8")
            plaintext = AESGCM(api_v3_key.encode("utf-8")).decrypt(
                nonce, ciphertext, aad
            )
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"AES 解密失败: {e}") from e
        try:
            return json.loads(plaintext.decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise WechatPayError(f"解密数据解析失败: {e}") from e
