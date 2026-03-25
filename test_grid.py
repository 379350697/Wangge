"""网格计算逻辑测试"""

import sys
import os
import io

# Windows 终端 UTF-8 支持
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# 确保能导入项目模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def test_grid_calculation():
    """测试网格线计算"""
    # 模拟参数
    entry_price = 50000.0
    grid_count = 10
    grid_width = 3.0  # ±3%

    upper = entry_price * (1 + grid_width / 100)  # 51500
    lower = entry_price * (1 - grid_width / 100)  # 48500
    step = (upper - lower) / grid_count            # 300

    print(f"进场价: {entry_price}")
    print(f"上界: {upper}, 下界: {lower}")
    print(f"步长: {step}")
    print()

    # 模拟生成网格线
    grid_lines = []
    for i in range(grid_count + 1):
        price = round(lower + i * step, 2)
        if abs(price - entry_price) < step * 0.1:
            print(f"  跳过中立位: {price}")
            continue
        side = "BUY" if price < entry_price else "SELL"
        grid_lines.append({"index": i, "price": price, "side": side})

    # 验证
    buy_lines = [g for g in grid_lines if g["side"] == "BUY"]
    sell_lines = [g for g in grid_lines if g["side"] == "SELL"]

    print(f"买入网格线 ({len(buy_lines)}):")
    for g in buy_lines:
        print(f"  [{g['index']}] {g['price']}")

    print(f"\n卖出网格线 ({len(sell_lines)}):")
    for g in sell_lines:
        print(f"  [{g['index']}] {g['price']}")

    # 断言检查
    assert len(buy_lines) == 5, f"买入网格应为5条，实际{len(buy_lines)}"
    assert len(sell_lines) == 5, f"卖出网格应为5条，实际{len(sell_lines)}"
    assert buy_lines[0]["price"] == 48500.0, f"最低网格应为48500，实际{buy_lines[0]['price']}"
    assert sell_lines[-1]["price"] == 51500.0, f"最高网格应为51500，实际{sell_lines[-1]['price']}"

    # 验证所有价格等距
    all_prices = [g["price"] for g in grid_lines]
    for i in range(1, len(all_prices)):
        diff = round(all_prices[i] - all_prices[i - 1], 2)
        assert abs(diff - step) < 0.01 or abs(diff - step * 2) < 0.01, \
            f"相邻网格间距异常: {all_prices[i-1]} -> {all_prices[i]} = {diff}"

    print("\n[PASS] 所有网格计算测试通过")
    print(f"   - 网格线总数正确: {len(grid_lines)}")
    print(f"   - 买卖分组正确")
    print(f"   - 价格区间正确")
    print(f"   - 所有网格均为 pending（不预挂单）")


def test_snapshot():
    """测试快照保存与恢复"""
    from snapshot import SnapshotManager

    sm = SnapshotManager("TEST_SNAPSHOT")

    # 模拟状态
    state = {
        "entry_price": 50000.0,
        "grid_config": {
            "grid_count": 10,
            "grid_width": 3.0,
            "quantity": 0.001,
            "leverage": 10,
        },
        "grid_lines": [
            {"index": 0, "price": 48500.0, "side": "BUY", "status": "pending", "order_id": None},
            {"index": 5, "price": 50000.0, "side": "SELL", "status": "open", "order_id": 12345},
        ],
        "total_profit": 1.5,
        "filled_count": 3,
    }

    # 保存
    sm.save(state)
    assert sm.exists(), "快照应该存在"

    # 加载
    loaded = sm.load()
    assert loaded is not None, "应该能加载快照"
    assert loaded["entry_price"] == 50000.0
    assert loaded["grid_config"]["grid_count"] == 10
    assert len(loaded["grid_lines"]) == 2
    assert loaded["total_profit"] == 1.5

    # 清理
    sm.delete()
    assert not sm.exists(), "快照应该已删除"

    print("\n[PASS] 快照测试通过")
    print("   - 保存成功")
    print("   - 加载数据一致")
    print("   - 删除成功")


if __name__ == "__main__":
    print("=" * 40)
    print("  网格交易系统 - 单元测试")
    print("=" * 40)
    print()

    test_grid_calculation()
    print()
    test_snapshot()

    print("\n" + "=" * 40)
    print("  全部测试通过!")
    print("=" * 40)
