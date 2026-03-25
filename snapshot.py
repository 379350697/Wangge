"""快照管理模块：网格状态持久化与恢复"""

import json
import os
import shutil
from datetime import datetime

from config import SNAPSHOT_DIR
from logger_setup import log


class SnapshotManager:
    """管理网格状态的保存和恢复"""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.snapshot_path = os.path.join(SNAPSHOT_DIR, f"{symbol}_snapshot.json")
        self.backup_path = os.path.join(SNAPSHOT_DIR, f"{symbol}_snapshot.bak.json")

    def save(self, state: dict):
        """保存快照（先写备份，再覆盖，防止写坏）"""
        state["timestamp"] = datetime.now().isoformat()
        state["symbol"] = self.symbol

        try:
            # 如果已有快照，先备份
            if os.path.exists(self.snapshot_path):
                shutil.copy2(self.snapshot_path, self.backup_path)

            with open(self.snapshot_path, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            log.debug(f"快照已保存: {self.snapshot_path}")
        except Exception as e:
            log.error(f"快照保存失败: {e}")

    def load(self) -> dict | None:
        """加载最新快照"""
        path = self.snapshot_path
        if not os.path.exists(path):
            # 尝试从备份恢复
            if os.path.exists(self.backup_path):
                log.warning("主快照不存在，使用备份快照")
                path = self.backup_path
            else:
                return None

        try:
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)
            log.info(f"快照已加载: {path} (时间: {state.get('timestamp', '未知')})")
            return state
        except Exception as e:
            log.error(f"快照加载失败: {e}")
            return None

    def exists(self) -> bool:
        """检查是否有可恢复的快照"""
        return os.path.exists(self.snapshot_path) or os.path.exists(self.backup_path)

    def delete(self):
        """删除快照"""
        for p in [self.snapshot_path, self.backup_path]:
            if os.path.exists(p):
                os.remove(p)
        log.info("快照已删除")
