"""网格引擎核心：网格计算、渐进式挂单、成交对向挂单"""

import threading
import time

from exchange import BinanceClient
from snapshot import SnapshotManager
from logger_setup import log


class GridLine:
    """单个网格线"""

    def __init__(self, index: int, price: float, side: str):
        """
        index: 网格编号（0 = 最低价格）
        price: 网格价格
        side:  BUY（低于进场价）/ SELL（高于进场价）
        """
        self.index = index
        self.price = price
        self.side = side
        # pending = 等待价格触达 | open = 已挂单 | filled = 已成交
        self.status = "pending"
        self.order_id = None

    def to_dict(self):
        return {
            "index": self.index,
            "price": self.price,
            "side": self.side,
            "status": self.status,
            "order_id": self.order_id,
        }

    @staticmethod
    def from_dict(d):
        gl = GridLine(d["index"], d["price"], d["side"])
        gl.status = d["status"]
        gl.order_id = d.get("order_id")
        return gl


class GridEngine:
    """网格交易引擎"""

    def __init__(self, client: BinanceClient, symbol: str, grid_count: int,
                 grid_width: float, quantity: float, leverage: int = 10):
        """
        symbol:     交易对，如 BTCUSDT
        grid_count: 总格数（上下各一半）
        grid_width: 宽幅百分比，如 3 代表 ±3%
        quantity:   每格交易数量
        leverage:   杠杆倍数
        """
        self.client = client
        self.symbol = symbol
        self.grid_count = grid_count
        self.grid_width = grid_width
        self.quantity = quantity
        self.leverage = leverage

        self.entry_price = 0.0
        self.grid_lines: list[GridLine] = []
        self.total_profit = 0.0
        self.filled_count = 0
        self.price_precision = 2  # 价格小数位
        self.qty_precision = 3    # 数量小数位

        self.snapshot_mgr = SnapshotManager(symbol)
        self._running = False
        self._last_price = 0.0
        self._lock = threading.Lock()

    # ─── 网格计算 ────────────────────────────────────────

    def _calculate_grid_lines(self):
        """以 entry_price 为中心计算网格线"""
        upper_bound = self.entry_price * (1 + self.grid_width / 100)
        lower_bound = self.entry_price * (1 - self.grid_width / 100)
        total_range = upper_bound - lower_bound
        step = total_range / self.grid_count

        self.grid_lines = []
        for i in range(self.grid_count + 1):
            price = round(lower_bound + i * step, self.price_precision)
            # 跳过与进场价格完全相同的网格线
            if abs(price - self.entry_price) < step * 0.1:
                continue
            side = "BUY" if price < self.entry_price else "SELL"
            gl = GridLine(i, price, side)
            self.grid_lines.append(gl)

        buy_count = sum(1 for g in self.grid_lines if g.side == "BUY")
        sell_count = sum(1 for g in self.grid_lines if g.side == "SELL")
        log.info(
            f"网格线计算完成: 共 {len(self.grid_lines)} 条 "
            f"(买{buy_count}/卖{sell_count}), "
            f"区间 [{lower_bound:.{self.price_precision}f} ~ "
            f"{upper_bound:.{self.price_precision}f}], "
            f"步长 {step:.{self.price_precision}f}"
        )

    def _fetch_precision(self):
        """获取交易对精度"""
        info = self.client.get_exchange_info(self.symbol)
        if info:
            for f in info.get("filters", []):
                if f["filterType"] == "PRICE_FILTER":
                    tick = f["tickSize"]
                    self.price_precision = max(0, len(tick.rstrip("0").split(".")[-1]))
                elif f["filterType"] == "LOT_SIZE":
                    step = f["stepSize"]
                    self.qty_precision = max(0, len(step.rstrip("0").split(".")[-1]))
            log.info(f"精度: 价格 {self.price_precision} 位, 数量 {self.qty_precision} 位")

    # ─── 启动 ────────────────────────────────────────────

    def start(self):
        """新建网格并启动"""
        log.info("=" * 50)
        log.info(f"启动网格交易: {self.symbol}")
        log.info(f"参数: 格数={self.grid_count}, 宽幅={self.grid_width}%, "
                 f"数量={self.quantity}, 杠杆={self.leverage}x")
        log.info("=" * 50)

        # 准备交易环境
        self._fetch_precision()
        self.client.set_leverage(self.symbol, self.leverage)
        self.client.set_margin_type(self.symbol, "CROSSED")

        # 获取当前标记价格作为进场价
        self.entry_price = self.client.get_mark_price(self.symbol)
        if not self.entry_price:
            log.error("无法获取标记价格，启动失败")
            return
        log.info(f"进场价格: {self.entry_price}")

        # 计算网格线
        self._calculate_grid_lines()

        # 保存初始快照
        self._save_snapshot()

        # 启动监听
        self._start_listening()

    def resume(self):
        """从快照恢复"""
        if not self.snapshot_mgr.exists():
            log.error("没有找到可恢复的快照")
            return False

        state = self.snapshot_mgr.load()
        if not state:
            log.error("快照加载失败")
            return False

        log.info("=" * 50)
        log.info(f"从快照恢复网格: {self.symbol}")
        log.info("=" * 50)

        # 恢复状态
        self.entry_price = state["entry_price"]
        self.grid_count = state["grid_config"]["grid_count"]
        self.grid_width = state["grid_config"]["grid_width"]
        self.quantity = state["grid_config"]["quantity"]
        self.leverage = state["grid_config"]["leverage"]
        self.total_profit = state.get("total_profit", 0)
        self.filled_count = state.get("filled_count", 0)
        self.price_precision = state.get("price_precision", 2)
        self.qty_precision = state.get("qty_precision", 3)

        # 恢复网格线
        self.grid_lines = [GridLine.from_dict(gl) for gl in state["grid_lines"]]

        log.info(f"进场价: {self.entry_price}, 总利润: {self.total_profit}")

        # 同步 Binance 挂单状态
        self._sync_orders()

        # 启动监听
        self._start_listening()
        return True

    def _sync_orders(self):
        """同步 Binance 实际挂单与本地状态"""
        open_orders = self.client.get_open_orders(self.symbol)
        open_order_ids = {o["orderId"] for o in open_orders}

        synced = 0
        for gl in self.grid_lines:
            if gl.status == "open" and gl.order_id:
                if gl.order_id not in open_order_ids:
                    # 挂单已经不在了（可能已成交或被撤销），重置为 pending
                    log.warning(f"网格 [{gl.index}] {gl.price} 挂单已失效，重置为 pending")
                    gl.status = "pending"
                    gl.order_id = None
                    synced += 1

        if synced:
            log.info(f"同步了 {synced} 个失效挂单")
            self._save_snapshot()

    # ─── 监听 ────────────────────────────────────────────

    def _start_listening(self):
        """启动 WebSocket 监听"""
        self._running = True

        # 启动标记价格监听
        self.client.start_price_ws(self.symbol, self._on_price_update)

        # 启动用户数据流（订单成交监听）
        self.client.start_user_ws(self._on_order_filled)

        log.info("WebSocket 监听已启动，网格运行中...")

    def _on_price_update(self, price: float):
        """价格更新回调：检查是否需要激活 pending 网格"""
        with self._lock:
            prev_price = self._last_price
            self._last_price = price

            if prev_price == 0:
                return  # 第一次收到价格，跳过

            # 遍历所有 pending 网格线，检查价格是否穿越
            for gl in self.grid_lines:
                if gl.status != "pending":
                    continue

                crossed = False
                if gl.side == "BUY" and prev_price > gl.price >= price:
                    # 价格从上方穿越到下方 → 挂买单
                    crossed = True
                elif gl.side == "SELL" and prev_price < gl.price <= price:
                    # 价格从下方穿越到上方 → 挂卖单
                    crossed = True

                if crossed:
                    self._activate_grid(gl)

    def _activate_grid(self, gl: GridLine):
        """激活一个网格线：挂出限价单"""
        log.info(f"价格穿越网格 [{gl.index}] {gl.price} → 挂 {gl.side} 单")

        qty = round(self.quantity, self.qty_precision)
        result = self.client.place_limit_order(
            self.symbol, gl.side, gl.price, qty
        )

        if result:
            gl.status = "open"
            gl.order_id = result["orderId"]
            self._save_snapshot()
        else:
            log.error(f"网格 [{gl.index}] 挂单失败")

    def _on_order_filled(self, order_data: dict):
        """订单成交回调：在对向挂新单"""
        with self._lock:
            order_id = order_data["i"]
            filled_side = order_data["S"]       # BUY / SELL
            filled_price = float(order_data["ap"])  # 平均成交价
            filled_qty = float(order_data["q"])

            # 找到对应的网格线
            target_gl = None
            for gl in self.grid_lines:
                if gl.order_id == order_id:
                    target_gl = gl
                    break

            if not target_gl:
                log.warning(f"成交订单 {order_id} 未找到对应网格线，可能是手动单")
                return

            # 更新状态
            target_gl.status = "filled"
            self.filled_count += 1

            log.info(
                f"✅ 网格 [{target_gl.index}] 成交: {filled_side} "
                f"{filled_qty} @ {filled_price}"
            )

            # 计算利润（简化：卖出获利，买入记为成本）
            grid_step = self._get_grid_step()
            if filled_side == "SELL":
                self.total_profit += grid_step * filled_qty
            elif filled_side == "BUY":
                self.total_profit += grid_step * filled_qty

            log.info(f"💰 累计网格利润: ~{self.total_profit:.4f} USDT")

            # 对向挂单：买成交 → 上方挂卖，卖成交 → 下方挂买
            self._place_counter_order(target_gl, filled_side)
            self._save_snapshot()

    def _place_counter_order(self, filled_gl: GridLine, filled_side: str):
        """在成交网格的对向挂出新限价单"""
        grid_step = self._get_grid_step()

        if filled_side == "BUY":
            # 买入成交 → 在上方一格挂卖单（平多获利）
            counter_price = round(filled_gl.price + grid_step, self.price_precision)
            counter_side = "SELL"
        else:
            # 卖出成交 → 在下方一格挂买单（平空获利）
            counter_price = round(filled_gl.price - grid_step, self.price_precision)
            counter_side = "BUY"

        # 查找对向网格线
        counter_gl = None
        for gl in self.grid_lines:
            if abs(gl.price - counter_price) < 10 ** (-self.price_precision):
                counter_gl = gl
                break

        if counter_gl and counter_gl.status in ("pending", "filled"):
            # 重用已有网格线
            qty = round(self.quantity, self.qty_precision)
            result = self.client.place_limit_order(
                self.symbol, counter_side, counter_price, qty
            )
            if result:
                counter_gl.status = "open"
                counter_gl.order_id = result["orderId"]
                counter_gl.side = counter_side
                log.info(
                    f"↔️ 对向挂单: {counter_side} @ {counter_price} "
                    f"(网格 [{counter_gl.index}])"
                )
        else:
            # 对向超出网格范围，直接挂单但不跟踪
            log.warning(f"对向价格 {counter_price} 超出网格范围，跳过")

        # 重置已成交的网格线状态为 pending，等待下次触发
        filled_gl.status = "pending"
        filled_gl.order_id = None

    def _get_grid_step(self) -> float:
        """计算网格步长"""
        upper = self.entry_price * (1 + self.grid_width / 100)
        lower = self.entry_price * (1 - self.grid_width / 100)
        return (upper - lower) / self.grid_count

    # ─── 快照 ────────────────────────────────────────────

    def _save_snapshot(self):
        """保存当前状态快照"""
        state = {
            "entry_price": self.entry_price,
            "grid_config": {
                "grid_count": self.grid_count,
                "grid_width": self.grid_width,
                "quantity": self.quantity,
                "leverage": self.leverage,
            },
            "price_precision": self.price_precision,
            "qty_precision": self.qty_precision,
            "grid_lines": [gl.to_dict() for gl in self.grid_lines],
            "total_profit": self.total_profit,
            "filled_count": self.filled_count,
        }
        self.snapshot_mgr.save(state)

    # ─── 状态查询 ────────────────────────────────────────

    def get_status(self) -> dict:
        """获取当前网格状态"""
        pending = sum(1 for g in self.grid_lines if g.status == "pending")
        open_count = sum(1 for g in self.grid_lines if g.status == "open")
        filled = sum(1 for g in self.grid_lines if g.status == "filled")
        return {
            "symbol": self.symbol,
            "entry_price": self.entry_price,
            "current_price": self._last_price,
            "grid_count": self.grid_count,
            "grid_width": f"{self.grid_width}%",
            "quantity": self.quantity,
            "leverage": self.leverage,
            "grid_lines": {
                "pending": pending,
                "open": open_count,
                "filled": filled,
            },
            "total_profit": round(self.total_profit, 4),
            "filled_count": self.filled_count,
        }

    def print_status(self):
        """打印网格状态表"""
        status = self.get_status()
        log.info("─" * 45)
        log.info(f"  交易对:   {status['symbol']}")
        log.info(f"  进场价:   {status['entry_price']}")
        log.info(f"  当前价:   {status['current_price']}")
        log.info(f"  格数:     {status['grid_count']}")
        log.info(f"  宽幅:     {status['grid_width']}")
        log.info(f"  每格数量: {status['quantity']}")
        log.info(f"  杠杆:     {status['leverage']}x")
        log.info(f"  网格状态: 等待{status['grid_lines']['pending']} / "
                 f"挂单{status['grid_lines']['open']} / "
                 f"成交{status['grid_lines']['filled']}")
        log.info(f"  累计利润: {status['total_profit']} USDT")
        log.info(f"  成交次数: {status['filled_count']}")
        log.info("─" * 45)

        # 打印每条网格线详情
        for gl in reversed(self.grid_lines):
            marker = "📍" if gl.side == "SELL" else "📍"
            status_icon = {"pending": "⬜", "open": "🟡", "filled": "🟢"}
            icon = status_icon.get(gl.status, "❓")
            entry_marker = ""
            log.info(
                f"  {icon} [{gl.index:2d}] {gl.price:>12.{self.price_precision}f} "
                f"{gl.side:4s} {gl.status:7s} "
                f"{'oid=' + str(gl.order_id) if gl.order_id else ''}"
            )
            # 在进场价附近显示标记
            if gl.side == "SELL" and gl == next(
                (g for g in self.grid_lines if g.side == "SELL"), None
            ):
                log.info(f"  {'─' * 10} 进场价 {self.entry_price} {'─' * 10}")

    # ─── 停止 ────────────────────────────────────────────

    def stop(self, cancel_orders: bool = False):
        """停止网格"""
        self._running = False
        self._save_snapshot()

        if cancel_orders:
            log.info("撤销所有挂单...")
            self.client.cancel_all_orders(self.symbol)

        self.client.close()
        log.info("网格已停止，快照已保存")
