# 系统架构

## 2026-12-31 机械接口与研究台

源代码可以在独立工作树。运行时通过 `EAR_MALECNS_PROJECT` 或启动器 `-StorageRoot` 指向 H 盘。配置优先读取执行工作树，原始数据、缓存、生成结果和导入冻结文件保留在 H 盘。运行清单计算执行模块哈希，不以数据根内另一套源码替代。不同端口分别保存进程状态与日志。

```mermaid
flowchart LR
  P[单点压力 Pa] --> M[演示、平坦参考或导入传递率]
  H[已有时域压力和机械数据] --> F
  M --> F[共享标定、包络与适应]
  F --> E[冻结 JO 事件]
  E --> C[逐通道计数匹配或均匀时序]
  C --> N[原图或受约束重连 LIF]
  N --> R[配对效应与逐试次审计]
  R --> V[精确回放、同步电压与 SWC]
```

| 模块 | 新增职责 |
| --- | --- |
| `fem_io.py`、`mechanical_transfer.py` | SI 数据与来源契约、平坦锚定、相位约定、带内复插值、补零、能量和独立幅相检查 |
| `mechanical_bridge.py`、`mechanics_cli.py` | 时域或频域导入、样本长度、分析窗口、训练标定哈希、使用暂存目录完成发布 |
| `events.py`、`controls.py` | 0.1 ms 整数事件格、逐通道匹配、等数时间空模型、按发现层和符号受限的目标交换 |
| `mechanism_study.py` | 声压、事件及结构配对，统计、嵌套文件及内容审计，原子更新完成批次索引 |
| `workbench_evidence.js`、`mechanism_study.js` | 科研证据带、滤选配对区间、试次来源、质量反馈、离线报告 |
| `scripts/29_mechanical_amplitude_screen.py`、`30_audit_auditory_subgraph.py` | 镫骨幅值文献初筛、官方分段文件重新提取与子图覆盖审计 |

原时域 HDF5 四个标准向量继续有效，可附加 `window_s` 和证据 JSON。声学直通读取 `pressure_Pa`，机械占位字段填零并在 UI 标注。频率分支上传幅相复曲线，重用源声压生成器。标定必须声明物理单位、模型和训练文件哈希。两种外部来源的物理观测仍待独立验证。见 [数据契约](MECHANICS_DATA_CONTRACT.md)。

新增 `/study` 展示最新完整批次。可用 `/study?run=<id>` 固定版本。受本机会话控制的 `POST /api/replay-study` 进入同一串行 Brian2 工作者。回放冻结的边、输入及参数并对照原放电表，之后标签才显示逐行一致。`/api/import-transfer` 保存已核验输入三件套。`/api/health` 检查源码、保存位置和协议支持，`/api/session` 为同源报告获取会话标识。离线报告不包含会话标识或实时接口依赖。

所有动力学保留单室模型和仿真事件约定。65 个 JO 输入中 6 个在固定诱导图中孤立，6,535 条边均无自连接。研究使用原图发现分组，选择器并列显示原图最短距离。两个下游分组的权重覆盖中位数约为 27.4% 和 29.1%，分母为本版官方分段文件内计入的全部入边。它不是完整生理电流。旧版报告及导出的冻结 HTML 在记录层不做覆盖。

## 基线架构范围

本系统运行于 Windows 的 H 盘项目目录，WSL 入口要求 `/mnt/h` 已挂载。现有 Python 环境可位于其他盘，持久数据、模型、缓存、临时文件及结果集中在 H 盘。用户提供的技术文档属于研究参考；执行范围由用户当前请求确定。

```mermaid
flowchart LR
  A[声源 tone / pulse / AM / WAV] --> B[机械层适配
演示 / 声学直通 / 导入 FEM]
  B --> C[频谱 / 包络 / 共享标定 / 适应]
  C --> D[65 通道等效 JON 事件]
  E[官方 MaleCNS 文件] --> F[冻结 auditory 子图]
  F --> G[265 细胞 LIF 与有符号突触]
  D --> G
  G --> H[全膜电压 / spikes / 延迟到达 / 指标]
  H --> I[本地交互工作台与离线 HTML]
  J[官方 265 SWC] --> I
  K[OpenEar 开放几何] --> I
```

## 模块与职责

|模块|职责|
|---|---|
|`paths.py`、`config.py`|定位 H 盘项目，集中配置缓存/临时目录，读取 YAML|
|`bulk.py`、`malecns.py`|官方文件下载校验、节点注释、听觉 seeds 和邻域提取|
|`stimulus.py`、`fem_io.py`|刺激产生；机械响应 HDF5 契约及演示传递函数|
|`encoder.py`、`pipeline.py`|共享分位数标定、包络/适应编码、时间格独立采样、冻结输入与对照图|
|`snn.py`|单室 LIF、带符号权重和延迟、外部事件输入|
|`stage1.py`、`analysis.py`|实验执行、spikes 表、逐细胞/逐跳统计、latency|
|`signal_workbench.py`|完整声源实验调度；全细胞电压、模型到达事件及运行产物|
|`workbench_server.py`|127.0.0.1 HTTP API、任务串行执行、导入、报告导出|
|`workbench_template.html`|无 CDN 的交互绘图、参数控制、选边/时间轴/SWC/比较|
|`brain_report.py`、`connectome_experiment.py`|早期固定输入实验及脑模型离线报告|
|`provenance.py`|SHA-256、冻结清单核验、来源与依赖版本记录|

## 数据与时间契约

FEM HDF5 中四个等长、有限一维数组为 `stimulus/time_s`、`stimulus/pressure_Pa`、`fem/tm_displacement_m`、`fem/stapes_velocity_m_s`。时间从 0 开始、均匀采样；`metadata` 组属性包含 `sample_rate_hz`、非空 `fem_version`。单位分别为 s、Pa、m、m/s。工作台导入限制 20 MB、大于 0.4 且不超过 2 秒、各数组不超过 100,000 点。

标定 JSON 至少包含有限有序 `q_low`、`q_high` 及 `envelope_tau_ms: 5`。分位数来自共享参考/训练集的 log-envelope，测试刺激不单独拟合。真实 FEM 必须使用同物理量与单位的标定。默认演示标定不是生理标定。

生成声源默认 10 kHz、1 秒，200–800 ms 为 tone 等生成刺激窗口；WAV 使用前一秒并补零/重采样。仿真步长 0.1 ms，延迟对齐步长；电压在步骤结束每 0.2 ms 记录。内部 bodyId 排序与 Brian2 索引保持一致，HTML 中 bodyId 使用字符串避免大整数精度问题。

LIF 为 `dV/dt=(-60-V)/tau_m`，阈值 −50 mV，复位 −60 mV，不应期 2 ms。结构计数经 `log1p` 与中位数缩放转换成 ΔV，NT 先验决定符号。记录的前突触 spike 加实际突触延迟产生到达表；不是电缆传播求解或测得电流。

## HTTP 与任务执行

服务仅绑定 `127.0.0.1:8765`。GET 提供页面、bootstrap、任务状态、冻结实验和离线导出；POST 提供 `/api/run`、`/api/import-fem`。POST 需要本地 bootstrap 的会话 token，并检查 Host/Origin；不将 token 写入报告。只允许一个运行任务，避免 Brian2 全局 scope/时钟并发。

Brian2 首次导入在主线程执行，然后由单个工作线程运行。启动脚本以隐藏后台进程运行服务，并用 H 盘独立浏览器配置打开 Edge。服务 PID/URL 写入 `outputs/workbench/server.json`。

## 存储布局与 Git 边界

```text
ear_malecns_manual_project/
  .codex/project-rules.md   # 维护规则（提交）
  AGENTS.md                # Codex 规则入口（提交）
  src/ scripts/ tests/     # 源码、入口、检查（提交）
  configs/ docs/           # 配置与文档（提交）
  pyproject.toml           # 包与依赖声明（提交）
  data/raw/                # 官方原始数据（不提交）
  data/processed/          # 冻结连接图（不提交）
  fem/ skeletons/          # 几何、求解文件、SWC（不提交）
  downloads/ build/        # 缓存、下载、构建（不提交）
  outputs/workbench/       # 实验、导入、报告、日志（不提交）
```

每次实验创建唯一 `signal_*` 目录，保存机械 HDF5、calibration、固定输入 NPZ、spikes/到达 parquet、全电压 NPZ、指标 CSV、配置/实验 JSON 和 manifest。读取冻结实验时核验 manifest；额外导出 HTML 不改变原核心文件。

## 验证与扩展点

原始工作台验收：35 项 Python 检查、9 项浏览器检查；HDF5 导入往返、同输入对照通过。测试覆盖幅度比例/静默、固定标定、非法参数、兴奋/抑制的延迟电压更新等。检查记录和截图留在 H 盘 `outputs/workbench`。

真实 FEM 使用现有适配契约替换演示层；生理标定和 AdEx 可扩展编码与神经元动力学层。三跳/更大图需重新冻结并评估资源；空间电缆方程需要单独模型，不能仅靠 SWC 着色声称实现。

## 2026-10-07 科研实验与可视化升级

新增 `research.py` 和 `scripts/23_run_research.py`，从 `configs/research_pilot.json` 执行固定图、多种子配对试验。声源层可按刺激窗口 RMS 缩放，特征层的固定共享标定不改变。时序空模型保留通道计数；结构对照复用冻结输入；JO-only 仅保留 JO→非 JO；统计先配对再 bootstrap。

`Engine(load_assets=False)` 省略批量实验不需要的几何读取；`simulate(record_voltage=False)` 保持相同放电和到达事件但省略电压监测。原工作台默认行为仍记录全电压。验证了两种记录模式 spike 表相同。

`research_report_template.html` 为自包含统计/术语报告；服务 `/research` 校验最新报告目录与 manifest 后返回页面。`outputs/research` 保存新批次，失败批次保留部分表，latest 只指向完成批次。

主工作台缓存强边排序和 Path2D 的 SWC 投影；只有视角、范围、选中细胞或尺寸改变才重建，时间播放只更新状态颜色。新增等 RMS 输入控件和中文术语区。

研究架构强调证据分层；更新图见 `research-pipeline.svg`，可编辑源为 `.mmd`。47 项 Python 检查、14 项浏览器检查通过。统计单位是运行种子，不是细胞或个体；图截断、预测递质、动力学和机械演示误差仍需独立验证。

## 链路操作定位与协同响应（2026-10-07）

`view_templates.py` 将 `workbench_sync.js` 内联到工作台，在线页面和离线导出共用同一代码，新增 JS 随 Python 包发布，无 CDN 或额外依赖。科研 `/research` 先校验原结果 manifest，再用原 results.json / research_summary.png 和当前模板生成 HTTP 页面；不覆盖冻结批次文件、不重算统计。

研究报告按需加载同源 iframe，点击 A–K 定位工作台面板，统计操作定位到统计节点。双方通过限定 origin、source、type 与 stage 的 postMessage 同步当前环节；消息不携带 token、结果或修改命令。独立入口支持 `/?stage=source|ear|features|encoder|network|synapse|activity`。

工作台区分参数草稿、计算中和冻结结果。参数变动标出对应层及受影响的后续层；重新计算前仍播放旧实验，并显示 ID、实际源参数和输入哈希。服务只提供 queued/running/complete，UI 不虚构细分计算进度。链路小条形为归一化观察强度，其缩放由悬停说明，不作为科研指标。

同步索引在加载实验时构建：按原 hop 汇总并排序 spike 时间、按边/目标索引到达事件，二分查询 (t−20,t] 的事件数；逐跳曲线为 10 ms 分箱放电数 / 细胞数 / 分箱秒数。重连仍使用原分组，不宣称为新图 hop。感觉事件与 JO 输出分别计数，不把两者混用。

拓扑近期亮线与在途标记依据监测 spike + 该边实际模型 delay；背景最多绘制 100 个排程事件并补充选中边，全部边参与仿真。SWC 闪光是整细胞放电状态，其绘制位置为简化形态包围盒中心，不是胞体/突触位置；不模拟沿枝条的空间电流。主视图和总览分别缓存 Path2D 投影，视角/范围共用；raster/heatmap 复用静态底图叠加时间游标。

导览优先选刺激期中发放、存在下游活动的真实模型边，锁定一个到达事件，展示发放、延迟、到达和到达后 8 ms 内是否有目标 spike。时间关联不证明该边单独造成目标放电。目标所有入边的正/负 ΔV 累计是排程增量；漏电、不应期、复位和外部驱动使其不等于净电压。

播放按浏览器经过的时间推进：5/0.1/1 控制值对应 50/1/10 ms 模拟时间每秒；隐藏页面时单次补进不超过 100 ms 墙钟时间，结束自动暂停，手动拖动时间轴暂停播放。不是实时声学实验。离线导出禁用重算和参考案例切换，保留时间、选边和形态回放。

本轮验收 49 项 Python 和 14 项真实资产浏览器检查，含 JSON 内联转义、真实重算、记录一致性、双向定位和离线回放。检查场景两处投影缓存复用，一次全视图更新约 5.8 ms（5 次平均，单一 headless 场景，不代表跨机器性能保证）。
