# Compass 2026-12-01 审查：核验问题时序与交付状态

本次记录两个需要修复的问题：新提出的核验问题应保留自己的创建时序，不能被更早的证据当作“后续证据”关闭；维护部分成功时，工具报告的交付状态应与实际交付一致。

核查版本：`9c47909c1b8e810e7d2ae691f4dfc0add452a090`，相对 `fa418aa9` 审查。第一个是本次新增功能的问题，第二个是此前问题在新版本中的复现。两项均未修复，本文件不包含实现变更。

随附材料：[复现说明](reproduce.md)、[复现代码](scripts/reproduce.py)、[实际输入与输出数据](evidence/results.json)。使用固定的离线模型回复，没有调用付费模型。

## [P2] 后续提出的核验问题继承旧时间，可能被更早的证据关闭

### 场景与实际结果

当前功能允许比较模型针对需求和 Claim 提出具体核验问题，并要求后续成功证据支持其关闭。设计依据见 [具体核验问题与历史失败分离](../../specific-review-questions.md)。

复现使用“配置应继承未指定的值”这一需求：

1. C-001 与 R1 在 E-001 时已有比较记录，但尚未提出具体核验问题。
2. C-001 已关联旧的成功测试 E-003。
3. 补充 E-005 后，比较模型首次提出：“只设置一个局部字段时，公开 loader 是否继承其余未指定字段？”
4. 再补充 E-006 后，比较模型尝试引用旧 E-003 的输出关闭该问题。

| 检查项 | 实际结果 |
|---|---|
| 新问题实际提出时的证据序号 | 5 |
| 合并后保存的比较序号 | 1 |
| 尝试关闭问题的证据序号 | 3 |
| 关闭前问题是否在待复核列表 | 是 |
| 引用 E-003 后问题是否仍在待复核列表 | 否，已消失 |

E-003 早于该问题实际提出的 E-005，却因程序使用旧时间而满足了“后续证据”的条件。这里验证的是时间保护失效，不要求程序自行证明测试与问题在语义上完全等价，也不是声称这段模拟测试真的执行过。

### 原因

[claims/store.py](../../../../src/compass/claims/store.py) 第 1007–1016 行合并同一需求、同一 Claim 的比较记录时，同时做了两件事：

```python
checked_sequence=previous.checked_sequence,
questions=tuple(dict.fromkeys((*previous.questions, *check.questions))),
```

新问题加入了旧记录，却没有独立的创建序号。[session.py](../../../../src/compass/session.py) 第 415 行随后用 `answered.get(key, 0) > check.checked_sequence` 判断是否已解决；于是本例变成 `3 > 1`，而没有按实际提出问题的序号 5 判断。

复现两轮均经过真实 `_maintain_batch()`、augment 提交、候选选择、比较解析和存储，再调用真实 `review_checks()` 检查结果。模型回复、证据读取器和事件接收器使用离线替身；没有替换候选选择函数。

### 修复建议与验收

由 Compass 维护和持久化模块保留每个具体问题的创建时序，关闭判断使用该问题自己的序号。不能直接刷新整条比较记录的 `checked_sequence`，否则会改变同一记录中其他历史问题的时序。

本例中 E-003 不应关闭 E-005 才提出的问题；后续符合引用和时序约束的证据仍应能关闭它，保存恢复后判断应保持一致。

## [P2] 部分维护成功，仍错误报告 `not_queued`

### 场景与实际结果

同一维护批次中，合法 Claim 新增操作成功，非法需求关联留下 `partial_delta`。Gate 已保存并安排交付包含合法结果的新 Brief，但 `update_compass_brief()` 工具返回“未排队”。

本次原生宿主复现的主模型步骤是：更新需求 → 读取合成文件 → 更新 Brief → 返回完成文本。维护模型新增一个关联真实记录 E-ID 的 Claim，同时返回引用不存在的 C-999 的需求关联。

| 检查项 | 实际结果 |
|---|---|
| 合法维护操作是否提交 | 是，`outcome: updated`，新 Claim 存在 |
| 是否保留局部失败标记 | 是，`maintenance_error: partial_delta` |
| 工具告诉主模型的交付状态 | `not_queued` |
| 同一次后续请求是否实际包含新 Brief | 是，新增 1 份，包含合法新增 Claim |
| 该请求中的 Brief 总数 | 2 份：旧版历史 1 份，本次新版 1 份 |

实际工具返回的关键字段：

```json
{"outcome": "updated", "maintenance_error": "partial_delta", "delivery": "not_queued"}
```

请求中的两份 Brief 是两个不同版本，不是本次发现的重复交付缺陷。复现代码比较了更新前后的请求内容，确认新增版本为 1 份，且包含 `New independent observation`。

### 原因

[gate/controller.py](../../../../src/compass/gate/controller.py) 允许 `partial_delta` 的已提交结果进入交付队列；但 [tools.py](../../../../src/compass/adapters/icode/tools.py) 第 120 行将所有非空维护错误都映射成 `not_queued`：

```python
{"delivery": "not_queued" if outcome.get("maintenance_error") else delivery}
```

因此，问题是状态报告错误，不是新 Brief 没有交付。此前版本的记录见 [部分维护成功时，交付状态报告错误](../2026-11-30/partial-delivery.md)。

### 修复建议与验收

由 Compass 的 iCode adapter 按实际待交付状态报告 `delivery`，独立保留维护结果中的 `partial_delta`。本例在工具返回时应报告 `before_next_model_request`，下一次实际请求应包含一份对应的新 Brief；无效操作的待修复记录仍应保留。

## 复现入口与证据范围

在本仓库根目录使用现有开发环境运行：

```bash
uv run python docs/compass/review/2026-12-01/scripts/reproduce.py --output /tmp/compass-review-20261201.json
```

本次实际运行环境为 Python **3.14.10**，两个案例均输出 `defect_reproduced=True`。脚本退出码 0 表示两项缺陷按预期复现，不表示实现正确；修复后应检查输出并将相应行为转为正常回归断言。

附件包含固定初始状态、E-001/E-003/E-005/E-006 数据、模拟模型回复、实际维护请求、review 前后结果、工具返回和实际请求中的 Brief 正文。宿主案例使用临时会话、模拟模型及合成读文件工具，并屏蔽用户全局 hooks。未包含真实任务数据、外部模型效果验证或完整会话目录；复制交接时需要一并带上同目录的复现代码和数据，并在完整源码仓库中运行。
