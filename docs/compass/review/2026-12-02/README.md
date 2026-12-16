# Compass 2026-12-02 审查：工具交付的确认与超时

工具交付应在完整 Brief 进入主模型请求后确认送达，避免重复追加；附加交付失败或维护忙碌时，也应保留已经成功完成的原工具结果。

核查版本：`1187427ef8a8d178d4884124ee2236f496c11257`，相对 `94814a9f` 审查。本次确认两个 P2 问题，均涉及新增的 `delivery_mode="tool"` 路径。以下记录已复现的行为和修复建议，不包含实现修复。

随附材料：[复现说明](reproduce.md)、[复现代码](scripts/reproduce.py)、[实际输入与输出数据](evidence/results.json)。两个缺陷案例及各自对照均经过原生宿主执行；主模型和辅助模型使用固定回复，没有付费调用。

## 背景与责任边界

[可切换的 Brief 交付设计](../../switchable-delivery.md) 规定：`injection` 将 Brief 作为独立消息写入历史，`tool` 将其追加到工具结果；两种模式均以实际请求包含完整 Brief 为交付确认依据，没有新版本时不应追加副本。

工具模式的执行顺序是：Compass 采集原结果 → 检查并执行维护 → 追加待交付 Brief → 宿主处理后续工具 Hook → 主模型请求 → 确认交付。宿主允许后续 Hook 补充上下文，也会对每个扩展工具 Hook 单独计时。相关协议见 [扩展 API](../../../../src/chrys/extensions.py) 和 [宿主扩展 Hook 执行器](../../../../src/chrys/service/agent_middleware/events/extension_hooks.py)。

这两个问题均应由 Compass 的 iCode adapter 修复：交付确认适配宿主的最终消息结构，交付等待适配宿主的超时规则，不要求宿主放弃追加上下文或隐藏失败 Hook 结果的既有行为。

## [P2] 宿主 Hook 追加上下文后，完整 Brief 无法被确认交付

### 场景与实际结果

主模型依次调用 `update_compass_requirements`、`read_file`，然后结束。宿主工具 Hook 每次追加普通说明 `ordinary hook note`。发送给主模型的工具结果结构是：

```text
原始工具结果

完整 Brief

ordinary hook note
```

没有截断，也没有删除或替换 Brief，但 Compass 仍认为未交付，下一次工具返回再次追加同一版本。

| 检查项 | 追加 Hook 说明 | 对照：不追加说明 |
|---|---|---|
| 首次工具后的请求是否包含完整 sequence-1 Brief | 是 | 是 |
| 完整 Brief 是否被确认送达 | 否，`requested_sequence=0` | 是，`requested_sequence=1` |
| 最后一次请求中同一版本的份数 | 2 份 | 1 份 |
| 保存后的宿主历史中同一版本的份数 | 2 份 | 1 份 |

重复文本随工具消息留在历史中，后续继续占用上下文。这里的两份是同一版本，不是维护后产生两个不同版本。结束后的维护可能再生成 sequence-2，数据中会保留该状态；它不改变上述 sequence-1 重复交付的判断。

### 原因

[delivery.py](../../../../src/compass/adapters/icode/delivery.py) 第 78–83 行的 `_contains()` 用下面的条件确认工具结果交付：

```python
str(content.result).endswith("\n\n" + text)
```

该条件要求完整 Brief 必须位于工具结果末尾。实际宿主先运行扩展 `after_tool`，再运行外部工具 Hook；[hook_dispatch.py](../../../../src/chrys/service/agent_middleware/events/hook_dispatch.py) 的 `finish_result_hooks()` 合并 `before_tool_call` 与 `after_tool_call` 的 `extra_context`，追加到已有结果之后。这是宿主支持的正常处理路径。

完整内容已经进入请求，但末尾匹配失败，因此待交付状态未清除；请求结束后允许重试，下个工具结果又携带同一 Brief。

### 修复建议与验收

由 adapter 确认实际请求中完整 Brief 块的存在，允许其后存在其他上下文，同时继续拒绝缺失或截断的 Brief。

本例应只保留一份 sequence-1 Brief，并确认 `requested_sequence=1`；追加的 Hook 文本和原始工具结果应保持完整。缺失或截断内容仍须保留待交付状态，不能为了消除重复而提前确认。

## [P2] 并行维护占用锁时，交付 Hook 超时导致宿主隐藏原工具结果

### 场景与实际结果

主模型在同一响应中并行调用 `update_compass_requirements` 与 `web_fetch`。需求提取持有 `gate.lock` 等待辅助模型，模拟耗时 11 秒；网页工具在提取开始后立即正常返回 `Important original web result`。此时尚未生成 Brief。

| 检查项 | `tool` 模式 | `injection` 对照 |
|---|---|---|
| 需求提取模拟耗时 | 11 秒 | 11 秒 |
| 网页工具是否正常完成 | 是 | 是 |
| 新增交付 Hook 是否超时 | 是，10 秒 | 否 |
| 主模型是否收到原始网页结果 | 否 | 是 |

`tool` 模式下实际发送给主模型的是：

```text
[Extension compass's after_tool hook make_tool_extension.<locals>.deliver_after_execution failed (it took longer than 10 seconds), so iCode withheld this result.]
```

网页工具本身没有失败，需求提取也正常完成，但附加 Brief 的等待导致无关工具结果被隐藏。普通辅助模型延迟就可以触发，不依赖磁盘满、网络故障等异常条件。

### 原因

[tools.py](../../../../src/compass/adapters/icode/tools.py) 第 182 行新增的 `deliver_after_execution` 使用 `@tools.after_tool`，未指定超时，因此采用宿主默认的 10 秒。

[delivery.py](../../../../src/compass/adapters/icode/delivery.py) 第 71 行无条件等待 `gate.lock`，包括没有待交付 Brief 的情况。需求提取和维护会持有同一把锁等待辅助模型。网页工具不进入前一个自动维护 Hook 的证据种类分支，却仍会进入新增交付 Hook，因而可能在这里等待超时。

Hook 内的 `except Exception` 不能拦住宿主超时触发的 `CancelledError`。取消在宿主外层的 `asyncio.timeout` 退出时才转换成超时异常；宿主随后按既有规则把原结果替换为 withheld 提示。前一个维护 Hook 的 240 秒内部超时保护不覆盖这个新增交付 Hook。

### 修复建议与验收

由 adapter 在维护忙碌时安全延后交付，或采用早于宿主截止时间的内部受控等待；未交付 Brief 继续保留，原始工具结果正常返回。不要通过吞掉用户取消解决宿主超时。

本例在 `tool` 模式下应与对照一样保留 `Important original web result`，不能出现 withheld 提示；维护完成后的 Brief 仍应在后续适合机会交付，并按实际请求确认送达。

## 证据范围

随附 JSON 保存四个案例的固定输入、辅助模型请求与回复、各次主模型请求中的完整工具结果、Brief、交付状态及运行结束后的宿主历史工具消息。完整运行方式及字段说明见 [复现说明](reproduce.md)。

原生宿主、Gate、锁、交付 Hook、10 秒超时、消息处理和历史保存均使用真实实现。第一个案例仅在外部 Hook 返回决策处提供固定 `extra_context`，未执行外部 Hook 子进程；第二个案例的网页响应和 11 秒模型延迟是可控模拟，没有网络访问。它们证明适配层行为，不是模型效果评测。
