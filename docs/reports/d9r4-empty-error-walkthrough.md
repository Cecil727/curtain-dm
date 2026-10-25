# D9R4 空态、错误态与红告警走查

## 方法与边界

遵守server禁令：页面源码/异步catch审阅、十七件纯计算smoke（含真实voice控制器依赖注入执行）、tsc与lint。
不启动WebView/浏览器服务、不接真麦克风、不读Key/LLM。结论覆盖已列静态/模拟路径；生产权限、真实音频、实机白屏观察留Day10/L3。
components/pages无裸console.error；检查既有组件/store的catch/finally，错误落UI，清理失败不新增未捕获Promise出口。

## 十一处「暂无」归并

| 位置 | 内容 | 结果 |
|---|---|---|
| audio-panel | 库内暂无匹配曲目 | EmptyState无图，不强配知识检索插画 |
| npc-archive-panel | 暂无归档会话 | EmptyState无图 |
| npc-chat-panel | 暂无立绘 | 大占位令牌，保留文案与aria-label=立绘占位 |
| npc-chat-panel | 暂无记忆点 | candidates |
| candidate-parse-section | 此角色暂无记忆点 | candidates |
| candidate-parse-section | 暂无成功生成角色 | candidates与重生提示 |
| candidate-parse-section | 暂无定稿记忆点 | candidates；0号全库说明无图 |
| module-npc-section | 暂无立绘 | 小占位令牌，原文案/aria |
| preset-library-section | 本组暂无人物 | preset-library |
| preset-npc-section | 本组暂无人物+导入提示 | preset-library+hint |
| retrieval-section | 暂无结果 | empty→retrieval；notice前置提示无图 |

另接模组NPC库到npc-library，总控台初始提示共用无图。modern关闭UI占位图片、空态回落既有lucide图标。
加载/错误条件沿原业务状态，未改hook/store/API/契约。

## D9R3语音十一项

| 项 | 检查路径 | 结果 |
|---|---|---|
| 不支持录音 | supportedMime空 | 打字提示alert，不获取锁 |
| 等待/拒绝权限 | acquiring/getUserMedia | 等待status，拒绝alert，失败释放 |
| 无设备/系统占用 | getUserMedia错误 | 设备错误alert，可打字 |
| 被其他窗口接管 | holder/revision | 原窗停轨、不投迟到结果、alert |
| 状态请求断开 | verify catch | 停轨，无法确认状态alert |
| 后端重启 | revision=0 | 重新开启提示alert |
| ASR缺失/422/500 | transcribe catch | 脱敏错误alert并释放 |
| 空文本 | text.trim空 | 未识别文字alert，不发送 |
| 超大/超时 | 7,500,000字节、180s请求、55s停止 | 过大/失败alert，55s正常自动停止status |
| 释放失败 | release.catch | 提示alert，可继续打字 |
| 取消/再次开启 | close/targetSettled | 卸载不串台、等待旧清理、busy防重入 |

两处testid/aria保留；UI按原message分类alert+text-destructive，录音强调沿destructive但role仍status。
Button variant/size及普通text-muted-foreground沿用，共享hook零视觉代码、零修改。
voice59、console-ui28、npc-chat75覆盖权限/设备/状态/重启/HTTP/抢占/取消/释放及输入发送边界，不替代生产实机。

## 全局走查

| 面 | 加载/空态/错误 | 结果 |
|---|---|---|
| 开团 | health门控、初始提示、会话、音频 | 错误alert/destructive；正常说明保留 |
| 备团 | 无档案、文件、上传/候选/记忆点/装配、NPC/预设 | 文件/预设错误补alert，角色失败补destructive，投喂失败清单补alert |
| 仓库 | corpus、导入、API保存/测试、检索 | 测试失败alert，成功status；检索错误可读 |
| 设置 | health/config读写失败 | 既有alert/重试；本地主题独立于后端门控 |
| NPC窗口 | 立绘、记忆点校验/增删、聊天/SSE/语音 | 原文案/清理保留，校验补alert |
| 归档/档案弹层 | 读写/任务/档案错误 | 既有alert；删除确认是操作提示 |
| 关于页 | 静态版本/声明/链接 | 零后端，后端未就绪可访问 |
| 404 | 路由兜底 | 沿既有页，无新请求 |

F-01-4：console store两处「API配置不可用，请前往仓库管理页面检查」逐字保留。
ApiAlertDialog沿ModalShell danger弹窗，内容补role=alert并沿destructive；不回退全局配置。
NPC独立对话错误沿既有UI显示，本轮不新增业务告警规则。

## 对比度与待验

smoke-art解析sRGB令牌，WCAG线性相对亮度计算15对/主题：正文、卡片、弹层、muted、primary/secondary/accent、sidebar、destructive。
正文/背景：classical10.255:1，modern15.457:1；抽样最小classical5.152:1、modern4.569:1。
方向蓝#0071E3对#F5F5F7为4.313:1，工程兜底邻近调暗#006DDC后4.569:1；非审美终值。
V轮还须验正式背景叠遮罩及hover/focus/disabled/半透明组合，计算抽样不等于全部实机可读性验收。

已列静态/模拟路径无裸报错出口；改动集中UI语义与令牌。build若EPERM，L1须用新构建dist再跑静态LIVE，禁旧dist充证。
Day10：WebView2生产权限、真Opus/webm；L3：总控台编辑手发/NPC一次直发/双向抢占/在飞切窗/拔设备/55s/后台节流/关窗无残留。
