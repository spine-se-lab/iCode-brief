# iCode-Brief · 动态任务简报

iCode-Brief（以下简称 Brief）是一个 iCode 插件，为智能体记录任务要求、已有结论及其依据，并整理为一份随任务进展更新的**任务简报**。它不替代 iCode 现有的上下文管理，而是与其配合使用。

在长任务中，上下文持续增长，并可能经过多次压缩，常见问题包括：

- **上下文腐坏**：无关或过时的内容不断累积，模型难以准确利用关键信息。
- **目标漂移**：执行过程逐渐偏离最初的要求，或遗漏部分约束。
- **细节丢失**：压缩后的摘要可能缺少具体条件和验证结果，导致重复检查或误判进度。

Brief 与上下文压缩是**互补关系**。压缩控制上下文的长度，Brief 维护任务要求、结论和依据，以减少上述问题。Brief 的记录独立于对话历史保存，不受压缩影响。压缩后，智能体仍可获得最新简报，并按编号或用自然语言查询已有记录。

**安装：** 在 iCode 源码根目录执行以下命令，然后重启 iCode，在 `/agents tools` 的“扩展”下勾选 `brief` 并保存。

macOS / Linux：

```bash
mkdir -p ~/.chrys/extensions
cp -R plugins/brief ~/.chrys/extensions/
```

Windows（PowerShell）：

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\chrys\extensions"
Copy-Item -Recurse -Force ".\plugins\brief" "$env:APPDATA\chrys\extensions\"
```

适用于 iCode 0.41.0。更新、停用和安装确认见[安装说明](#安装说明)。

## 简报的内容

下图以任务“将分页改为每页 20 条”为例，左侧是智能体收到的简报，右侧是各字段的含义。绿色为目标，蓝色为依据。

![简报示例与字段含义：绿色为目标，蓝色为依据](docs/images/brief-anatomy.svg)

## 记录结构

要求（R）和约束（K）关联结论（C），结论引用证据（E）。每条记录都有编号，可以从要求逐级查到原始输出。

![任务目标、要求、约束、结论与证据的关联关系](docs/images/record-structure.svg)

## 简报的生成与使用

1. **记录**：从用户原话中提取要求和约束，将读写文件、搜索和 Shell 命令的结果记录为证据。
2. **整理**：由模型将证据归纳为结论，并关联到对应的要求。代码改动影响依据时，相关结论失效。
3. **投递**：有新版简报时，在下一次请求模型前加入上下文。
4. **查询与复核**：智能体按需查询记录，在任务结束前逐项复核要求。

完整流程见[工作原理](docs/how-it-works.md)。

## 工具

启用后，主会话的智能体可以使用以下四个工具：

| 工具 | 用途 |
| --- | --- |
| `inspect_brief` | 按编号、文件路径或自然语言问题查询记录 |
| `update_brief_requirements` | 根据用户原话更新要求和约束 |
| `update_brief` | 整理新证据，更新简报 |
| `review_brief` | 逐项判断要求是否满足，说明还缺什么、哪些地方无法确认，并建议下一步 |

## 使用

启用 Brief 后，照常描述任务即可。Brief 会自动记录进展。最后一次改动或检查后，可以请智能体调用 `review_brief()` 复核。

复核时，模型对照你的原始要求和后续补充，结合当前代码与已有结论，沿实际调用路径判断每项要求是否满足。对于未完成或无法确认的部分，复核结果会给出原因和下一步建议。

### 快捷指令

安装[快捷指令模板](#安装快捷指令模板)后，在 iCode 输入栏中用 `/brief` 直接提问。

```text
/brief 哪些需求还没完成？
/brief 上次改动后，测试过空密码登录吗？
```

Brief 会先显示整个任务中还有多少要求和约束待确认，再列出与问题相关的记录。查询不会修改任务或发起新的复核。

也可以保留 `check`，例如 `/brief check 哪些需求还没完成？`。

| 指令 | 用途 |
| --- | --- |
| `/brief status` | 打开状态弹窗，查看要求、约束、结论和证据 |
| `/brief check` | 显示完整简报 |
| `/brief check R1` | 查看指定条目，支持 R、K、C、E 编号 |
| `/brief check claims` | 查看全部结论，包括已失效的结论 |
| `/brief update brief` | 整理新证据并更新简报 |
| `/brief update goal <变更内容>` | 更新任务要求 |

#### 安装快捷指令模板

将模板复制到 iCode 配置目录。升级 Brief 时，记得一并更新模板。

macOS / Linux：

```bash
mkdir -p ~/.chrys/shortcuts
cp -i ~/.chrys/extensions/brief/shortcuts/brief.md ~/.chrys/shortcuts/
```

Windows（PowerShell）：

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\chrys\shortcuts"
Copy-Item "$env:APPDATA\chrys\extensions\brief\shortcuts\brief.md" "$env:APPDATA\chrys\shortcuts\"
```

输入指令后按 Enter 展开模板，再按一次 Enter 发送。请保留模板正文，以便 Brief 识别查询。

### 交互界面（需要打补丁）

应用补丁后，输入 `/brief-status` 或 `/brief status` 并按一次 Enter，即可在本地打开状态弹窗，不发送消息，也不请求模型。

![Brief 状态弹窗的要求页，列出各项要求、上次复核结论和关联的结论编号](docs/images/status-dialog.png)

**补丁会修改本地的 iCode 源码，请自行决定是否应用。** 补丁适用于从源码运行的 iCode 0.41.0。在 iCode 源码根目录执行：

```bash
git apply plugins/brief/patches/icode-0.41.0-brief-status.patch
uv run icode
```

未打补丁时，`/brief status` 会作为一条消息发送给智能体，随后打开同一弹窗。补丁的检查与撤销步骤见[状态弹窗与可选补丁](docs/tui-dialog.md)。

### 无界面模式

`icode run` 通过 `--agent` 指定智能体配置（agent profile），该配置必须已启用 Brief 插件。可以在 `/agents tools` 中勾选 `brief`，也可以在配置目录的 `agents/<智能体名称>.yaml` 中添加：

```yaml
extensions:
  - brief
```

然后使用该智能体运行任务：

```bash
icode run "修复登录校验，运行相关测试，最后调用 review_brief 复核" --agent <已启用 Brief 的智能体名称> --json
```

`icode run` 不请求审批，请在可信的工作目录中使用。创建专用智能体、指定模型和查看结果的方法见[使用与配置](docs/usage.md#无界面模式)。

## 安装说明

- **确认安装**：新建会话，输入 `/runtime`，在“工具”标签页确认四个工具已加载。
- **更新**：删除 `extensions/brief/`，复制新版本后重启 iCode。
- **停用**：取消勾选 `brief` 并保存，已有记录会保留。
- **安装方式**：仅支持复制目录，暂不支持 `icode plugin install`。
- **数据与权限**：Brief 会单独请求模型，请求内容可能包含任务要求、代码和工具输出。插件以当前用户的权限运行，请仅安装可信来源的代码。

## 更多文档

- [使用与配置](docs/usage.md)：无界面模式、行为配置和维护模型
- [工作原理](docs/how-it-works.md)：工作流程、证据范围、失效规则和查询方式
- [已知限制与故障排查](docs/troubleshooting.md)
- [状态弹窗与可选补丁](docs/tui-dialog.md)
- [与 iCode 的集成](docs/host-integration.md)：面向开发者
- [更新日志](CHANGELOG.md)
