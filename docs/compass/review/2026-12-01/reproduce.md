# 2026-12-01 审查复现材料

问题与原因见 [审查问题记录](README.md)。本目录包含可重复执行的代码和实际数据，不包含实现修复。

- [scripts/reproduce.py](scripts/reproduce.py)：两个固定回复的离线案例。
- [evidence/results.json](evidence/results.json)：2026-12-01 在 `9c47909c1b8e810e7d2ae691f4dfc0add452a090`、Python 3.14.10 上生成的完整输入／结果。

## 执行

需要完整 iCode-brief checkout 及其 `uv` 开发环境，包括 `pytest`、`tests/integration/compass` 测试设施。没有安装环境时先按仓库说明执行 `uv sync --locked`。从仓库根目录运行：

```bash
uv run python docs/compass/review/2026-12-01/scripts/reproduce.py --output /tmp/compass-review-20261201.json
```

使用新的输出路径，保留随附的历史结果。脚本会记录实际 HEAD 和 Python 版本；省略 `--output` 时将 JSON 输出到标准输出。退出码 0 表示两项缺陷均复现；1 表示至少一项行为已不同，需要检查实际结果，不能仅凭退出码宣布修复。

## 数据字段

| JSON 路径 | 内容 |
|---|---|
| `question_sequence.initial_claim_state` | 初始 C-001/R1 比较记录 |
| `question_sequence.evidence` | 固定证据与序号 |
| `question_sequence.rounds` | 两轮维护的固定模型回复、实际请求及调用次数 |
| `question_sequence.actual` | 问题创建／存储序号、review 前后及最终比较记录 |
| `partial_delivery.input` | 用户输入、主模型步骤、合成文件内容及维护模型请求／回复 |
| `partial_delivery.actual` | 工具返回、更新前 Brief、后续请求全部 Brief、新增 Brief、Claims 与拒绝记录 |
| 两个案例的 `expected` / `defect_reproduced` | 期望行为与缺陷是否复现 |

第一项运行真实维护、候选选择、提交及 review；模型、证据读取和事件出口使用替身。第二项运行真实宿主装配、工具、Gate、交付及历史链，主模型与维护模型使用固定回复，读文件工具返回合成文本。全局 hooks 和 Compass 配置被隔离到测试环境，不改日常 session，也不调用付费模型。

本次输出：

```text
question_sequence: defect_reproduced=True
partial_delivery: defect_reproduced=True
```

随附 JSON 是本次实际生成的数据；复现代码已通过 Ruff 检查和格式检查。此前审查运行的 244 项测试不作为本目录附带日志，不能将本目录描述为完整测试套件证据包。
