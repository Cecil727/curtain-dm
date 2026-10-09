你正在为模组《{module_name}》装配 NPC 人物卡。
候选姓名：{character_name}
人格摘要：{character_summary}
定稿记忆点（只能知道已授予的知识，可为空）：
{memory_points}

模组正文（仅用于理解人物设定，不得让人物获知未授予的秘密）：
{module_text}

只输出一个 JSON 代码块，内容是 chara_card_v2 的 data 对象。
name 必须使用候选姓名，description 必须为非空字符串，描述人物外貌、背景与身份。
其余常用字段使用 snake_case：personality/scenario/first_mes/mes_example/creator_notes/
system_prompt/post_history_instructions/creator/character_version 可为空字符串；
alternate_greetings/tags 可为空数组。保持人物在模组中的设定和知识边界，不输出推理过程。
