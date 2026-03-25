"""CLI 入口：网格交易系统命令行界面"""

import argparse
import signal
import sys
import time

from exchange import BinanceClient
from grid_engine import GridEngine
from snapshot import SnapshotManager
from logger_setup import log


def cmd_start(args):
    """启动新网格"""
    client = BinanceClient()
    engine = GridEngine(
        client=client,
        symbol=args.symbol.upper(),
        grid_count=args.grids,
        grid_width=args.width,
        quantity=args.quantity,
        leverage=args.leverage,
    )

    # 优雅退出：Ctrl+C 保存快照
    def shutdown(sig, frame):
        log.info("\n收到中断信号，正在保存快照并退出...")
        engine.stop(cancel_orders=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    engine.start()

    # 保持主线程运行
    try:
        while True:
            time.sleep(60)
            engine.print_status()
    except KeyboardInterrupt:
        engine.stop(cancel_orders=False)


def cmd_resume(args):
    """从快照恢复"""
    symbol = args.symbol.upper()
    sm = SnapshotManager(symbol)
    if not sm.exists():
        log.error(f"没有找到 {symbol} 的快照文件，无法恢复")
        return

    client = BinanceClient()
    engine = GridEngine(
        client=client,
        symbol=symbol,
        grid_count=0,  # 会从快照恢复
        grid_width=0,
        quantity=0,
    )

    def shutdown(sig, frame):
        log.info("\n收到中断信号，正在保存快照并退出...")
        engine.stop(cancel_orders=False)
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    if engine.resume():
        engine.print_status()
        try:
            while True:
                time.sleep(60)
                engine.print_status()
        except KeyboardInterrupt:
            engine.stop(cancel_orders=False)


def cmd_status(args):
    """查看网格状态"""
    symbol = args.symbol.upper()
    sm = SnapshotManager(symbol)
    if not sm.exists():
        log.info(f"没有找到 {symbol} 的快照")
        return

    state = sm.load()
    if not state:
        return

    log.info("─" * 45)
    log.info(f"  交易对:   {state['symbol']}")
    log.info(f"  进场价:   {state['entry_price']}")
    log.info(f"  格数:     {state['grid_config']['grid_count']}")
    log.info(f"  宽幅:     {state['grid_config']['grid_width']}%")
    log.info(f"  每格数量: {state['grid_config']['quantity']}")
    log.info(f"  杠杆:     {state['grid_config']['leverage']}x")
    log.info(f"  累计利润: {state.get('total_profit', 0)} USDT")
    log.info(f"  成交次数: {state.get('filled_count', 0)}")
    log.info(f"  快照时间: {state.get('timestamp', '未知')}")
    log.info("─" * 45)

    # 打印网格线
    grid_lines = state.get("grid_lines", [])
    pp = state.get("price_precision", 2)
    entry = state["entry_price"]
    showed_entry = False

    for gl in reversed(grid_lines):
        icon = {"pending": "⬜", "open": "🟡", "filled": "🟢"}.get(gl["status"], "❓")
        if not showed_entry and gl["price"] < entry:
            log.info(f"  {'─' * 10} 进场价 {entry} {'─' * 10}")
            showed_entry = True
        log.info(
            f"  {icon} [{gl['index']:2d}] {gl['price']:>12.{pp}f} "
            f"{gl['side']:4s} {gl['status']}"
        )


def cmd_stop(args):
    """停止网格并撤销所有挂单"""
    symbol = args.symbol.upper()
    client = BinanceClient()

    log.info(f"正在撤销 {symbol} 的所有挂单...")
    client.cancel_all_orders(symbol)

    if args.delete_snapshot:
        sm = SnapshotManager(symbol)
        sm.delete()
        log.info("快照已删除")

    client.close()
    log.info("已停止")


def main():
    parser = argparse.ArgumentParser(
        description="Binance 合约网格交易系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py start --symbol BTCUSDT --grids 30 --width 3 --quantity 0.001 --leverage 10
  python main.py resume --symbol BTCUSDT
  python main.py status --symbol BTCUSDT
  python main.py stop --symbol BTCUSDT
        """,
    )
    subparsers = parser.add_subparsers(dest="command", help="可用命令")

    # start
    sp_start = subparsers.add_parser("start", help="启动新网格")
    sp_start.add_argument("--symbol", "-s", required=True, help="交易对，如 BTCUSDT")
    sp_start.add_argument("--grids", "-g", type=int, required=True, help="网格格数")
    sp_start.add_argument("--width", "-w", type=float, required=True, help="宽幅百分比，如 3 代表 ±3%%")
    sp_start.add_argument("--quantity", "-q", type=float, required=True, help="每格交易数量")
    sp_start.add_argument("--leverage", "-l", type=int, default=10, help="杠杆倍数 (默认 10)")

    # resume
    sp_resume = subparsers.add_parser("resume", help="从快照恢复网格")
    sp_resume.add_argument("--symbol", "-s", required=True, help="交易对")

    # status
    sp_status = subparsers.add_parser("status", help="查看网格状态")
    sp_status.add_argument("--symbol", "-s", required=True, help="交易对")

    # stop
    sp_stop = subparsers.add_parser("stop", help="停止网格并撤销挂单")
    sp_stop.add_argument("--symbol", "-s", required=True, help="交易对")
    sp_stop.add_argument("--delete-snapshot", action="store_true", help="同时删除快照文件")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return

    commands = {
        "start": cmd_start,
        "resume": cmd_resume,
        "status": cmd_status,
        "stop": cmd_stop,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
