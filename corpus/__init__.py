"""不全书加工管线（release 构建期私有工具，架构文档 §三 corpus/ 定位，排期 D3-R2）。

定位红线（监督方拍板，⛔ 不可违反）：

- ⛔ 本包**不被** backend/app 运行时代码 import；⛔ 不进 PyInstaller 收集（不进 exe）；
  Phase 3 公开仓库时不开源；包内 ⛔ 不出现 HTTP / 任务模型 / SSE / 前端 / Rust 概念；
- 管线入口仅一种 = **目录直读**（「zip 上传」通道已随 F-02-3 删除废止）；
- 切块 / 嵌入 / 入库 / 检索全部复用 backend 的 ``app.core.rag`` 公共面，建库建表与
  连接全部经 ``app.db`` 公共面（⛔ 不裸 sqlite3.connect、⛔ 不自拼路径）。

sys.path 处理（申报）：本包位于仓库顶层 ``corpus/``，复用 ``backend/app`` 包的
唯一方式是 import 时把 ``<仓库根>/backend`` 插入 ``sys.path``（⛔ 不改 backend
包结构；pytest 侧另有 pythonpath 配置，二者并存无害）。
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND_DIR: Path = Path(__file__).resolve().parents[1] / "backend"
if _BACKEND_DIR.is_dir() and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

__all__ = ["_BACKEND_DIR"]
