# 内置传奇 NPC 卡包 v1.0

内置位置：全局预设 NPC 库的「经典传奇人物」组。仓库管理页可查看和管理，备团页可按既有流程将人格装配到模组 NPC，开团页使用装配后的在册人物。

人物共 13 位：瓦罗、杜尔南、伊尔明斯特、魔邓肯、塔莎、莱拉·银手、瓦婕拉·莎法尔、崔斯特·杜垩登、明斯克与布布、鲁道夫·范·里希腾、珊娜萨、施特拉德·冯·扎洛维奇、费兹本。

## 随包资源

- `backend/app/core/presets/seed/cards/`：13 张原始 chara_card_v2 JSON，字节不变。
- `seed/library.json`：由现有 `parse_chara_card_v2` 解析的完整常用字段，固定 ID 为 `legendary-<slug>`。
- `seed/portraits/`：13 张 WebP，832×1216，quality=90、method=6，总计 1,678,404 字节。伊尔明斯特使用经确认的试稿 v1；其它使用人物肖像终稿。
- `seed/official-portraits/`：13 张来自卡包 `官网人物肖像/` 的原始 WebP 和 JPEG，按固定人物 ID 命名，随安装包离线使用。
- `seed/manifest.json`：源文件名、卡片 / 源 PNG / 输出 WebP 的 SHA-256、尺寸与体积，便于核对对应关系。
- `seed/legacy-community-v0.json`：旧版两张占位卡的精确基线，仅用于升级时识别未修改占位。

PyInstaller 显式收集整个 seed 目录到 `app/core/presets/seed`，运行时按模块所在目录解析，不依赖原始卡包的绝对路径。Pillow 仅用于构建资源，运行时读取图片不依赖图像处理库。

## NPC 会话肖像

「设置 → 肖像风格选择」默认使用「官方肖像」，也可选「AI油画肖像」。设置保存后，备团的「模组 NPC 库」「预设 NPC 库」和仓库管理的预览随所选风格更新。会话窗口在打开时读取所选风格，已打开的窗口保留当前图片。装配过的 NPC 通过保存的预设 ID 匹配两个版本。NPC 单独上传的肖像优先，其次沿用仓库管理里为预设上传的肖像，再按设置选择内置版本。

| 人物 | 固定 ID | 官网肖像源文件 |
| --- | --- | --- |
| 瓦罗 | `legendary-volo` | `Volo-5e.webp` |
| 杜尔南 | `legendary-durnan` | `Durnan-5e.webp` |
| 伊尔明斯特 | `legendary-elminster` | `Elmisnter_5e.webp` |
| 魔邓肯 | `legendary-mordenkainen` | `Mordenkainen_VEoR.webp` |
| 塔莎 | `legendary-tasha` | `Iggwilv-5e.webp` |
| 莱拉·银手 | `legendary-laeral-silverhand` | `Laeral-5e.webp` |
| 瓦婕拉·莎法尔 | `legendary-vajra-safahr` | `Vajra-5e.webp` |
| 崔斯特·杜垩登 | `legendary-drizzt` | `Drizzt-5e.webp` |
| 明斯克与布布 | `legendary-minsc-and-boo` | `Minsc_and_Boo_CLB_alt.webp` |
| 鲁道夫·范·里希腾 | `legendary-van-richten` | `Rictavio.webp` |
| 珊娜萨 | `legendary-xanathar` | `Xanathar.jpg` |
| 施特拉德·冯·扎洛维奇 | `legendary-strahd` | `Strahd-5e.webp` |
| 费兹本 | `legendary-fizban` | `fizban-artwork.jpg` |

## 安装与升级

首次建库复制角色索引和肖像到 `<data_dir>/presets/`。旧库缺少 `builtinRevision` 时视为 0，只执行一次 v1 内容安装；安装完成后写入 `builtinRevision=1`。公开 HTTP 响应结构保持不变。

升级只移除与旧基线完全相同的 community-1 / community-2。修改过卡片、备注或上传过肖像的旧条目保留。自定义组、经典种族组及其删除状态保持；遇到已有同 ID 角色时保留现有内容。安装后用户删除的传奇人物不会随重启恢复，更换的肖像也不会被随包图片覆盖。

图片先复制，索引最后原子提交；图片缺失或提交失败不记录安装完成，可在修复后重试。不会自动重装或改动各模组已装配的 NPC，也不会把传奇肖像强加到魂穿后的模组人物。

## 重新生成

在仓库根目录执行（后端环境需包含 build 依赖组）：

```powershell
backend/.venv/Scripts/python.exe scripts/build_legendary_npcs.py `
  --cards-dir '<经典传奇NPC卡包目录>' `
  --elminster-portrait '<帷幕_立绘_传奇NPC_03_伊尔明斯特_v1.png>'
```

构建不修改源卡和源 PNG。更换正式内容应显式设计下一个内容修订的升级策略，不能靠重启覆盖用户当前库。

## 验证

`backend/tests/test_legendary_presets.py` 覆盖 13 卡字段与 SHA-256、肖像 HTTP 返回、人格提取、旧库升级保留用户数据、删除不复活、图片缺失 / 索引提交失败后的重试，以及模拟安装版资源路径迁移。既有预设库、NPC 装配、立绘和 roster 测试一并回归。
