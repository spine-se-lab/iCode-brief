# Brief Claims

面向主动引导实验的独立插件。它把工具执行结果整理成可复用的结论（Claim），例如「C-001　运行 test_total.py 的三个用例都通过」。交给主模型的简报只列当前有效的结论。后续是否要采取行动，由使用这些结论的一方决定。

- 保留工具记录、模型归纳、结论查询和会话恢复。工具记录用来核验引用和判断结论是否仍适用，不单独展示。
- 不从用户消息提取目标、需求或约束，不调用 RequirementCheck，不进行完成度评审。不会出现 R1、K1、达标比例或复核指令。
- 这个版本没有接入外部主动引导服务，也没有专用状态弹窗。它通过 iCode 的上下文更新和两个工具提供结论。

## 从源码生成安装目录

在仓库根目录运行以下命令。已拿到生成好的 `brief_claims` 目录可以跳过这一步。

```bash
uv run python plugins/brief/claims_only/build.py ~/Downloads/brief_claims
uv run icode plugin validate ~/Downloads/brief_claims
```

构建命令只创建新目录。需要重新构建时换一个空位置，保留末级目录名 `brief_claims`。实验脚本需要传入插件目录时，传生成后的目录。源码目录 `plugins/brief` 仍是完整版，`claims_only` 只含实验版入口和打包文件。

## 安装

**先在当前 Agent 上停用完整版 Brief，再启用精简版。** 两版注册了同名工具，同时启用可能导致新版加载失败或会话无法启动。旧的 `/brief` 快捷指令可能还在，请改用 `/claims`。

手动安装必须保留目录名 `brief_claims`，不要覆盖原来的 `brief` 目录，也不要改成 `brief-claims`。装到旧目录时，精简版会停用，并撤回该扩展此前投递的上下文。请恢复原目录并按下方步骤重新安装。

两个版本的插件数据分开保存。旧版本的 `maintenance-profile.txt` 不会自动迁移，新版默认跟随会话模型。首次试用建议新建会话，避免主对话历史中已有的旧简报影响实验。

### 手动安装（macOS 和 Linux）

```bash
mkdir -p ~/.chrys/extensions ~/.chrys/shortcuts
cp -R ~/Downloads/brief_claims ~/.chrys/extensions/
cp -i ~/Downloads/brief_claims/shortcuts/claims.md ~/.chrys/shortcuts/
```

重启 iCode，在 F2 → Code Agent → Tools → Extensions 中只勾选 `brief_claims`。保留原来的 `brief` 目录即可。

### 受管安装

也可以用以下命令替代手动安装。两次选择同一作用域，确认来源和权限后再重启。

```bash
icode plugin install ~/Downloads/brief_claims
icode plugin configure icode/brief-claims --consumer Code --attach extensions=extension/brief-claims
```

## 看看结果

新建会话，先让 iCode 读取一个文件或执行一项测试。用 `/claims update` 整理记录，再用 `/claims status` 查看。只有用户消息而没有工具记录时，列表为空。

| 输入 | 行为 |
| --- | --- |
| `/claims status` | 调用 `inspect_brief([])` 查看有效结论 |
| `/claims C-001` | 按编号查看，旧结论标为历史记录 |
| `/claims 哪些测试失败了` | 只从有效结论中检索，检索服务不可用时按关键词匹配 |
| `/claims update` | 调用 `update_brief()` 处理尚未整理的工具记录 |

插件复用完整版的模型选择和调用预算。TUI 和无界面模式跟随当前会话的模型。无法核实配置时会暂停维护，仍可查看已有结论。快捷指令本身由聊天模型调度。

## 行为边界

- 确认工具执行结果后，Brief 在后续工具调用、回合结束或下一轮开始时尝试整理记录。回合结束时宿主只给很短的时间，慢模型可能来不及完成。未处理的记录会保留，可用 `/claims update` 继续。没有新记录时更新不会再调用维护模型。
- 识别到依赖文件被修改、同一目录同一测试命令的结果反转时，旧结论从当前简报移除。不能保证识别所有 shell 脚本和等价的测试命令。改动后请重新读取文件或运行测试。
- 提取结论的模型只收到工作目录、当前结论和本批工具记录。主对话仍由 iCode 保存。切换工作区会隔离插件记录，不会删除聊天历史。
