# 0044 · 维护请求缓存前缀

只修改原生 Compass 的维护请求，不修改 iCode、交付方式、Brief 展示、维护触发或模型配置。没有部署到本机正在使用的 iCode，也没有更新 95/96 的运行批次。

## 调整

1. system 保留固定规则与固定响应 Schema。每轮的 `allowed_evidence_refs`、必须评估的 R/K 和比较配对数量不再写进 Schema。
2. 用户输入以 Goal/Requirements/Constraints 开头，随后是当前 Claims、覆盖关系及冲突上下文。
3. 新证据、公开回复、阶段状态、待修复操作、必须评估的 ID、阶段/恢复指令放在后面。事实变化仍如实更新；不冻结账本或删除内容来增加缓存。
4. 需求比较也使用固定 Schema，当前配对数量通过输入末尾的 `max_checks` 提供。原有配对、原文引文和新证据时间校验继续执行。

## 校验边界

`ClaimStore.commit` 仍独立检查 new_claims、augment、deactivate 的每个引用：必须属于实际提供的 evidence_delta 或 retrieved_evidence。账本里存在但本轮未提供的 E-ID 仍被拒绝，伪造 ID 也被拒绝。缺少当前 R/K 的评估仍记为未完成，合法操作仍按现有局部提交规则保存。没有改校验器。

动态 Schema 原先只作为模型提示文本发送；这次移除的是重复的逐轮 ID 枚举与计数提示，约束内容仍在请求里，机械校验未移除。模型是否会产生更多/更少非法引用需要未来在线试验确认。

## 验证口径

本地 Python 3.14 隔离宿主运行原生 Compass 全量测试。新增回归覆盖真实 SelectedModel 请求的 system 稳定性、阶段折叠/恢复/评估指令保留、比较 Schema、三类操作的非法引用、合法检索引用和缺失评估。旧测试替身只改恢复指令的识别位置。

原日志回放使用已结束的 Bandit、Prometheus 89 条维护/比较请求。53 条 Claim 维护通过实际生产 `_call_model` 重建，逐字段断言原输入不变；36 条比较请求按同一固定 Schema 序列化。共同前缀按字符计算，排除消息角色 framing。没有在线调用，不把该数值当作 provider 缓存 token、命中率或费用节省。

细节见本目录 `review/native0044-cache-prefix-20261202/`，最终测试记录见本文件旁的 `maintenance-cache-prefix-verification.json`。原始诊断位于 gitignored local-archive，不进入交付包。
