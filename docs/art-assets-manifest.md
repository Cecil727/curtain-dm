# UI 美术资源清单与替换契约

D9R4 建立。工程权威：当轮任务卡与 feed-d9r4-visual-spec.md、feed-d9r4-art-slots.md。
机器清单：frontend/src/assets/ui/manifest.json。颜色、圆角、遮罩为方向初值，审美终值归 V 轮 gpt-6-astra 与塞西尔验收。

## 十二槽清单

| slotId | sample 文件 | viewBox | finalFile / 终态 | 预算 | CSS 令牌 | 消费轮 / 本轮 |
|---|---|---|---|---|---|---|---|
| logo | ui-logo.svg | 256×256 | ui-logo-final.svg | 4 KiB | --art-logo | V2 / 接线 |
| splash-frame-01 | ui-splash-frame-01.svg | 1280×800 | ui-splash-frame-01.webp | 2048 KiB | --art-splash-frame-01 | V1 / 未接线 |
| bg-play | ui-bg-play.svg | 1920×1080 | ui-bg-play.webp | 400 KiB | --bg-main-play | V1 / 接线 |
| bg-prepare | ui-bg-prepare.svg | 1920×1080 | ui-bg-prepare.webp | 400 KiB | --bg-main-prepare | V1 / 接线 |
| bg-vault | ui-bg-vault.svg | 1920×1080 | ui-bg-vault.webp | 400 KiB | --bg-main-vault | V1 / 接线 |
| bg-settings | ui-bg-settings.svg | 1920×1080 | ui-bg-settings.webp | 400 KiB | --bg-main-settings | V1 / 接线 |
| empty-npc-library | ui-empty-npc-library.svg | 1024×1024 | ui-empty-npc-library.webp | 80 KiB | --art-empty-npc-library | V3 / 接线 |
| empty-candidates | ui-empty-candidates.svg | 1024×1024 | ui-empty-candidates.webp | 80 KiB | --art-empty-candidates | V3 / 接线 |
| empty-retrieval | ui-empty-retrieval.svg | 1024×1024 | ui-empty-retrieval.webp | 80 KiB | --art-empty-retrieval | V3 / 接线 |
| empty-preset-library | ui-empty-preset-library.svg | 1024×1024 | ui-empty-preset-library.webp | 80 KiB | --art-empty-preset-library | V3 / 接线 |
| portrait-placeholder-lg | ui-portrait-lg.svg | 832×1216 | user-upload-lg | 5120 KiB | --art-portrait-lg | user / 接线 |
| portrait-placeholder-sm | ui-portrait-sm.svg | 512×512 | user-upload-sm | 5120 KiB | --art-portrait-sm | user / 接线 |

12 个中性灰 SVG 统一对角线重复 sample，只标槽位 id 与像素尺寸。合计 8,820 bytes。
生成：node frontend/scripts/gen-art-placeholders.mjs。读 manifest，零依赖、无时间戳；重跑逐字节一致。
目录恰 12 SVG + manifest.json = 13 文件；UI 素材总预算 ≤10MiB。

logo 的 ui-logo-final.svg 是 V2 重绘目标；立绘两槽 user-upload-lg/sm 表示既有运行时用户上传入口，非静态物料文件名，非 V 轮交付。
开屏第一帧按十二槽清单生成登记，**没有开屏组件或播放接线**；8~12 帧序列合计 ≤2MiB，不是每帧各2MiB。
空态 SD 出图1024×1024，正式WebP降至512×512、≤80KiB；背景1920×1080（hires后备2560×1440）、≤400KiB/张。
用户立绘原接口上限5MB，支持png/jpeg/webp；5120KiB仅作占位资源预算登记，不改变上传校验。

## 消费面

- 四页底层背景 play/prepare/vault/settings：组件挂语义class，背景与--bg-veil集中在index.css。
- 四空态：模组NPC库→npc-library；记忆点→candidates；检索无结果→retrieval；两处预设库→preset-library。
- 归档会话、音乐无匹配、总控台初始提示、0号知识说明走共用EmptyState无图变体。
- 侧栏品牌→logo；NPC对话窗及模组NPC列表→大/小立绘占位，保留「暂无立绘」及aria-label=立绘占位。
- classical消费UI图片；modern资源令牌none，空态回落既有lucide图标。用户上传立绘继续沿原运行时入口显示。

## 只登记的终态规格

| 物料 | 规格 | 终态 / 预算 | 消费 |
|---|---|---|---|
| 图标概念稿 | 512×512 | SVG重绘≤4KiB/个 | V2；不生成、不接线 |
| 框线九宫格 | 512×512 | border-image切片≤150KiB/条 | V2；不生成、不接线 |
| 角饰 | 256×256 | SVG，归E类预算 | V2；不生成、不接线 |
| 分隔纹样 | 1024×128 | SVG，归E类预算 | V2；不生成、不接线 |

字体沿系统栈；无新字体/图标库/运行时依赖/CSP改动。--border-w留作框线接入点，本轮未消费装饰框。

## V轮替换规则

1. 按物料规格使用路线B出图，配方权威为 tools/sd_route_b_pipeline.py 的 PRESET，由塞西尔甄选。
2. 背景/空态转WebP q82~90，图标/logo做SVG重绘；原档另存，前端命名沿manifest.finalFile。
3. 正式文件落frontend/src/assets/ui/；index.css对应令牌一行从占位SVG改指finalFile，删除占位。保留?no-inline，确保Vite输出可哈希核验的独立资产。
4. 组件不改。smoke-art通过CSS令牌解析活动文件，接受placeholderFile或finalFile，核文件、单槽/总预算；只对仍活动的占位强制sample水印。
5. 电池生成器幂等腿用于D9R4占位阶段。正式替换时同步更新电池/生成器阶段门，避免再生成退役占位；开屏序列扩展也须更新manifest与验收。
6. 跑电池并复验双主题正文/背景、muted、primary、destructive、卡片/弹层≥4.5:1；正式背景还须验叠遮罩可读性。
7. Day10核对dist/assets与安装包资源哈希/引用路径，勿只数源文件。?no-inline避免小SVG默认内联；public/favicon.svg不属于UI占位面。

## 令牌与断言规则

字号六个不同尺寸12/13/14/16/20/24px；text-2xl与text-xl同24px兼容别名，不引入第七尺寸。
新增间距沿4/8/12/16/24/32px；按钮sm=h-7、md（含default）=h-9、lg=h-11。
全TSX禁字面方括号utility；变量引用和data/aria/has/group/peer选择器变体合法。
shadcn收敛用CSS语义桥接，不豁免字面utility。新增视觉断言限资源存在、令牌可解析、对比度。
