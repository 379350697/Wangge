"""配置模块：加载环境变量和交易参数"""

import os
from dotenv import load_dotenv

load_dotenv()

# Binance API 配置
API_KEY = os.getenv("BINANCE_API_KEY", "")
API_SECRET = os.getenv("BINANCE_API_SECRET", "")
USE_TESTNET = os.getenv("USE_TESTNET", "true").lower() == "true"

# Testnet URLs
TESTNET_BASE_URL = "https://testnet.binancefuture.com"
TESTNET_WS_URL = "wss://stream.binancefuture.com"

# 正式环境 URLs
LIVE_BASE_URL = "https://fapi.binance.com"
LIVE_WS_URL = "wss://fstream.binance.com"

# 根据环境选择 URL
BASE_URL = TESTNET_BASE_URL if USE_TESTNET else LIVE_BASE_URL
WS_URL = TESTNET_WS_URL if USE_TESTNET else LIVE_WS_URL

# 快照存储路径
SNAPSHOT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(SNAPSHOT_DIR, exist_ok=True)
