/* Evidence state and mechanics import for the single-experiment workbench. */
const mechanicsLabels={
  demo_transfer:'演示机械响应', direct_acoustic:'声学直通 · Pa',
  flat_reference:'锚定平坦增益 · 对照', external_time_series:'外部时域响应 · 待核查',
  external_fem:'外部 FEM · 待独立验证', measured_transfer:'外部测量 · 待核查',
  analytic_reference:'解析参考 · 软件核验'
};
const inputsForMechanics={imported:null,transfer:null};
const milliseconds=r=>r.analysis_window_ms||[1000*(r.config.fixed_input.onset_s??.2),1000*(r.config.fixed_input.offset_s??(r.duration_ms/1000-.2))];
const inferredMechanics=r=>r.mechanical_evidence?.kind||({
  demo:'demo_transfer',direct:'direct_acoustic',flat:'flat_reference',imported:'external_time_series'
}[r.parameters.mechanical]||'external_time_series');
const directMechanics=r=>inferredMechanics(r)==='direct_acoustic';
const pct=x=>(x*100).toFixed(2)+'%';
const formatMs=x=>Number(x.toFixed(2));
const isNumber=value=>typeof value==='number'&&Number.isFinite(value);
const fileBound=(id,max)=>{
  const file=$(id).files[0];
  if(!file)throw Error('请选择完整的机械响应、来源和标定文件。');
  if(file.size>max)throw Error(file.name+' 超出导入大小限制。');
  return file;
};
function showMechanicalSummary(){
  const [onset,offset]=milliseconds(R).map(formatMs);
  const source=R.mechanical_evidence||{kind:inferredMechanics(R),model_id:R.mechanical_source};
  const [label,block]=[$('mechanicalBadge'),$('mechanicalQuality')];
  label.textContent=mechanicsLabels[source.kind]||'机械数据';
  $('evidenceMechanics').textContent=label.textContent;
  $('evidenceWindow').textContent=onset+'–'+offset+' ms';
  $('evidenceInput').textContent=(R.encoder_input?.unit||(directMechanics(R)?'Pa':'m/s'))+' → 无量纲包络 → 感觉事件';
  $('evidenceReplay').hidden=!R.replay;
  if(R.replay){
    const timing=({matched:'计数匹配',uniform:'等数均匀时序',raw:'原始编码'})[R.replay.timing];
    $('evidenceReplayText').textContent='已逐行核对冻结放电 · '+timing+' · '+R.replay.trial_id;
    const query=new URLSearchParams({run:R.replay.study_id,seed:R.replay.seed,ipi:R.replay.ipi_ms,
      timing:R.replay.timing,topology:R.replay.topology});
    $('evidenceReplay').querySelector('a').href='/study?'+query.toString()+'#trials';
  }
  const fit=R.calibration_evidence?.evidence_status;
  const fitLabel=({training_declared:'训练文件哈希已记录',software_reference:'演示参考标定',
    legacy_quantiles_unverified:'旧标定缺训练证据',frozen_mechanics_study:'批次冻结标定'})[fit]||'既有共享标定';
  $('sourceInfo').textContent=(R.parameters.rms_match_pa!=null?'等 RMS 声源 · ':'分析窗口 · ')+
    onset+'–'+offset+' ms'+(isNumber(R.features.stimulus_rms_pa)?' · RMS '+R.features.stimulus_rms_pa.toFixed(4)+' Pa':'')+
    (R.parameters.mechanical==='imported'?' · 使用文件中的输入波形':'');
  $('mechanicalInfo').textContent=source.model_id+' · '+fitLabel;
  const quality=source.quality;
  block.hidden=!quality;
  if(quality){
    const band=quality.usable_band_hz||[];
    $('qualityStats').textContent=`频带 ${band.join('–')} Hz；压力频谱带宽损失 ${pct(quality.unsupported_pressure_energy_fraction)}；最大频率间距 ${quality.largest_frequency_step_hz} Hz。`;
    const pre=Math.max(quality.tm_pre_record_energy_fraction,quality.stapes_pre_record_energy_fraction);
    const post=Math.max(quality.tm_post_record_energy_fraction,quality.stapes_post_record_energy_fraction);
    $('qualityLimits').textContent=`两条响应中的最大窗前能量 ${pct(pre)}，最大窗后能量 ${pct(post)}。`+
      ((pre>.01||post>.01)?' 建议检查相位参考、频率采样间距或延长记录。':' 这些数值用于检查数值支持范围。')+
      ' 外部模型需独立物理核验。';
  }
  $('mechanicalTrace').disabled=directMechanics(R);
  $('evidenceCalibration').textContent=fitLabel;
}
function configureImportMode(){
  const mode=$('mechanical').value;
  const timed=mode==='imported', frequency=mode==='transfer';
  $('importPanel').hidden=!timed;
  $('transferPanel').hidden=!frequency;
  $('mechanicalHint').textContent=({
    demo:'使用演示传递函数，OpenEar 几何只供观察。',
    direct:'绕过机械层。编码器读取单点声压 Pa。',
    flat:'零相位增益锚定演示支路的 250 Hz 幅值。两支路共享标定。',
    imported:'时域 HDF5 锁定声压与机械波形。可修改编码与网络参数。',
    transfer:'用导入的复传递函数转换当前声源。切换声源后重新检查频带和分析窗口。'
  })[mode];
  const cached=inputsForMechanics[mode];
  $('importState').hidden=!(timed||frequency);
  $('importState').textContent=cached
    ? '已就绪 · '+cached.version+(frequency?' · '+cached.band_hz.join('–')+' Hz':' · '+cached.duration_s.toFixed(3)+' s')
    : '请导入数据及对应的冻结标定';
  if(timed&&$('rmsEnabled').checked)$('rmsEnabled').checked=false;
  $('rmsEnabled').disabled=timed;
  $('rmsTarget').disabled=timed||!$('rmsEnabled').checked;
  for(const id of ['kind','frequency_hz','ipi_ms','modulation_hz','wav'])$(id).disabled=timed;
  $('amplitude_pa').disabled=timed||$('rmsEnabled').checked;
}
async function submitMechanics(mode){
  const button=$(mode==='imported'?'importFEM':'importTransfer');
  button.disabled=true;
  try{
    let body;
    if(mode==='imported'){
      const response=fileBound('femFile',20*1024*1024), cal=fileBound('calibrationFile',100*1024);
      const bytes=new Uint8Array(await response.arrayBuffer()),parts=[];
      for(let i=0;i<bytes.length;i+=16000)parts.push(String.fromCharCode(...bytes.subarray(i,i+16000)));
      body={hdf5:btoa(parts.join('')),calibration:JSON.parse(await cal.text())};
    }else{
      const curve=fileBound('transferFile',8*1024*1024), source=fileBound('transferSource',64*1024),
            cal=fileBound('transferCalibration',100*1024);
      body={csv:await curve.text(),source:JSON.parse(await source.text()),calibration:JSON.parse(await cal.text())};
    }
    const result=await request(mode==='imported'?'/api/import-fem':'/api/import-transfer',body);
    inputsForMechanics[mode]=result;
    configureImportMode();
    setDraft(true,'ear');
    status('已核验格式并冻结导入 · '+result.version+
      (result.calibration_status==='legacy_quantiles_unverified'?'。旧标定未声明单位或训练来源。':'。点击“重新仿真”应用。'));
  }catch(err){status(err.message,true)}
  finally{button.disabled=false;}
}
$('importFEM').onclick=()=>submitMechanics('imported');
$('importTransfer').onclick=()=>submitMechanics('transfer');
for(const [mode,ids] of Object.entries({imported:['femFile','calibrationFile'],
                                      transfer:['transferFile','transferSource','transferCalibration']})){
  ids.forEach(id=>$(id).addEventListener('change',()=>{
    inputsForMechanics[mode]=null;configureImportMode();setDraft(true,'ear');
  }));
}
if(window.WORKBENCH_OFFLINE){
  document.querySelectorAll('[data-online-only]').forEach(node=>node.hidden=true);
  $('importTransfer').disabled=true;
}
