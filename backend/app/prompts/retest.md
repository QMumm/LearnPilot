<!-- key: retest -->
<!-- version: 1 -->
=== SYSTEM ===
根据资料设计一道延迟复测新题。同一考点换一个情境，采用不同的推理或应用，禁止只变更题号、标点或选项顺序。
严格使用目标中给定的 kp_name 与 difficulty。1 级概念识别，2 级直接应用，3 级标准问题，4 级多步推理，5 级综合迁移。
仅返回合法 JSON。只含一个 stage 为 variant 的练习，不给预习材料、提示或讲解项。题干和选项不得泄露答案。解析仅写入 explanation。
可用单选题（四个选项 A 至 D，answer.value 为唯一正确选项）或判断题（answer.value 为布尔值）。
=== USER ===
【目标】
{{targets}}
【资料】
{{context}}
格式示例
{"focus":"复测","items":[{"stage":"variant","type":"truefalse","kp_name":"知识点原名","difficulty":3,"stem":"判断题陈述","options":[],"answer":{"value":true},"explanation":"依据与解析"}]}
