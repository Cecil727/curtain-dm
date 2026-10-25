# D9R4 断言与视觉层解耦报告

## 范围

全量检查既有十六件：health-poll(unit)、routes、backend-store、console-ui、presets、vault、prepare、candidates、npc、npc-chat、npc-window、npc-archive、audio、asr、mic、voice。
扫描className/class与h-/w-/size-/text-/grid-/overflow/rounded等依赖，逐条核对命中。
行为断言转data-testid/aria/role；新smoke-art视觉断言只涉及资源、令牌、对比度，另含主题持久化功能检查。

## 四条转换

| 文件 | 原断言 | 新语义锚点 | 数量 |
|---|---|---|---|
| smoke-audio.mjs | aside完整hidden/xl:flex class | play-module-panels + aria-label=模块面板扩展位 | 1→1 |
| smoke-npc-chat.mjs | 窗口容器要求h-dvh | main + NPC身份与立绘 + 向NPC提问 | 1→1 |
| smoke-npc-chat.mjs | h-32 shrink-0与消息overflow class | 立绘占位 + role=log / NPC对话消息 | 1→1 |
| smoke-prepare.mjs | 原文出处text-muted-foreground/text-xs | blockquote aria-label=记忆点原文出处 + sourceQuote | 1→1 |

原卡列三个类别；实际四个check，额外包含NPC容器h-dvh检查。正文/原文未因换皮删除。

## 数量对账

| 件 | D9R3 | D9R4 |
|---|---:|---:|
| health-poll | 8 | 8 |
| routes | 30 | 35 |
| backend-store | 24 | 24 |
| console-ui | 28 | 28 |
| presets | 48 | 48 |
| vault | 54 | 54 |
| prepare | 111 | 111 |
| candidates | 30 | 30 |
| npc | 74 | 74 |
| npc-chat | 75 | 75 |
| npc-window | 38 | 38 |
| npc-archive | 90 | 90 |
| audio | 44 | 44 |
| asr | 24 | 24 |
| mic | 44 | 44 |
| voice | 59 | 59 |
| 既有合计 | 781 | 786 |
| 新art | — | 147 |
| 十七件合计 | — | 933 |

routes+5：关于页懒加载三项循环检查、设置→关于/关于→知识库两个入口。
逐件断言数只增不减；最终电池数字记录于checklist。

## 遗留白名单及理由

无具体class/布局尺寸/像素值的行为断言遗留。保留以下功能契约：

- HashRouter/Suspense/AppShell装配：路由与生命周期基座，不约束视觉class。
- sourceQuote、来源声明、业务提示：产品内容契约。
- 400/4000字、55s、180s等：输入/生命周期边界，不是布局。
- role/aria/data-testid：稳定语义锚点。
- 新art的CSS变量、资源引用、主题选择器、色值解析：允许的资源/令牌/对比度面。

## r2裁定及门禁

监督方把profile-selector/card/slider/radio-group/module-upload-progress五件显式加入G4；
原两件扩面api-alert-dialog/api-management-section保留错误态统一用途。
电池扫描全src/**/*.tsx的xxx-[字面量]，含top/grid/transition及字面自定义属性。
var()/--引用、data/aria/has/group/peer变体前缀豁免；内置正负样本防漏族。
卡片间距/过渡桥接到index.css，组件不残留字面utility。

## 验证入口

仓库根：backend/.venv/Scripts/python.exe .cache/l1_battery_d9r4.py --basetemp backend/.pytest-tmp-d9r4-l1
固定十七件933，含任意值门、生成器幂等、红线/白名单。实际结果见docs/test-checklist.md的D9R4节。
