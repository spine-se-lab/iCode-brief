# 0042 · 核验问题时序与交付状态

仅修改 Compass，不修改 iCode。对应 2026-12-01 交接包两个反例。

- 每个核验问题保存 `question_sequences`，记录首次提出时的证据序号，由 Compass commit 设置，模型不能指定。相同需求/Claim 比较合并时，旧问题时间保留，新问题使用新时间；整条比较的 `checked_sequence` 不改。
- review 仍校验确切问题、证据关联、成功观察及原文引用，并要求证据序号严格晚于该问题。旧证据和同序证据均不能关闭；保存恢复后不变。
- 旧存档缺少逐问题时间时，使用保存的证据游标与旧比较序号的较大值作为保守界限并持久保存。可能重新打开已关闭的旧问题，需要新证据；不会假称恢复出原始创建时间。
- update_compass_brief 的 delivery 只依据实际 outbox：待交付为 before_next_model_request；已有且已交付为 already_in_request；没有记录为 not_queued。maintenance_error 独立保留，所以 partial_delta 不再把已排队误报为未排队。

原生 Compass 756 项测试通过（新增 15 项）；交付/安装/启动/离线相关测试 114 项通过、1 项跳过。两项附件缺陷先复现再修复，真实宿主下一次请求仍只新增一份对应 Brief，有效更新与拒绝账本均保留。未修改已安装环境或服务器，未重跑 benchmark。

增量补丁：`patches/0042-compass-question-timing-delivery-status.patch`。本次变更的共享核心行为及文件哈希已登记 provenance。
