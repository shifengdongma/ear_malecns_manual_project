# 人耳机械响应数据契约

适用版本为 2026-12-31 调整后的工作台。这里的质量检查面向单位、数值和复现。外部响应的材料、边界与实验适用性由独立证据判断。现有 OpenEar ZETA 资产是几何。

## 选择导入方式

| 数据情况 | 导入入口 | 实验中可改变 |
| --- | --- | --- |
| 已有压力和机械时序 | 时域 HDF5 加 `calibration.json` | 编码和神经模型参数。声压、机械响应、时间窗来自文件 |
| 已有线性频域扫频解或复测量曲线 | `transfer.csv`、`source.json`、`calibration.json` | 声源、编码和神经模型参数。每次合成重新检查频带 |
| 无可核验机械数据 | 演示响应、250 Hz 锚定平坦增益或声学直通 | 工程计算。界面展示不同的证据标签 |

## 时域 HDF5

四个本地、实数、有限、等长一维向量。网页限制 20 MiB 及每个向量至多 100,000 个样本。

| 名称 | 单位 | 含义 |
| --- | --- | --- |
| `/stimulus/time_s` | s | 从零开始均匀采样。记录时长取 N / fs |
| `/stimulus/pressure_Pa` | Pa | 压力参考面的有符号波形 |
| `/fem/tm_displacement_m` | m | 声学驱动下选定鼓膜点或区域的投影位移 |
| `/fem/stapes_velocity_m_s` | m/s | 选定镫骨点或区域的投影速度 |

`/metadata` 有属性 `sample_rate_hz` 与 `fem_version`。可选的 `window_s` 是二元数值属性 `[onset, offset]`，定义左闭右开分析窗。未指定时取 `[0.2, duration - 0.2]`，只作为分析窗口。工作台接收大于 0.4 s 且不超过 2 s 的完整记录，时长必须落到 0.1 ms 仿真网格。过长数据可先截取并从零重编号，保留共用时间原点。公开交换文件应随附导出点和方向、输入压力参考与物理来源说明。

可选属性 `evidence_json` 记录机械来源。读取时只把外部数据标为待核验。没有来源属性的历史文件仍可导入，演示和直通的保留版本标识照常区分。HDF5 中外部链接、软链接和虚拟或外部数据集拒绝导入。

## 频域复传递率

CSV 使用 UTF-8，首行固定，频率行至少 3 行、严格递增、单位 Hz。使用计算复数比值的实部、虚部。

```csv
frequency_hz,tm_real_m_per_Pa,tm_imag_m_per_Pa,stapes_real_m_s_per_Pa,stapes_imag_m_s_per_Pa
```

鼓膜列为 `U_TM/P_ref`，镫骨列为 `V_stapes/P_ref`。位移输入为 m，速度输入为 m/s，参考压力为 Pa。若求解器导出的是镫骨位移，先按所声明的相量约定乘以 `±i 2πf` 转成速度。若直接导出每 Pa 的相位谱，先将角度换成弧度再计算 `H = |H| exp(iφ)`。零频实信号只有实数分量，无需填充未求解的频率。使用明确的物理参考点和朝向。声源入口压力与靠近鼓膜处压力的比值不同。

```json
{
  "schema": "ear-malecns-transfer-v1",
  "kind": "external_fem",
  "model_id": "ModelLabelAndRevision",
  "phase_convention": "exp(+iwt)",
  "source_ref": "可核查的本地报告编号或公开标识",
  "method": "求解器、版本和线性频域扫频说明",
  "pressure_reference": "驱动压力参考面与压力定义",
  "tm_observable": "鼓膜观测位置及位移投影方向",
  "stapes_observable": "足板观测位置及速度投影方向",
  "parameters_ref": "材料、载荷、阻尼、边界及网格收敛记录",
  "validation_ref": "独立实测记录编号，可留空"
}
```

`kind` 也可用 `measured_transfer` 或 `analytic_reference`，相量约定也可为 `exp(-iwt)`，系统取共轭后统一到前者。不能用幅值表填充相位。复曲线在实部和虚部分别线性插值。边界内最多 20 Hz 平滑渐降，无带外外推。计算在至少四倍记录长度的补零 FFT 上进行，频域乘法后截回原时间窗。压力谱损失按双边平方能量核算，超过 1% 则不合成。采样间距、前后窗能量与频带写入结果。频域数据足够密、系统近似线性、波形处于输入带宽和响应在时间窗内结束，仍是模型适用性判断的一部分。

## 共享标定与回放

同一个声明模型、同一单位的一组训练响应，调用 `calibrate` 以 5 ms 高斯包络平滑、取 log 后计算训练池的 Q05 和 Q95。输出含 `input_unit`、`model_id` 和 `training_sources` 哈希。频域导入要求这些字段齐全，时域历史只含分位数的标定可导入并显示其限制。浏览器不会对测试波形重拟合。对于声学直通，模型读取 Pa。工作台保存的旧机械字段中的零不表示求解了零速度。

在已设置 `EAR_MALECNS_PROJECT` 的源码目录中使用已有 Python。

```powershell
& $python scripts/26_prepare_mechanics.py example --name analytic_review
& $python scripts/26_prepare_mechanics.py synthesize --transfer $curve --source $source --pressure $pressureCsv --window-s 0.2 0.8 --name evaluation_response
& $python scripts/26_prepare_mechanics.py calibrate --training $train1 $train2 $train3 --name training_pool
& $python scripts/26_prepare_mechanics.py register --transfer $curve --source $source --calibration $calibration
& $python scripts/27_run_mechanism_study.py --transfer-id $transferId --no-publish
```

`pressureCsv` 首行是 `time_s,pressure_Pa`。导出位于 H 盘数据根的 `fem/hdf5/mechanics/<name>/`。解析用例含六条训练波形、一个独立 36 ms IPI 测试、2 ms 真值延迟、`check.json` 及导入三件套。该用例独立检验数值链路，两个机械通道都是人工数据。

## 独立验证分为两种

**幅值初筛。** Martin Koch 等（2022）的 [Table 2 镫骨足板速度](https://doi.org/10.1038/s41598-022-21245-w) 提供独立实验范围。本仓库配置仅录入其中 125–4000 Hz 的 7 个点，原表量纲为 dB re 1 µm/s/Pa，区间为总体容许区间。执行 `scripts/29_mechanical_amplitude_screen.py` 可对演示曲线生成 PNG、SVG、CSV 和清单。250 Hz 处演示值约 24.40 dB，文献均值 29.7 dB。3 kHz 与 4 kHz 低于参考下限。该文推荐重点关注 500–4000 Hz，因此 125 和 250 Hz 用于量级参考。幅值初筛不能验证相位、鼓膜响应或几何对接。外部 FEM 文件可指定 `--transfer` 与 `--source`，需匹配该筛查的靠近鼓膜压力和足板中心投影速度参考。机械文献参考不应当作果蝇神经激活阈值。

**复曲线比对。** 若有独立测量复曲线，使用 `compare-measurement --transfer $curve --source $source --measured $measuredCurve --measured-source $measuredSource --name observed_compare`。要求双方模型标识与出处不同，并核对压力参考、鼓膜与足板观测定义。输出重叠带内幅值偏差与 RMSE、环绕相位误差及逐点表。验收容差由测量重复性、求解收敛与研究频带预先确定。没有匹配的测量相位与鼓膜数据时，只报告幅值初筛。

数据引用采用 [Koch 等论文](https://doi.org/10.1038/s41598-022-21245-w) 和 [开放数据记录](https://zenodo.org/records/12687036)。上述配置为 Table 2 部分频点摘录，按原量纲注明，不复制图表。
