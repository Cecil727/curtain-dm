"""全局预设 NPC 库（core 层）：纯文件存储 + chara_card_v2 校验 + 立绘管理。

- 存储实现与口径见 :mod:`app.core.presets.library`；
- 随包种子数据见 ``seed/library.json``（首建库唯一来源，建库后不再补种）；
- ⛔ 本包不 import fastapi、不碰 db 层五库注册表、不落 ``save/<档案>/``。
"""

from app.core.presets import library

__all__ = ["library"]