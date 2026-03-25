"""Binance USDⓈ-M 合约 API 封装（使用内置 urllib，无需额外安装 requests）"""

import time
import hashlib
import hmac
import json
import threading
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import websocket

from config import API_KEY, API_SECRET, BASE_URL, WS_URL, USE_TESTNET
from logger_setup import log


class BinanceClient:
    """Binance 合约交易客户端"""

    def __init__(self):
        self.base_url = BASE_URL
        self.ws_url = WS_URL
        self._ws = None
        self._ws_thread = None
        self._ws_running = False
        self._user_ws = None
        self._user_ws_thread = None
        self._listen_key = None
        self._listen_key_timer = None

        env_tag = "Testnet" if USE_TESTNET else "正式环境"
        log.info(f"Binance 客户端初始化 [{env_tag}]")

    # ─── HTTP 请求 ────────────────────────────────────────

    def _sign(self, params: dict) -> dict:
        """为请求参数添加时间戳和签名"""
        params["timestamp"] = int(time.time() * 1000)
        query_string = urlencode(params)
        signature = hmac.new(
            API_SECRET.encode(), query_string.encode(), hashlib.sha256
        ).hexdigest()
        params["signature"] = signature
        return params

    def _request(self, method: str, path: str, params: dict = None, signed: bool = True):
        """发送 HTTP 请求 (使用内置 urllib)"""
        params = params or {}
        if signed:
            params = self._sign(params)

        query_string = urlencode(params)

        if method == "GET" or method == "DELETE":
            url = f"{self.base_url}{path}?{query_string}"
            data = None
        else:
            url = f"{self.base_url}{path}"
            data = query_string.encode("utf-8")

        req = Request(url, data=data, method=method)
        req.add_header("X-MBX-APIKEY", API_KEY)
        req.add_header("Content-Type", "application/x-www-form-urlencoded")

        try:
            with urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body)
        except HTTPError as e:
            body = e.read().decode("utf-8")
            log.error(f"API 错误 [{e.code}]: {body}")
            return None
        except Exception as e:
            log.error(f"请求异常: {e}")
            return None

    # ─── REST API ─────────────────────────────────────────

    def get_mark_price(self, symbol: str) -> float | None:
        """获取标记价格"""
        data = self._request("GET", "/fapi/v1/premiumIndex", {"symbol": symbol}, signed=False)
        if data:
            return float(data["markPrice"])
        return None

    def get_exchange_info(self, symbol: str) -> dict | None:
        """获取交易对信息（价格精度、数量精度等）"""
        data = self._request("GET", "/fapi/v1/exchangeInfo", signed=False)
        if data:
            for s in data["symbols"]:
                if s["symbol"] == symbol:
                    return s
        return None

    def set_leverage(self, symbol: str, leverage: int):
        """设置杠杆"""
        data = self._request("POST", "/fapi/v1/leverage", {
            "symbol": symbol,
            "leverage": leverage,
        })
        if data:
            log.info(f"杠杆已设置: {symbol} x{leverage}")
        return data

    def set_margin_type(self, symbol: str, margin_type: str = "CROSSED"):
        """设置保证金类型 (ISOLATED / CROSSED)"""
        data = self._request("POST", "/fapi/v1/marginType", {
            "symbol": symbol,
            "marginType": margin_type,
        })
        # 如果已经是该类型，Binance 会返回 -4046 错误，可以忽略
        if data:
            log.info(f"保证金类型: {margin_type}")
        return data

    def place_limit_order(self, symbol: str, side: str, price: float,
                          quantity: float, reduce_only: bool = False) -> dict | None:
        """下限价单
        side: BUY / SELL
        """
        params = {
            "symbol": symbol,
            "side": side,
            "type": "LIMIT",
            "timeInForce": "GTC",
            "price": str(price),
            "quantity": str(quantity),
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        data = self._request("POST", "/fapi/v1/order", params)
        if data:
            log.info(f"挂单成功: {side} {quantity} @ {price} | orderId={data['orderId']}")
        return data

    def cancel_order(self, symbol: str, order_id: int) -> dict | None:
        """撤销订单"""
        data = self._request("DELETE", "/fapi/v1/order", {
            "symbol": symbol,
            "orderId": order_id,
        })
        if data:
            log.info(f"撤单成功: orderId={order_id}")
        return data

    def cancel_all_orders(self, symbol: str) -> dict | None:
        """撤销所有挂单"""
        data = self._request("DELETE", "/fapi/v1/allOpenOrders", {
            "symbol": symbol,
        })
        if data:
            log.info(f"已撤销 {symbol} 所有挂单")
        return data

    def get_open_orders(self, symbol: str) -> list:
        """查询所有挂单"""
        data = self._request("GET", "/fapi/v1/openOrders", {"symbol": symbol})
        return data if data else []

    def get_position(self, symbol: str) -> dict | None:
        """查询持仓"""
        data = self._request("GET", "/fapi/v2/positionRisk", {"symbol": symbol})
        if data:
            for pos in data:
                if pos["symbol"] == symbol:
                    return pos
        return None

    # ─── WebSocket: 标记价格 ──────────────────────────────

    def start_price_ws(self, symbol: str, callback):
        """启动标记价格 WebSocket
        callback(price: float) 会在每次收到新价格时被调用
        """
        stream = f"{symbol.lower()}@markPrice@1s"
        url = f"{self.ws_url}/ws/{stream}"

        def on_message(ws, message):
            try:
                data = json.loads(message)
                price = float(data["p"])
                callback(price)
            except Exception as e:
                log.error(f"价格WS解析错误: {e}")

        def on_error(ws, error):
            log.error(f"价格WS错误: {error}")

        def on_close(ws, close_status, close_msg):
            log.warning("价格WS已断开")
            if self._ws_running:
                log.info("价格WS 3秒后重连...")
                time.sleep(3)
                self._connect_price_ws(url, on_message, on_error, on_close)

        def on_open(ws):
            log.info(f"价格WS已连接: {stream}")

        self._ws_running = True
        self._connect_price_ws(url, on_message, on_error, on_close, on_open)

    def _connect_price_ws(self, url, on_message, on_error, on_close, on_open=None):
        self._ws = websocket.WebSocketApp(
            url,
            on_message=on_message,
            on_error=on_error,
            on_close=on_close,
            on_open=on_open,
        )
        self._ws_thread = threading.Thread(target=self._ws.run_forever, daemon=True)
        self._ws_thread.start()

    # ─── WebSocket: 用户数据流（订单成交） ────────────────

    def _get_listen_key(self) -> str | None:
        """获取用户数据流 listenKey"""
        data = self._request("POST", "/fapi/v1/listenKey", signed=False)
        if data:
            return data.get("listenKey")
        return None

    def _keep_listen_key(self):
        """每 30 分钟延长 listenKey"""
        self._request("PUT", "/fapi/v1/listenKey", signed=False)
        if self._ws_running:
            self._listen_key_timer = threading.Timer(1800, self._keep_listen_key)
            self._listen_key_timer.daemon = True
            self._listen_key_timer.start()

    def start_user_ws(self, on_order_filled):
        """启动用户数据流 WebSocket
        on_order_filled(order_data: dict) 当订单 FILLED 时被调用
        """
        self._listen_key = self._get_listen_key()
        if not self._listen_key:
            log.error("获取 listenKey 失败")
            return

        url = f"{self.ws_url}/ws/{self._listen_key}"

        def on_message(ws, message):
            try:
                data = json.loads(message)
                if data.get("e") == "ORDER_TRADE_UPDATE":
                    order = data["o"]
                    if order["X"] == "FILLED":
                        log.info(
                            f"订单成交: {order['S']} {order['q']} @ {order['ap']} "
                            f"| orderId={order['i']}"
                        )
                        on_order_filled(order)
            except Exception as e:
                log.error(f"用户WS解析错误: {e}")

        def on_error(ws, error):
            log.error(f"用户WS错误: {error}")

        def on_close(ws, close_status, close_msg):
            log.warning("用户WS已断开")
            if self._ws_running:
                log.info("用户WS 3秒后重连...")
                time.sleep(3)
                self._listen_key = self._get_listen_key()
                if self._listen_key:
                    new_url = f"{self.ws_url}/ws/{self._listen_key}"
                    self._connect_user_ws(new_url, on_message, on_error, on_close)

        def on_open(ws):
            log.info("用户数据流WS已连接")

        self._connect_user_ws(url, on_message, on_error, on_close, on_open)
        self._keep_listen_key()

    def _connect_user_ws(self, url, on_message, on_error, on_close, on_open=None):
        self._user_ws = websocket.WebSocketApp(
            url,
            on_message=on_message,
            on_error=on_error,
            on_close=on_close,
            on_open=on_open,
        )
        self._user_ws_thread = threading.Thread(target=self._user_ws.run_forever, daemon=True)
        self._user_ws_thread.start()

    # ─── 关闭 ────────────────────────────────────────────

    def close(self):
        """关闭所有连接"""
        self._ws_running = False
        if self._listen_key_timer:
            self._listen_key_timer.cancel()
        if self._ws:
            self._ws.close()
        if self._user_ws:
            self._user_ws.close()
        log.info("Binance 客户端已关闭")
