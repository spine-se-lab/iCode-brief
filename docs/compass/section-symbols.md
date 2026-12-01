# Brief 符号与分节说明（0038）

2026-11-30。只修改原生 Compass；未安装、未提交、未推送，没有重跑解题模型。

## 显示规则

- Requirements / Constraints 行恢复 `!`、`?`，移除 claimed、no-evidence、support-unconfirmed、code-read 等行内覆盖文字。
- `!` 表示未记录强支持；`?` 表示有限支持；无符号表示当前仓库原有测试提供支持。这些标记不代表完成或失败。
- 首个 Requirements（没有需求则为 Constraints）节开头解释共享符号，并说明行末圆括号中的 C-ID 是相关 Claim，不一定证明完成。
- Claims 节开头解释记录含义、实际出现的 grounding 类型、E-ID 关联和 inspect 查询方式。全局开头只保留 R/K/C/E 名称说明。
- 完整和压缩 Brief 使用相同规则。保留 15000 字符默认预算、最多十条 Claim、原始历史和覆盖计算。
- 旧交付缓存按格式版本重新渲染；不增加模型调用。历史 Brief 原文不重写。

## 验证

原生 Compass 全套 710 项通过；修改文件 Ruff 检查通过；增量补丁应用检查通过。测试在隔离源码副本、Python 3.14.0 中运行，未修改安装环境。沙箱内 macOS 原生接口曾崩溃，最终完整结果来自获准的沙箱外离线运行。

[实际渲染示例](section-symbols-example.txt) 使用合成分页记录展示格式，不代表真实解题结果。验证记录见 [JSON](section-symbols-verification.json)。
