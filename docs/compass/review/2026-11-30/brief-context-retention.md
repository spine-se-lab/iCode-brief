# Brief 未写入宿主历史，后续请求不再携带

2026-11-30，检查版本 `fa418aa9`。当前行为已确认；本文记录问题和修复建议，尚未修改实现。

## 问题与原因

自动交付的 Brief 应进入会话历史，后续模型请求才能继续使用它，直到宿主正常压缩或移除这段历史。当前实现只把 Brief 加入本次请求的临时消息列表：

```python
context.messages = [
    *context.messages,
    Message("user", [brief["text"]]),
]
```

这段代码新建列表，赋给当前调用的 `ChatContext.messages`，没有写入宿主持有的会话历史。见 [delivery.py](../../../../src/compass/adapters/icode/delivery.py)。

以本地历史模式为例：

```text
持久会话历史：          [用户问题]

第一次实际发送：        [用户问题, Brief A]
模型返回并调用工具后，
持久会话历史：          [用户问题, 模型工具调用, 工具结果]

第二次实际发送：        [用户问题, 模型工具调用, 工具结果]
                       ↑ 没有 Brief A
```

同时，Brief A 已被标记为交付过。没有新版本时，delivery 不再附加它。因此，Compass 自己仍保存 A，主模型第一次请求也看过 A，但后续请求不再拥有这份 Brief 的原文。前次回复可能反映部分内容，不等于完整保留了 Brief。

**“不再重复插入同一个 Brief”与“历史中仍保留已经插入的 Brief”本来可以同时成立。当前实现只做了前者，没有做后者。**

R5 使用宿主 `InjectionMiddleware.queue()`，消费后的消息进入运行历史并被持久化，因而能随历史继续发送。新版直接改请求副本，改变了这一语义。这里的问题是宿主历史缺少 Brief，不是 Compass 的持久化记录丢失。

## 影响与验证

例如，Brief A 提醒“空列表行为尚未验证”。主模型随后读了一个文件，这次操作未达到维护条件，没有新 Brief。下一次决定修改还是测试时，请求中已经没有 A，尽管其中的待复核项仍未解决。

这个现象能证明提醒原文未持续进入上下文，不能直接推断任务必然失败。供应商保存会话的模式还可能保留先前输入，但不能依靠这一点替代宿主自己的历史记录。

现有 [集成测试](../../../../tests/integration/compass/test_unified_delivery.py) 明确验证了当前行为：

| 检查项 | 结果 |
|---|---|
| 首次交付的请求是否包含 Brief | 是 |
| 紧接着、没有新 Brief 的请求是否仍包含上一份 Brief | 否 |
| 宿主持有的会话历史是否包含该 Brief | 否 |

2026-11-30 执行以下测试，结果为 **8 passed in 4.66s**：

```bash
uv run pytest tests/integration/compass/test_unified_delivery.py::test_native_surfaces_deliver_full_automatic_brief_before_next_request -n0 -q
```

测试使用模拟模型与真实宿主装配，覆盖 TUI／CLI、流式／非流式及 `stored` 参数组合。通过意味着确认当前行为，不意味着该问题已经修复；本文未附原始日志。

# 修复建议：接入宿主已有的历史注入路径。
