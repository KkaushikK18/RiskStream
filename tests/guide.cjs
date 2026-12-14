/* Exercise the actual guide controller without an API or browser. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('src/riskstream/console/control.html','utf8');
const script = html.split('<script>')[1].split('</script>')[0];
new Function(script);
const elements = {};
function $(id) {
  assert.ok(html.includes('id="'+id+'"'), id);
  return elements[id] ??= {
    focus(){}, prepend(){}, append(){}, addEventListener(){},
    click(){ if(!this.disabled)this.onclick?.() },
    close(){this.open=false}, showModal(){this.open=true}
  };
}
const ctx = {
  $, user:{role:'viewer'}, busy:false, source:{readyState:1},
  job:{scenario_id:'cs_test',split:'val',count:1024,offset:0,counters:{committed:0,relayed:0}},
  clockState:null,clockBusy:false,clockStale:false,activePrediction:null,releaseData:null,
  labBase:null,report:null,releaseTab:'live',fmt:String,percent:String,window:{scrollTo(){}},
  stopWalk(){},clearInterval(){},setInterval(){},inspect(){ $('inspect').showModal() },
  restoreLab(){ctx.restored=true},openPerformance(){ $('performance').showModal() },
  setMonitoringView(){},renderReleaseTab(){}
};
$('traceClock').onclick=()=>$('clockDialog').showModal();
$('releaseNav').onclick=()=>$('releases').showModal();
vm.createContext(ctx);
vm.runInContext(script.slice(script.indexOf('const targetPayment='),script.lastIndexOf("switchMode('single');")),ctx);
const next=()=>{ctx.guideTick();$('guideNext').click()};
const at=n=>assert.equal($('guideProgress').value,n);
ctx.job.offset=746;
ctx.guideSetup();
assert.equal($('guideNew').hidden,true);
assert.equal($('guideReuse').disabled,true);
ctx.job.offset=0;
ctx.guideSetup();
$('guideReuse').click();
next();at(1);
ctx.job.counters.committed=1024;
$('guidePause').click();next();at(1);
$('guidePause').click();next();at(2);
next();at(2);
ctx.activePrediction={decision:'REVIEW',role:'champion',fraud_probability:.38};
next();at(3);
ctx.report={};next();at(4);
ctx.labBase={partial:true};next();at(4);
ctx.labBase.partial=false;next();at(5);
assert.ok(ctx.restored);
next();at(6);
for(const elapsed_s of [0,3600,7200,86400]){
  ctx.clockState={elapsed_s};next();at(6);
}
ctx.clockState.elapsed_s=2592000;
ctx.clockStale=true;next();at(6);
ctx.clockStale=false;next();at(7);
$('guidePrev').click();at(6);
assert.equal(ctx.clockState.elapsed_s,2592000);
next();next();at(8);
next();at(9);
ctx.releaseData={rehearsal:{}};
next();at(10);
assert.match($('guideSource').textContent,/RECORDED/);
next();at(11);next();at(12);next();
assert.equal($('guideBar').hidden,true);
assert.equal($('releaseDataset').disabled,false);
const offline=fs.readFileSync('docs/console/prototype.html','utf8');
assert.match(offline,/RECORDED DEMO/);
assert.doesNotMatch(offline,/fetch\(|EventSource|<script src|<link /);
const control=()=>({style:{},setAttribute(){},click(){this.onclick()},querySelector(){return {focus(){}}}});
const ui=Object.fromEntries([...offline.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],control()]));
ui.threshold.value=2;
ui.times.children=Array.from({length:5},control);
const offlineDocument={
  getElementById:id=>ui[id],
  querySelectorAll:selector=>selector==='[data-go]'?[]:Array.from({length:4},control)
};
vm.runInNewContext(offline.split('<script>')[1].split('</script>')[0],{document:offlineDocument});
assert.equal(ui.reviews.textContent,'24 of 1,024');
ui.threshold.value=7;ui.threshold.oninput();assert.match(ui.decision.textContent,/APPROVE/);
ui.threshold.value=1;ui.threshold.oninput();assert.equal(ui.reviews.textContent,'52 of 1,024');
for(const [i,count] of [7,8,9,22,32].entries()){
  ui.times.children[i].click();
  assert.equal(ui.labels.textContent,count+' / 1,024');
  assert.equal(ui.result.textContent,i>=2?'Fraud':'Unknown');
}
ui.reset.click();
assert.equal(ui.result.textContent,'Unknown');
assert.equal(ui.reviews.textContent,'24 of 1,024');
console.log('Guided navigation, evidence gates, forward-only clock and standalone fallback passed.');
