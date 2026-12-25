---
name: cot-translator
description: 用户希望查看当前或指定对话的思维链、离线中文翻译或中英对照，或要求打开、聚焦思维链翻译侧边栏时使用。
---

调用一次 `open_cot_translator` 打开或聚焦右侧的离线思维链翻译面板。
每次调用都必须传入 `conversation_id`，值取自当前 Antigravity 对话的 `<user_information>` 中的 `Conversation ID`，将面板锁定到当前对话。只有用户明确要求打开另一个对话 ID 时，才改用用户指定的 ID。
用户指定显示方式时传入 `mode`，中英对照用 `bilingual`，纯中文用 `zh`，纯英文用 `en`。
由面板在本机读取日志并展示译文。打开后简短确认即可。
