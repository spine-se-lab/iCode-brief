# [P2] 部分维护成功时，交付状态报告错误

合法操作提交、非法操作留下待修复记录时，维护结果是 `partial_delta`。Gate 会正常发布更新后的 Brief，但 [tools.py](../../../../src/compass/adapters/icode/tools.py) 把所有非空的 `maintenance_error` 都当成 `delivery: not_queued`。

实际通过原生宿主、配合模拟维护模型和主模型响应，得到以下结果：

| 检查项 | 结果 |
|---|---|
| 合法维护操作是否提交 | 是，`outcome: updated` |
| 是否保留局部失败标记 | 是，`maintenance_error: partial_delta` |
| 工具告诉主模型的交付状态 | `not_queued` |
| 同一次后续模型请求是否实际包含 Brief | 是，包含 1 份 |

**应该按照实际待交付状态报告交付情况，不能把维护不完整等同于没有交付。** 当前问题是工具返回的状态与实际行为矛盾，并非这条路径没有交付 Brief。主模型会同时收到“未排队”的工具结果和已经交付的 Brief。

## 为什么会发生

一次维护可以包含多项操作。合法部分已经提交，非法部分被隔离并保留待修复状态，因此返回 `outcome: updated` 和 `maintenance_error: partial_delta` 是合理的。这也是 [2026-11-30 更新说明](../../UPDATE_20261130.md) 中部分成功处理的背景。

[Gate 的维护结果处理](../../../../src/compass/gate/controller.py) 在 `maintenance_error` 为空或为 `partial_delta` 时调用 `queue_brief(session)`，发布已提交部分对应的新 Brief。

但工具已经根据 `runtime.gate.pending_brief()` 算出交付状态后，又用下面的表达式覆盖了它：

```python
{"delivery": "not_queued" if outcome.get("maintenance_error") else delivery}
```

`partial_delta` 是非空字符串，所以实际已经排队的 Brief 被报告成 `not_queued`。

## 修复目标与验收

修复属于 Compass 的 iCode adapter：交付状态应反映实际排队、交付状态；局部维护失败仍通过 `maintenance_error` 如实保留。

复用“一项合法维护操作、一项非法维护操作”的场景，保留真实 Gate、工具返回和 delivery middleware 路径，验证：

- 合法操作提交，非法操作仍留下局部失败记录。
- 工具结果保留 `maintenance_error: partial_delta`，但对已排队的新 Brief 报告 `delivery: before_next_model_request`。
- 后续主模型请求实际包含且只包含一份对应 Brief。

## 记录与验证依据

2026-11-30，检查版本 `fa418aa9`；已复现，待修复，本次仅记录。

离线探针使用现有原生宿主测试设施、`test_partial_maintenance.py` 的 `PartialProbe` 和 `test_unified_delivery.py` 的请求检查函数。它运行真实宿主调用链，只用模型替身提供响应，未调用付费模型。工具返回为 `{"outcome": "updated", "maintenance_error": "partial_delta", "delivery": "not_queued"}`，同一次后续模型请求中检查到 1 份 Brief。本记录未附原始探针脚本或日志。
