// Browser smoke test against a real-assets local service, without new dependencies.
const fs = require("node:fs");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const root = process.env.MECHANISM_QA_OUT;
const bundle = process.env.MECHANISM_QA_BUNDLE;
const base = process.env.MECHANISM_APP_URL || "http://127.0.0.1:8767";
const port = Number(process.env.MECHANISM_DEBUG_PORT || 9231);

async function run() {
  if (!root || !bundle) throw Error("Set MECHANISM_QA_OUT and MECHANISM_QA_BUNDLE");
  fs.mkdirSync(root, {recursive:true});
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  let page;
  for (let i = 0; i < 100 && !page; i++) {
    try {
      page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(p => p.type === "page");
    } catch {}
    if (!page) await pause(150);
  }
  if (!page) throw Error("No isolated browser via CDP");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject) => { ws.onopen = resolve; ws.onerror = reject; });
  const running = new Map(), errors = [], tests = [];
  let id = 0;
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id) {
      const wait = running.get(m.id); running.delete(m.id);
      if (wait) m.error ? wait.reject(Error(JSON.stringify(m.error))) : wait.resolve(m.result);
    } else if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails);
  };
  const command = (method, params = {}) => new Promise((resolve,reject) => {
    running.set(++id,{resolve,reject}); ws.send(JSON.stringify({id,method,params}));
  });
  const evalPage = async (expression, options) => {
    const r = await command("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true,...options});
    if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };
  async function waitFor(expression) {
    for (let i = 0; i < 240; i++) {
      let pass;
      try { pass = await evalPage(expression); } catch {}
      if (pass) return;
      await pause(250);
    }
    throw Error("Page wait timed out: " + expression + " URL: " + await evalPage("location.href"));
  }
  async function check(name, condition, detail) {
    tests.push({name, pass:Boolean(condition), detail});
    if (!condition) throw Error(name + " " + JSON.stringify(detail));
  }
  async function device(width, height) {
    await command("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:false});
  }
  async function photo(name) {
    const result = await command("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
    fs.writeFileSync(path.join(root,name),Buffer.from(result.data,"base64"));
  }
  async function upload(id, name) {
    const {result} = await command("Runtime.evaluate",{expression:`document.getElementById("${id}")`});
    await command("DOM.setFileInputFiles",{objectId:result.objectId,files:[path.join(bundle,name)]});
  }
  await command("Page.enable"); await command("Runtime.enable"); await command("DOM.enable");
  await device(1440,1150);
  await command("Page.navigate",{url:base+"/study"});
  await waitFor("location.pathname === '/study' && document.documentElement.dataset.ready === 'true'");
  let r = await evalPage(`(() => {const d=JSON.parse(document.getElementById("studyData").textContent);
      return {trials:d.trial_count,cells:d.graph.cells,edges:d.graph.edges,seeds:d.plan.trial_seeds.length,
        primary:d.contrasts.filter(x=>x.primary).length,checks:Object.values(d.validation).every(Boolean),
        shortcutNodes:d.graph.discovery_distance_disagreements,
        secondary:document.getElementById("comparisonStatement").textContent, source:d.evidence.kind};})()`);
  await check("verified results with real topology and explicit mechanical source",r.trials===336 && r.cells===265 &&
    r.edges===6535 && r.seeds===12 && r.primary===1 && r.checks && r.source==="demo_transfer" &&
    r.shortcutNodes===45 && r.secondary.includes("+43.0"),r);
  const studyRun = await evalPage('JSON.parse(document.getElementById("studyData").textContent).run_id');
  await photo("study_overview.png");
  r = await evalPage(`(() => {const get=i=>document.getElementById(i);
      get("contrast").value="mechanical_vs_flat"; get("contrast").dispatchEvent(new Event("change"));
      get("metric").value="input_stimulus_events"; get("metric").dispatchEvent(new Event("change"));
      return {metric:get("chartTitle").textContent,rows:get("effectsTable").rows.length,
        note:get("contrastDescription").textContent,gain:get("gain").disabled};})()`);
  await check("chart filter updates stated estimand, unit and numeric table",r.rows===3&&r.gain&&r.metric.includes("感觉输入")&&r.note.includes("压力"),r);
  await device(390,840); await pause(300);
  r = await evalPage("({width:document.documentElement.scrollWidth, viewport:innerWidth, ready:document.documentElement.dataset.ready})");
  await check("study layout fits a 390 px viewport",r.width<=r.viewport+1 && r.ready==="true",r);
  await photo("study_mobile.png");
  await device(1440,1050);
  r = await evalPage(`(() => {const d=JSON.parse(document.getElementById("studyData").textContent);
      const get=i=>document.getElementById(i), rec=d.trials.find(t=>t.seed===+get("trialSeed").value&&t.ipi_ms===+get("trialIpi").value&&
        t.topology==="stratified"&&t.timing==="matched"&&t.w0_mv===d.plan.w0_mv);
      get("trialTopology").value="stratified";get("trialTopology").dispatchEvent(new Event("change"));
      return {trial:rec.trial_id,hash:rec.input_sha256,spikes:rec.network_spikes,rows:get("trialTable").rows.length};})()`);
  await check("frozen run filters by event manipulation and graph",r.rows===3&&r.trial.includes("stratified"),r);
  const expected = r;
  await evalPage(`document.querySelector('button[aria-label="核验并回放 ${expected.trial}"]').click()`);
  await waitFor("location.pathname==='/' && !!new URLSearchParams(location.search).get('experiment') && Boolean(window.WORKBENCH_READY)");
  r = await evalPage(`({study:R.replay.study_id,trial:R.replay.trial_id,exact:R.replay.exact_spikes_verified,
      hash:R.event_sha256,spikes:R.network_spikes,coverage:B.skeletons.length,voltage:R.voltage_mv.length,
      badge:$('evidenceReplayText').textContent,window:R.analysis_window_ms,
      shortest:B.nodes.filter(n=>n.shortest_original_hops!==n.hop).length,
      ret:$('evidenceReplay').querySelector('a').getAttribute('href')})`);
  await check("study replay recomputes a matched stratified trial with identical frozen spikes and events",
    r.study===studyRun&&r.trial===expected.trial&&r.exact&&r.hash===expected.hash&&r.spikes===expected.spikes&&
    r.coverage===265&&r.voltage===265&&r.window.join(",")==="200,800"&&r.shortest===45&&r.ret.includes(studyRun)&&
    r.ret.includes("topology=stratified"), r);
  await evalPage("window.scrollTo(0,0)"); await pause(400); await photo("replayed_trial_workbench.png");
  await evalPage("$('mechanical').value='transfer';mechanicalMode();");
  await upload("transferFile","transfer.csv"); await upload("transferSource","source.json");
  await upload("transferCalibration","calibration.json");
  r = await evalPage("(async()=>{await submitMechanics('transfer');return {cached:inputsForMechanics.transfer,status:$('status').textContent,enabled:!$('kind').disabled}})()");
  await check("browser accepts evidence-rich complex transfer and leaves stimulus adjustable",
    r.cached?.kind==="analytic_reference"&&r.cached.band_hz[1]===5000&&r.enabled,r);
  r = await evalPage(`(async()=>{await runExperiment();return {kind:R.mechanical_evidence?.kind,mode:R.parameters.mechanical,
      diagnostic:R.mechanical_evidence?.quality?.unsupported_pressure_energy_fraction,unit:R.encoder_input?.unit,
      status:$('status').textContent,quality:!$('mechanicalQuality').hidden,label:$('evidenceMechanics').textContent};})()`);
  await check("browser runs actual Brian2 after converting imported complex response",
    r.kind==="analytic_reference"&&r.mode==="transfer"&&r.diagnostic<1e-9&&r.unit==="m/s"&&r.quality,r);
  await evalPage("$('mechanical').value='imported';mechanicalMode();");
  await upload("femFile","response.h5"); await upload("calibrationFile","calibration.json");
  r = await evalPage("(async()=>{await submitMechanics('imported');await runExperiment();return {source:R.mechanical_evidence?.kind,mode:R.parameters.mechanical,status:$('status').textContent,frozen:$('frequency_hz').disabled}})()");
  await check("time-series import also runs and keeps the uploaded source wave fixed",
    r.source==="analytic_reference"&&r.mode==="imported"&&r.frozen,r);
  r = await evalPage(`(async()=>{$('mechanical').value='direct';mechanicalMode();await runExperiment();return {kind:R.mechanical_evidence?.kind,
      display:$('evidenceInput').textContent,disabled:$('mechanicalTrace').disabled,values:R.trace.stapes_m_s.some(x=>x!==0)};})()`);
  await check("acoustic baseline passes Pa without reporting fabricated velocities",
    r.kind==="direct_acoustic"&&r.display.startsWith("Pa")&&r.disabled&&!r.values,r);
  r = await evalPage(`(async()=>{const event=R.event_sha256;
      $('uncertain_sign').value='0';await runExperiment();
      const nx=R.edges.filter(e=>B.nodes[e[0]].nt==='glutamate');
      return {sign:R.config.snn.uncertain_sign,edges:nx.length,zero:nx.every(e=>e[2]===0),input:R.event_sha256===event};})()`);
  await check("uncertain transmitter sign can be zeroed without changing sensory input",
    r.sign===0&&r.edges>0&&r.zero&&r.input,r);
  const offline = path.join(root,"mechanism_study_offline.html");
  const downloaded = await fetch(base+"/api/study-export/"+studyRun);
  if (!downloaded.ok) throw Error("Offline export failed " + downloaded.status);
  fs.writeFileSync(offline,await downloaded.text());
  await command("Page.navigate",{url:pathToFileURL(offline).href});
  await waitFor("location.protocol === 'file:' && document.documentElement.dataset.ready === 'true'");
  r = await evalPage(`({offline:!document.getElementById("offlineLabel").hidden,
      controls:document.querySelectorAll('#trialTable button').length,
      chart:document.querySelector('#effectChart circle')!==null,export:!document.getElementById("downloadTrials").disabled})`);
  await check("self-contained offline report retains filters, plot and CSV with replay visibly absent",
    r.offline&&r.controls===0&&r.chart&&r.export,r);
  await command("Page.navigate",{url:base+"/research"});
  await waitFor("location.pathname === '/research' && Boolean(window.RESEARCH_READY)");
  r=await evalPage(`({trials:D.trials.length,leftIntact:!frame.getAttribute('src')})`);
  await check("historical 65-run research remains available separately",r.trials===65&&r.leftIntact,r);
  await check("no uncaught application exceptions",errors.length===0,errors);
  fs.writeFileSync(path.join(root,"browser_qa.json"),JSON.stringify({tests},null,2));
  console.log(JSON.stringify({passed:tests.length, tests},null,2));
  ws.close();
}
run().catch(e=>{ console.error(e); process.exit(1); });
