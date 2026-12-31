"use strict";
(() => {
  const data = JSON.parse(document.getElementById("studyData").textContent);
  const $ = id => document.getElementById(id);
  const set = (id, value) => { $(id).textContent = value; };
  const online = document.body.dataset.online === "true";
  const numberFormat = new Intl.NumberFormat("zh-CN");
  const n = x => numberFormat.format(x);
  const kindLabels = {
    demo_transfer: "演示机械响应", external_fem: "外部 FEM 声明 · 待独立验证",
    measured_transfer: "外部测量声明 · 待独立核查", analytic_reference: "解析参考 · 软件核验",
    flat_reference: "锚定平坦增益"
  };
  const metrics = {
    downstream_stimulus_spikes: ["下游放电数", "次", 1],
    input_stimulus_events: ["感觉输入事件数", "次", 1],
    hop1_active_fraction: ["发现组 1 激活比例", "百分点", 100],
    hop2_active_fraction: ["发现组 2 激活比例", "百分点", 100]
  };
  const contrasts = {
    timing_topology_interaction: ["时序 × 拓扑交互", "（原图的匹配时序 − 均匀时序）减去（分层重连图的匹配时序 − 均匀时序）。逐通道计数相同。"],
    timing_original: ["原图中的时序对照", "原图内，匹配后的原时间结构减去等数均匀时序。"],
    timing_stratified: ["重连图中的时序对照", "分层重连图内，匹配后的原时间结构减去等数均匀时序。"],
    topology_matched: ["固定感觉事件的拓扑对照", "同一份匹配感觉事件下，原图减去分层重连图。"],
    mechanical_vs_flat: ["机械响应与平坦参考", "同一压力波形及共享标定下，参考机械响应减去锚定平坦增益。"],
    ipi_vs_reference_raw: ["IPI 差异 · 原始事件", "等 RMS 条件，相对参考 IPI 的差值。感觉事件计数仍可不同。"],
    ipi_vs_reference_matched: ["IPI 差异 · 逐通道等数", "逐通道计数和窗外事件相同后，相对参考 IPI 的差值。"]
  };
  const timingLabels = {raw:"原始编码", matched:"计数匹配", uniform:"等数均匀时序", zero:"零感觉输入"};
  const topologyLabels = {original:"MaleCNS 原图", stratified:"分层重连"};
  const sourceLabel = data.evidence.kind === "demo_transfer" ? "演示传递函数" : data.evidence.model_id;
  const digits = value => Number(value).toFixed(1);
  const sign = value => (value > 0 ? "+" : "") + digits(value);
  const byKey = (a, b) => a.contrast === b.contrast && a.ipi_ms === b.ipi_ms && a.w0_mv === b.w0_mv;

  function option(select, value, label) {
    select.add(new Option(label, value));
  }
  function setOptions(select, items, value) {
    select.replaceChildren();
    items.forEach(([key, label]) => option(select, key, label));
    if (value !== undefined && [...select.options].some(o => o.value === String(value)))
      select.value = String(value);
  }
  function td(row, value, numeric = false) {
    const node = row.insertCell();
    node.textContent = value;
    if (numeric) node.classList.add("num");
    return node;
  }
  function svgNode(parent, name, attributes, value) {
    const element = document.createElementNS("http://www.w3.org/2000/svg", name);
    Object.entries(attributes).forEach(([key, val]) => element.setAttribute(key, val));
    if (value != null) element.textContent = value;
    parent.append(element);
    return element;
  }

  const primary = data.contrasts.find(r => r.primary);
  set("runCount", n(data.trial_count)); set("seeds", data.plan.trial_seeds.length);
  set("cells", n(data.graph.cells)); set("edges", n(data.graph.edges));
  set("evidenceTag", kindLabels[data.evidence.kind] ?? "计算模型");
  set("chainSource", `${data.plan.frequency_hz} Hz · ${data.plan.rms_pa} Pa RMS`);
  set("chainMechanics", `${sourceLabel}与平坦参考`);
  set("primaryWindow", `主对照选用 IPI ${primary.ipi_ms} ms 和 w₀ ${primary.w0_mv} mV。指标为刺激窗 200–800 ms 内发现组 1 和 2 的合计放电。区间按 ${primary.n} 个配对计算种子重采样。`);
  set("primaryMean", `${sign(primary.mean)} 次`);
  set("primaryInterval", `95% 重采样区间 [${sign(primary.ci95_low)}, ${sign(primary.ci95_high)}]`);
  const crossed = primary.ci95_low <= 0 && primary.ci95_high >= 0;
  set("primaryInterpretation", crossed
    ? "主对照的区间包含零。这个批次未显示稳定方向。"
    : "主对照在本批次中方向一致于区间显示，解读限于该图、输入和动力学设置。");
  set("boundary", data.evidence.kind === "demo_transfer"
    ? "本批次使用演示机械响应及锚定的平坦参考。OpenEar 几何只作为结构展示，人体机械传递仍待求解和测量验证。"
    : `本批次使用 ${kindLabels[data.evidence.kind]}。频域转换通过软件检查，外部来源的物理准确性需要单独评估。`);
  set("structureEvidence", `${data.graph.dataset} 中的 ${n(data.graph.cells)} 个结构节点和 ${n(data.graph.edges)} 条有向边，含 ${n(data.graph.input_cells)} 个 JO-A/B 输入。神经递质用于符号先验，模型采用单室 LIF。`+
    (data.graph.discovery_distance_disagreements ? ` 原图有 ${data.graph.discovery_distance_disagreements} 个节点的最短边数与发现分组不同。` : ""));
  const focusIpi = data.plan.ipi_ms.find(ipi => ipi > data.plan.reference_ipi_ms) ??
    data.plan.ipi_ms.find(ipi => ipi !== data.plan.reference_ipi_ms);
  const effect = contrast => data.contrasts.find(r => r.contrast === contrast && r.ipi_ms === focusIpi &&
    r.metric === data.plan.primary_metric && r.w0_mv === data.plan.w0_mv);
  const rawIpi = effect("ipi_vs_reference_raw"), matchedIpi = effect("ipi_vs_reference_matched");
  set("comparisonLead", `IPI ${focusIpi} 对 ${data.plan.reference_ipi_ms} ms`);
  set("comparisonStatement", `原始编码 ${sign(rawIpi.mean)} 次，逐通道等数后 ${sign(matchedIpi.mean)} 次。`);
  set("comparisonLimit", rawIpi.mean * matchedIpi.mean < 0
    ? "两种输入构造得到方向相反的关联。计数匹配也改变了事件分布，无法直接解释为生理偏好。"
    : "等 RMS 与事件计数匹配是不同干预。两种结果均属于当前模型条件。");
  const changed = data.controls.map(c => 100 * (1 - c.original_endpoint_overlap));
  set("rewireEvidence", `分层重连替换 ${digits(Math.min(...changed))}–${digits(Math.max(...changed))}% 的原端点组合，保持各节点的度、前突触权重和指定输入分层。保留原图发现分组，发现轮次不等同于最短路径。重连未证明对可达图空间均匀采样。`);
  set("mechanicalEvidence", `${sourceLabel}。平坦参考的幅值锚定 ${data.plan.frequency_hz} Hz。两条件共享声压波形及速度特征标定。`);
  set("calibrationEvidence", `标定输入单位 ${data.calibration.input_unit}，平滑 ${data.calibration.envelope_tau_ms} ms。Q₀₅ ${data.calibration.q_low.toFixed(3)}，Q₉₅ ${data.calibration.q_high.toFixed(3)}。`);
  set("diagnostics", JSON.stringify(data.diagnostics, null, 2));
  set("protocol", JSON.stringify({protocol:data.plan, graph:data.graph, validation:data.validation}, null, 2));
  set("runId", `${data.run_id} · ${n(data.artifact_count)} 个冻结试次文件 · UTC ${data.created_utc.slice(0, 16).replace("T", " ")}`+
    (data.compute_seconds ? ` · 本机计算 ${Math.round(data.compute_seconds)} s` : ""));
  [
    ["channel_counts_matched", "窗内逐通道计数匹配"], ["outside_events_shared", "窗外事件复用"],
    ["pressure_paired", "配对声压相同"], ["identical_events_within_network_pairs", "网络对照同一输入"],
    ["topology_invariants", "重连不变量检查"], ["zero_input_stable", "零事件无放电"]
  ].forEach(([key, label]) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = `${data.validation[key] ? "通过" : "未通过"} · ${label}`;
    $("validationChips").append(chip);
  });

  function chart(rows, metric) {
    const svg = $("effectChart"), [label, units, scale] = metrics[metric];
    const paired = rows.map(row => data.paired.filter(r => byKey(r, row)).map(r => r[metric] * scale));
    const values = rows.flatMap((r, i) => [r.ci95_low * scale, r.ci95_high * scale, ...paired[i]]);
    const min = Math.min(0, ...values), max = Math.max(0, ...values);
    const rough = (max - min || 2) / 5;
    const power = 10 ** Math.floor(Math.log10(rough));
    const interval = ([1, 2, 5, 10].find(v => v * power >= rough) ?? 10) * power;
    const minTick = Math.floor(min / interval) - 1, maxTick = Math.ceil(max / interval) + 1;
    const width = 690, height = 96 + Math.max(1, rows.length) * 57, left = 70, right = 155;
    const x = value => left + (width - left - right) *
      (value / interval - minTick) / (maxTick - minTick);
    svg.replaceChildren(); svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svgNode(svg, "title", {id:"chartTitle"}, `配对效应图，${label}`);
    svgNode(svg, "desc", {id:"chartDescription"}, "横轴为条件之间的差值。竖线为零差异，浅色点为逐种子差值，青色线段为均值区间。");
    svgNode(svg, "text", {x:left, y:22, fill:"#c6d9e0", "font-size":13}, `${label}的差值（${units}）`);
    for (let tick = minTick; tick <= maxTick; tick++) {
      const val = tick * interval, xpos = x(val);
      svgNode(svg, "line", {x1:xpos, x2:xpos, y1:39, y2:height-45,
        stroke:!tick ? "#cdb588" : "#2f4552", "stroke-dasharray":!tick ? "4 3" : "0"});
      svgNode(svg, "text", {x:xpos, y:height-25, fill:"#a7bfcb", "text-anchor":"middle", "font-size":12},
              Number(val.toPrecision(4)).toLocaleString("zh-CN"));
    }
    rows.forEach((row, i) => {
      const y = 64 + 57 * i;
      svgNode(svg, "text", {x:left-10, y:y+4, fill:"#e4eff3", "font-size":13, "text-anchor":"end"}, `${row.ipi_ms} ms`);
      paired[i].forEach((v, k) => svgNode(svg, "circle", {cx:x(v), cy:y + ((k % 7) - 3) * 3,
        r:2.7, fill:"#9ec0cd", opacity:.76}));
      const ciLeft = x(row.ci95_low * scale), ciRight = x(row.ci95_high * scale);
      svgNode(svg, "line", {x1:ciLeft, x2:ciRight, y1:y, y2:y, stroke:"#72e2d2", "stroke-width":3});
      [ciLeft, ciRight].forEach(pos => svgNode(svg, "line", {x1:pos, x2:pos, y1:y-5, y2:y+5, stroke:"#72e2d2", "stroke-width":2}));
      svgNode(svg, "circle", {cx:x(row.mean*scale), cy:y, r:5, fill:"#72e2d2", stroke:"#0c1721", "stroke-width":1.5});
      svgNode(svg, "text", {x:width-right+12, y:y+4, fill:"#b9d6df", "font-size":12},
        `${sign(row.mean * scale)} [${sign(row.ci95_low * scale)}, ${sign(row.ci95_high * scale)}]`);
    });
  }

  function renderEffect() {
    const c = $("contrast").value, m = $("metric").value, prev = $("gain").value;
    const all = data.contrasts.filter(r => r.contrast === c && r.metric === m);
    const gains = [...new Set(all.map(r => r.w0_mv))].sort((a,b) => a-b);
    setOptions($("gain"), gains.map(g => [g, g + " mV"]), gains.includes(+prev) ? prev : data.plan.w0_mv);
    $("gain").disabled = gains.length < 2;
    const rows = all.filter(r => r.w0_mv === +$("gain").value).sort((a,b) => a.ipi_ms-b.ipi_ms);
    set("contrastDescription", contrasts[c][1]);
    const body = $("effectsTable"); body.replaceChildren();
    rows.forEach(r => {
      const row = body.insertRow(), k = metrics[m][2];
      td(row, r.ipi_ms); td(row, r.n, true); td(row, sign(r.mean*k), true);
      td(row, sign(r.ci95_low*k), true); td(row, sign(r.ci95_high*k), true);
    });
    chart(rows, m);
  }
  setOptions($("contrast"), Object.entries(contrasts).map(([k,v]) => [k, v[0]]));
  setOptions($("metric"), Object.entries(metrics).map(([k,v]) => [k, v[0]]));
  ["contrast","metric","gain"].forEach(id => $(id).addEventListener("change", renderEffect));
  renderEffect();
  for (const ipi of data.plan.ipi_ms) {
    const count = timing => {
      const selected = data.trials.filter(r => r.ipi_ms === ipi && r.source === "mechanical" &&
        r.timing === timing && r.topology === "original" && r.w0_mv === data.plan.w0_mv);
      return selected.reduce((sum,r) => sum + r.input_stimulus_events,0)/selected.length;
    };
    const term = document.createElement("dt"), item = document.createElement("dd");
    term.textContent = `IPI ${ipi} ms`;
    item.textContent = `${n(Math.round(count("raw")))} → ${n(Math.round(count("matched")))}`;
    $("inputCounts").append(term,item);
  }

  let running = false, token;
  async function request(path, body) {
    const response = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json","X-Workbench-Token":token}, body:JSON.stringify(body)} : undefined);
    const payload = await response.json();
    if (!response.ok) throw Error(payload.error || "本地服务返回错误");
    return payload;
  }
  async function replay(trial) {
    if (!online || running) return;
    running = true; renderTrials(); set("replayStatus", "验证冻结输入，排队生成完整记录…");
    try {
      token = token || (await request("/api/session")).token;
      const job = await request("/api/replay-study", {run_id:data.run_id, trial_id:trial.trial_id});
      let state;
      do {
        await new Promise(resolve => setTimeout(resolve, 450));
        state = await request("/api/job/" + job.job);
      } while (["queued","running"].includes(state.state));
      if (state.state !== "complete") throw Error(state.message || "试次回放失败");
      const target = "/?experiment=" + encodeURIComponent(state.experiment) + "&stage=activity";
      set("replayStatus", "冻结放电逐行一致。正在打开单次工作台…");
      location.assign(target);
    } catch (err) {
      set("replayStatus", err.message);
    } finally {
      running = false; renderTrials();
    }
  }
  function renderTrials() {
    const seed = +$("trialSeed").value, ipi = +$("trialIpi").value,
      timing = $("trialTiming").value, topo = $("trialTopology").value;
    const selected = data.trials.filter(row => row.seed === seed && row.ipi_ms === ipi &&
      (!timing || row.timing === timing) && (!topo || row.topology === topo));
    const tbody = $("trialTable"); tbody.replaceChildren();
    for (const record of selected) {
      const tr = tbody.insertRow();
      td(tr, timingLabels[record.timing]);
      td(tr, record.source === "flat" ? "平坦参考" : "机械支路"); td(tr, topologyLabels[record.topology]);
      td(tr, record.w0_mv.toFixed(2), true); td(tr, n(record.input_stimulus_events), true);
      td(tr, n(record.downstream_stimulus_spikes), true);
      const digest = td(tr, record.input_sha256.slice(0, 12));
      digest.title = record.input_sha256;
      if (online) {
        const cell = tr.insertCell(), button = document.createElement("button");
        button.type = "button"; button.textContent = "核验并回放";
        button.setAttribute("aria-label", `核验并回放 ${record.trial_id}`);
        button.disabled = running || record.timing === "zero";
        button.addEventListener("click", () => replay(record));
        cell.append(button);
      }
    }
    set("trialCount", `显示 ${selected.length} 条，完整批次 ${data.trial_count} 条。`);
    if (selected.length === 0) set("trialCount", "此筛选条件没有试次。请放宽时间或拓扑筛选。");
  }
  const query = new URLSearchParams(location.search);
  setOptions($("trialSeed"), data.plan.trial_seeds.map(seed => [seed, seed]), query.get("seed"));
  setOptions($("trialIpi"), data.plan.ipi_ms.map(ipi => [ipi, ipi+" ms"]), query.get("ipi") || data.plan.reference_ipi_ms);
  setOptions($("trialTiming"), [["","全部"], ...Object.entries(timingLabels)], query.get("timing") || "matched");
  setOptions($("trialTopology"), [["","全部"], ...Object.entries(topologyLabels)], query.get("topology"));
  ["trialSeed","trialIpi","trialTiming","trialTopology"].forEach(id => $(id).addEventListener("change",renderTrials));
  renderTrials();

  function exportData(name, type, contents) {
    const url = URL.createObjectURL(new Blob([contents], {type}));
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = name; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  function csv(rows) {
    const fields = Object.keys(rows[0]);
    const escaped = value => value == null ? "" : '"' + String(value).replaceAll('"','""') + '"';
    return fields.join(",") + "\n" + rows.map(row => fields.map(key => escaped(row[key])).join(",")).join("\n");
  }
  $("downloadTrials").onclick = () => exportData("trials.csv", "text/csv;charset=utf-8", csv(data.trials));
  $("downloadEffects").onclick = () => exportData("paired_effects.csv", "text/csv;charset=utf-8", csv(data.contrasts));
  $("downloadDifferences").onclick = () => exportData("paired_seed_differences.csv", "text/csv;charset=utf-8", csv(data.paired));
  $("downloadProtocol").onclick = () => exportData("protocol.json", "application/json", JSON.stringify(data.plan, null, 2));
  $("offlineDownload").href = "/api/study-export/" + encodeURIComponent(data.run_id);
  if (!online) {
    document.querySelectorAll("[data-online-only],[data-online-link]").forEach(el => { el.hidden = true; });
    $("offlineLabel").hidden = false;
    set("replayDescription", "离线报告可筛选、读图和下载记录。完整电压和形态回放需要本地工作台服务。");
  }
  document.documentElement.dataset.ready = "true";
})();
