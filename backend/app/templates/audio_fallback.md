# 次级曲名推荐

本地曲库检索结果中的双通道命中数不足。按以下音乐需求推荐曲目名与 B 站搜索关键词：
{request}

最多推荐五条。每条给出具体曲目 name 与适合检索的 keywords 字符串。
仅推荐，不联网，不验证免费状态或链接活性，不承诺能找到、可播放或免费。
推荐结果会标注「次级｜可能非免费｜未验证」，由程序拼接搜索页 URL。
只输出严格 JSON 对象，恰有 items 数组；每项恰有 name 与 keywords 两个非空字符串键。
不输出 URL、Markdown 或额外说明。没有可靠推荐时返回 {"items":[]}。
示例：{"items":[{"name":"Take Five","keywords":"Dave Brubeck Take Five"}]}
