# NVMe Safe Test Platform

一个以安全为第一优先级的 PCIe/NVMe SSD 自动化测试与智能诊断平台。

## 设计目标

- 默认只读采集 NVMe、SMART、PCIe 信息
- 支持自动发现 NVMe 控制器、命名空间、挂载点和 PCIe BDF 地址
- 仅支持文件级 `fio` 测试，不直接对裸设备写入
- 支持 YAML 配置化用例、性能回归分析和 HTML 报告
- 所有外部命令统一经过白名单、超时和日志控制

## 安全边界

- 禁止对 `/dev/nvme*`、其他块设备、系统盘挂载点直接执行写入型测试
- 禁止执行 format、sanitize、fw-download、fw-commit、mkfs、dd 等高风险操作
- `fio` 仅允许在 `safe_test_dirs` 白名单目录下创建测试文件
- 默认所有性能测试都支持 `--dry-run`
- `--dry-run` 不创建目录、不写文件，只预览命令和安全检查结果

## 快速开始

```bash
python3 -m app.cli discover
python3 -m app.cli collect --case configs/cases/info_collect.yaml
python3 -m app.cli run --case configs/cases/fio_safe_perf.yaml --dry-run
python3 -m app.cli run --case configs/cases/fio_safe_perf.yaml --execute
python3 -m app.cli run --case configs/cases/fio_multi_scenarios.yaml --dry-run
python3 -m app.cli baseline-scenario --input-json reports/sample_run_1.json
python3 -m app.cli baseline-batch --input-json reports/sample_multi_run.json
python3 -m app.cli baseline-list
python3 -m app.cli baseline-remove --scenario randwrite_4k_qd32
python3 -m app.cli baseline-rebuild --scenario randwrite_4k_qd32
python3 -m app.cli baseline-rebuild-all
python3 -m app.cli baseline-latest --output-json reports/latest_auto_baseline.json
python3 -m app.cli baseline --input-json reports/sample_run_1.json --output-json reports/sample_baseline.json
python3 -m app.cli trend --input-json reports/sample_multi_run.json reports/sample_multi_run.json --scenario randwrite_4k_qd32 --name sample_trend_report
python3 -m app.cli dashboard --name scenario_dashboard
python3 -m app.cli dashboard --name scenario_dashboard_filtered --scenario randwrite --status pass
python3 -m app.cli dashboard --name scenario_dashboard_cause_read_iops --cause "read IOPS"
```

当前版本默认只依赖 Python 标准库，不需要额外安装第三方包。

`configs/cases/info_collect.yaml` 默认开启 `auto_discover: true`，会自动遍历当前主机可见的 NVMe 控制器并补采对应 PCIe 信息。

## 项目结构

```text
app/
  cli.py
  core/
  modules/
  parsers/
  templates/
configs/
  platform.yaml
  thresholds.yaml
  cases/
reports/
logs/
```

## 推荐流程

1. 先执行 `discover` 确认设备和挂载点
2. 执行 `collect` 自动采集 NVMe/SMART/PCIe 信息
3. 先用 `run --dry-run` 检查 `fio` 安全命令
4. 确认测试目录安全后，再执行真实测试
5. 单场景或多场景运行结束后，使用 `baseline-scenario`、`baseline-batch` 或 `baseline-latest` 生成基线
6. 后续相同场景的 `run` 会自动匹配 `reports/baselines/` 下的基线
7. 多场景趋势分析时可用 `--scenario` 锁定某一个场景
8. 使用 `report` 查看 HTML 报告

## 自动发现结果

- `discover` 会读取 `/sys/class/nvme` 和 `lsblk`，输出控制器、命名空间、挂载点、型号、序列号和 PCIe 地址
- `collect` 在未手工指定 `target_device` 或开启 `auto_discover: true` 时，会按发现结果自动遍历设备
- 如果运行环境本身看不到 NVMe 设备，例如部分容器或 WSL2，报告会明确提示 `no NVMe controller found`

## 异常判定

- NVMe: `critical_warning` 非 0、`media_errors` 大于 0、错误日志条目大于阈值、温度过高、寿命占用过高
- SMART: `Critical Warning`、介质错误、错误日志条目、温度和寿命占用
- PCIe: 链路降速、降宽、可纠正错误、不可纠正错误、AER 能力块提示

## 基线与趋势

- `baseline` 会从已有运行报告中提取 `fio-safe-performance.details.metrics` 并生成独立基线文件
- `baseline-scenario` 会自动根据运行报告里的场景名，把基线落到 `reports/baselines/<scenario>.json`
- `baseline-batch` 会从一份多场景运行报告中批量生成多份场景基线
- `baseline-list` 会列出当前 `reports/baselines/` 下的所有场景基线和来源信息
- `baseline-remove` 会删除指定场景基线
- `baseline-rebuild` 会按场景自动选择最新的 `run` 报告并重建该场景基线
- `baseline-rebuild-all` 会为每个场景自动选择最新的 `run` 报告并批量重建基线
- `baseline-latest` 会自动扫描 `reports/` 下最新的 `run` 报告并直接生成基线文件
- `trend` 会读取多次运行报告，按时间排序后输出每次相对上一次和相对基线的变化百分比
- `trend` 在处理多场景运行报告时，建议使用 `--scenario` 指定目标场景
- 趋势分析会优先根据最新一次结果和基线做回归判定，没有基线时也会保留历史变化明细
- 生成的 HTML 趋势报告会内嵌 SVG 折线图和历史明细表，便于直接查看 IOPS、带宽、延迟变化
- `run` 在未配置 `compare_with` 时，会根据当前场景自动尝试加载 `reports/baselines/<scenario>.json`
- 示例命令:

```bash
python3 -m app.cli baseline-scenario --input-json reports/sample_run_1.json
python3 -m app.cli baseline-batch --input-json reports/sample_multi_run.json
python3 -m app.cli baseline-list
python3 -m app.cli baseline-remove --scenario randwrite_4k_qd32
python3 -m app.cli baseline-rebuild --scenario randwrite_4k_qd32
python3 -m app.cli baseline-rebuild-all
python3 -m app.cli baseline-latest --output-json reports/latest_auto_baseline.json
python3 -m app.cli baseline --input-json reports/sample_run_1.json --output-json reports/sample_baseline.json
python3 -m app.cli trend --input-json reports/sample_multi_run.json reports/sample_multi_run.json --scenario randwrite_4k_qd32 --name sample_trend_report
```

## 场景基线

- 建议在运行用例中显式配置 `scenario_name`，例如 `randread_128k_qd8`
- 如果未显式配置，系统会根据 `rw`、`bs`、`iodepth`、`numjobs`、`size_mb`、`runtime_seconds` 自动生成场景名
- 场景基线默认存放在 `reports/baselines/`
- 同一场景的后续运行和趋势分析会优先自动匹配该目录下同名基线

## 多场景运行

- 可以在一个用例 YAML 中通过 `scenarios` 定义多个 `fio` 场景
- 每个场景都可以有独立的 `scenario_name`、`fio.filename`、`fio.rw`、`fio.bs`、`fio.iodepth` 等参数
- 参考样例：`configs/cases/fio_multi_scenarios.yaml`

## Dashboard

- `dashboard` 会扫描 `reports/` 下最新的 `run` 报告，并按场景聚合最新指标
- 如果存在对应场景基线，Dashboard 会自动计算与基线的差异和状态
- Dashboard 会保留每个场景最近几次历史点，并在 HTML 中显示趋势小图
- Dashboard 默认按状态优先级排序，`fail` 和 `warn` 会排在前面
- Dashboard 顶部会显示风险摘要区块，汇总当前 `fail/warn` 场景
- 风险摘要区块中的场景名可直接点击跳转到对应详情趋势页
- 如果存在失败场景，Dashboard 最顶部会额外显示 `Fail Spotlight` 置顶摘要卡片
- Dashboard 会按失败原因生成聚类摘要，例如 `read IOPS`、`read bandwidth`、`read latency`
- 点击 `Risk Causes` 中的原因名，会打开只显示该原因相关场景的过滤版 Dashboard
- 在已经按 `scenario/status` 过滤后的页面中，点击 `Risk Causes` 的原因名会保留这些筛选条件，只替换当前 `cause`
- 当前正在查看的原因会在 `Risk Causes` 表中高亮，并显示 `Current` 标记
- 当前原因行的 `Fail/Warn` 计数和风险级别也会同步强化显示，便于快速判断影响强度
- `Risk Causes` 会优先按 `fail_count`、再按 `warn_count`、再按总出现次数排序，便于先查看最危险原因
- Dashboard 顶部会根据当前排序结果显示一个 `Top Cause` 摘要条，直接概览最主要风险并支持跳转
- `Top Cause` 下方会追加 `Top Risks` 快捷列表，展示前 3 个高优先级原因，便于快速切换
- `Top Cause` 会直接列出受影响场景的卡片/详情双入口，便于快速跳到相关场景卡片或详情页
- 当 `Top Cause` 受影响场景较多时，首屏只显示前几项，并可通过 `+N more` 在首屏内联展开剩余项
- `Top Cause` 会基于受影响场景的历史点数量补充一个更短的图标化趋势标签，并附带类似“历史点数 3”的轻量说明，用于区分“首次出现”与“持续存在”
- `Top Cause` 会在趋势标签旁附带一组极简图例，直接解释 `◎ 新` 和 `↺ 续` 的含义
- 在当前原因过滤页中，`Top Risks` 会额外提示这是保留现有筛选条件的兄弟原因切换入口
- `Top Risks` 的悬停提示会补充目标原因的受影响场景摘要和 `Fail/Warn` 计数，并在当前原因页标明是否为兄弟原因切换
- `Top Risks` 会在视觉上区分“当前项 / 可切换项”，可切换项使用更明显的虚线切换态
- `+N more` 展开器会用 `Expand / Collapse` 状态提示强化当前展开状态，并在展开后切换更明显的箭头与色阶
- `Top Risks` 快捷项会显示受影响场景数量，并可通过悬停查看场景摘要
- Dashboard 页面里的 `Risk Causes` 标题下方会直接显示排序优先级提示，表头也会补充字段含义说明
- `Risk Causes` 的 `Scenarios` 列会显示受影响场景数量摘要，并保留场景卡片跳转链接
- Dashboard 顶部会提供 `Jump To` 页内锚点导航，可快速跳到 `Risk Summary`、`Risk Causes`、`Scenario Cards` 等区块
- `Risk Summary` 和 `Fail Spotlight` 里的原因关键词可直接点击，跳到对应原因行或对应原因过滤页
- `Risk Summary` 和 `Fail Spotlight` 的异常消息会拆成“原因 / 方向 / 百分比”标签块，便于快速扫读
- 标签块中的方向和百分比会按风险方向使用同一色阶强化，便于快速区分 `Dropped` 与 `Increased`
- 多条异常消息会按条分行显示为小列表，避免原因较多时横向拥挤
- 每条消息事件组前会显示上升/下降方向图标，帮助更快识别变化方向
- Dashboard 在存在风险消息时会显示一组极简 `Message Legend`，解释上下箭头和风险色阶含义
- 风险消息事件组和 `Message Legend` 都带有悬停提示，便于快速理解原因、方向和风险类型
- `Message Legend` 中的 `Dropped` / `Increased` 图例项可直接跳到 `Risk Summary` 里的首条对应示例消息
- 原因过滤页顶部会提供 `Back To Overview` 快捷入口，便于一键返回未按原因筛选的总览页
- 顶部 `Active Filters` 标签支持单独点击 `clear` 移除某一个筛选条件，并跳转到对应的静态过滤页
- Dashboard 会为每个场景自动生成详情趋势页，并在总览卡片中提供 HTML/JSON 跳转链接
- 详情趋势页顶部会提供返回当前 Dashboard 的导航链接
- 总览中的详情跳转默认会落到详情页的趋势图表区
- 风险摘要和原因聚类中的场景都支持页内跳转到对应场景卡片
- `dashboard --cause <原因名>` 也可以直接从命令行生成按原因过滤的总览页
- `fail/warn` 场景卡片会自动高亮，便于快速定位风险项
- `dashboard --scenario <关键字>` 可以按场景名称过滤
- `dashboard --status <pass|warn|fail|skipped>` 可以按状态过滤
- 输出文件为 `reports/<name>.json` 和 `reports/<name>.html`
- 示例命令：

```bash
python3 -m app.cli dashboard --name scenario_dashboard
python3 -m app.cli dashboard --name scenario_dashboard_filtered --scenario randwrite --status pass
python3 -m app.cli dashboard --name scenario_dashboard_cause_read_iops --cause "read IOPS"
```
