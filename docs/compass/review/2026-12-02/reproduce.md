# 2026-12-02 审查复现材料

问题、根因和修复建议见 [审查记录](README.md)。本目录提供可重复执行的离线复现和实际运行数据，不包含实现修复。

- [scripts/reproduce.py](scripts/reproduce.py)：两个缺陷案例与两个对照，使用真实宿主执行链。
- [evidence/results.json](evidence/results.json)：在 `1187427ef8a8d178d4884124ee2236f496c11257` 上实际生成的数据，包含运行时间和 Python 版本。

## 执行

需要完整 iCode-brief 源码及其 `uv` 开发环境，包括 `pytest` 和 `tests/integration/compass` 测试设施；仅复制脚本或安装产品 wheel 不足以运行。若尚未准备环境，按仓库说明执行 `uv sync --locked`。从仓库根目录运行：

```bash
uv run python docs/compass/review/2026-12-02/scripts/reproduce.py --output /tmp/compass-review-20261202.json
```

约需 25 秒，其中两次锁竞争案例各使用真实的 11 秒等待。省略 `--output` 时完整 JSON 输出到标准输出。建议使用新的输出路径，保留随附的历史证据。

退出码 0 表示两个缺陷均复现、两个对照均未出现对应缺陷；退出码 1 表示行为已不同，需要检查 JSON，不代表修复必然正确。执行异常会输出堆栈，不会冒充一次成功复现。

## 四个案例

| 数据键（位于 `cases` 下） | 场景 | 本次 `defect_reproduced` |
|---|---|---|
| `suffix_tool` | 工具交付后追加普通 Hook 上下文 | `true` |
| `suffix_control_no_extra_context` | 相同工具调用，不追加 Hook 上下文 | `false` |
| `lock_tool` | 工具模式，并行需求提取与网页读取，提取耗时 11 秒 | `true` |
| `lock_control_injection` | 相同并行调用与延迟，改用独立消息注入 | `false` |

复现输出的数据字段：

| 每个案例内的字段 | 内容 |
|---|---|
| `input` | 用户输入、交付模式、主模型步骤、工具参数、合成工具原文和 Hook 补充文本 |
| `maintenance_calls` | 辅助模型完整请求、响应 schema、固定回复及模拟延迟 |
| `requests` | 各次主模型请求中的完整工具结果、独立 Brief 和当时交付状态 |
| `persisted_history_tool_results` | 运行结束后宿主保存的历史状态中的工具消息 |
| `delivery_state_after_run` | 结束后 Brief 最新版本和确认序号等交付状态 |
| `actual` / `expected` / `defect_reproduced` | 可直接核对的检查结果、期望行为和复现判定 |

请求证据保留完整工具结果与 Brief，不是完整 provider HTTP 报文。JSON 不包含整份 session 目录或真实任务数据，也不作为可在 TUI 恢复的会话包。

## 隔离与验证边界

脚本为每个案例创建临时工作目录与会话存储，结束后清理。Compass 配置指向临时目录，用户全局外部 Hooks 被屏蔽。主模型、辅助模型与网页工具均使用模拟响应；网页地址只作为工具参数记录，不发起访问。并发工具调度、锁等待、Hook 超时与请求交付使用真实代码。

第一个案例在宿主外部 Hook 决策边界返回 `HookDecision(extra_context=[...])`，后续拼接与交付确认均真实执行。第二个案例用事件保证网页结果在需求提取持锁期间返回，避免依赖偶然调度顺序；没有缩短宿主默认 10 秒超时。

随附数据来自本目录脚本的实际执行。此前审查的 101 项测试结果未附完整日志，不应将本目录称为完整测试套件证据包。
