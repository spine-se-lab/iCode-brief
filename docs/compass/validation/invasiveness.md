# 侵入性分析的验证记录

离线验证日期：2026-11-19（America/Toronto）。分析对象 HEAD `b8e6ad2eec171ac9748791560aba3b8384ac6d20`，分支原始基线 `9228ec4af94bd6723ef9fb53503c1ea655fb4016`。下文“本轮”指这次离线验证；2026-11-20 的报告更新只进行了源码与文档核对，见文末。

主文：[实现与侵入性分析](../analysis/invasiveness.md)。本页区分本轮实测与历史审核说明。

## 环境与范围

- macOS arm64，仓库固定 CPython 3.14.10。
- `uv sync --locked` 创建本工作树的 `.venv`，按锁安装依赖；未修改依赖清单、锁文件或生产代码。
- 两个仓库只执行 fetch 和只读历史查询，没有切换、合并或推送。
- 没有调用真实维护模型，没有运行 benchmark，没有启动付费评测，没有运行完整测试仓库。

## 本轮结果

| 检查 | 结果 | 能证明什么 |
| --- | --- | --- |
| Compass 全部现有测试 | 124 项收集，包含在下列 249 项运行中 | 现有离线行为回归覆盖；不是语义效果评测 |
| Compass + 原生 retry/lifecycle + 配置目录测试 | **249 passed，24.62 秒** | 选定的受影响范围通过；不是全仓库通过 |
| 定向 Ruff check / format | 通过；66 文件格式合规 | 指定文件的静态风格检查 |
| `ty ... src/chrys`，darwin | 通过 | 原宿主范围类型检查 |
| `ty ... src/compass`，win32 | **失败，21 条诊断** | 业务包未达到该类型检查范围；包括 Windows `O_NOFOLLOW` 问题 |
| R5 冻结归档来源核对 | 归档 SHA-256 一致；72/72 原始文件哈希匹配 | 本分支声明的冻结来源可由 CodeHelix 实际归档验证 |
| >200 次收尾投递探针 | 不含真实 Brief 的 `closing-budget` 文本使 `require_handoff` 通过 | 投递用途与交接确认混用已复现 |
| 缺失 `O_NOFOLLOW` 探针 | 模块局部 os 替身触发 AttributeError | 无该属性时的确切失败路径；不冒充 Windows 实机测试 |
| shell 分类探针 | Python 写文件命令 → `reproduce`；touch → `change` | 观察分类不能保障写入门禁完整性；探针没有执行这些写命令 |

## 主要命令

```bash
uv sync --locked
uv run pytest tests/integration/compass \
  tests/orchestration/engine/run/test_retry_lifecycle.py \
  tests/orchestration/engine/run/test_lifecycle_vision.py \
  tests/orchestration/engine/run/test_lifecycle_hooks.py \
  tests/foundation/platform/test_config_dir_override.py \
  -n0 -q -m 'not integration and not gc_calibration'
uv run pytest tests/integration/compass --collect-only -q -n0 \
  -m 'not integration and not gc_calibration'
uv run ruff check --no-fix src/compass tests/integration/compass \
  src/chrys/orchestration/engine/run/runner.py
uv run ruff format --check src/compass tests/integration/compass
uv run ty check --error-on-warning --python-platform darwin src/chrys
uv run ty check --error-on-warning --python-platform win32 src/compass
```

本轮为分析，没有源文件改动，所以没有以 Smart Test 自动选择范围；使用明确选定的现有测试检查分析涉及的行为。测试与 i18n 生成没有并行运行，本轮没有执行 i18n 生成。

## 最小探针说明

投递探针使用真实 `RunState`、`BriefChat`、`InjectionMiddleware`、`ChatContext`，把任务置为已启动、尚未确认交接，调用数设为 201；下游是返回一个完整 `ChatResponse` 的离线回调，不发网络请求。输出：

```text
late_brief {"reason": "closing-budget", "contains_goal_brief": false, "handoff_before": false}
late_handoff_validation_passed True
missing_windows_flag_probe 'types.SimpleNamespace' object has no attribute 'O_NOFOLLOW'
```

探针搭建的前两次调用分别因少传 ChatContext.client、macOS 临时路径含符号链接而失败；补齐参数并 resolve 临时目录后得到上述结果。没有为探针修改生产代码。

## 随附证据与限制

随附 [离线回归日志](../evidence/invasiveness-tests.log) 和 [Windows 目标类型诊断](../evidence/invasiveness-ty-win32.log)。其余检查的关键结果记录在本页；临时探针没有保存为项目脚本。原始 R5 归档通过指定 Git 对象只读核对，未复制进本仓库。

历史文档中 248/297 项通过、全量失败、旧 Python 环境、在线 smoke 均属于各自历史记录；本轮没有用这些结果冒充新的完整验证。真实 Windows、联网模型、基准效果、全仓回归、compaction/fork 场景及性能数据仍未验证。

## 2026-11-20：最新 main 与报告更新

- fetch 后 `origin/main` 为 `90a3fb99c4d4ab476bdaf595bdace183e54dd7df`，相对原始基线新增 5 个提交；工作分支 HEAD 未改变，没有合并或切换。
- 对以下路径执行基线与 main 的 Git diff，输出为空：`src/chrys/extensions.py`、`src/chrys/service/extensions/`、`src/chrys/service/tools/packs.py`、`src/chrys/service/agent_middleware/`、`src/chrys/orchestration/engine/`、`src/chrys/service/state/serializers.py`、`src/chrys/orchestration/sub_agents/`、`src/chrys/orchestration/workflows/agent_node_build.py`。
- 重新核对公开 Extension 类型、发现装配、工具钩子的顺序/错误语义、轮首 context、专属目录与 fork 约定，以及三条构建路径。报告纠正了“有目录”和“有状态保存协调”之间的区别，并明确 after_tool 不是纯只读观察接口。
- 重新核对当前 `InteractiveCompass.begin/run/aclose`、BriefChat 投递与 Guard 行为，将近期保留行为的方案和理想宿主能力分开。
- 本次仅更新报告、导航和阅读版；不重复运行生产测试，也不把此前 249 项通过作为最新 main 或拟议重构的测试结果。
- 报告、导航与验证页的本地 Markdown 链接全部可解析；HTML 静态检查通过：7 个章节、10 个表格、7 个有效目录锚点、1 张完整内嵌 PNG；`git diff --check` 通过。
- 浏览器安全策略拒绝打开本地 `file://` 阅读版，未通过其他方式绕过。因此本次 HTML 完成内容与结构检查，未完成浏览器视觉验收；时序图本身沿用此前已检查的导出文件。


## 2026-11-20：CodeHelix main 补充对照

- fetch CodeHelix-Plugin 后，`origin/main` 为 `ea3acc98450c4812d0b8b55796a2261d2d05a768`；没有切换其工作树，也没有使用当前检出的 `codex/kev-v1-fallback` 作为分析来源。
- 从固定 main Git 对象读取 Compass 的 source、runtime design、Chrys Feature/工具观察/上下文投递、core 调度、Pi 事件及历史投递、Chrys 0.28 版本补丁。临时源码快照放在 `/tmp`，未复制进交付目录。
- 核对了工具后采集的异常隔离、同步维护链路、请求前 additions、完成事件与保存顺序，以及 Pi `triggerTurn: false` 和同轮历史同步。全文搜索基础包中当前 fork 的 Guard/handoff/submission-check/backend.run 对应标识未发现匹配；结论同时以正向调用链阅读为依据。
- 报告新增第 8 节，区分基础 Compass、冻结实验运行器与 Chrys 宿主补丁；将保留现有行为的方案明确为兼容路径。没有安装、运行或测试旧 Chrys/Pi 环境，没有改动生产实现。
- 更新后 HTML 静态检查为 8 个章节、11 个表格、8 个目录锚点、1 张内嵌 PNG；本地链接复核通过。此前浏览器本地 URL 限制仍适用，本次未重试浏览器预览。
