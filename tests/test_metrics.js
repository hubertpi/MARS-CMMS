const M = require('../mars/web/metrics.js');
function assert(ok,msg='assertion failed'){if(!ok)throw new Error(msg)}
function near(a,b){assert(Math.abs(a-b)<1e-8,`Expected ${b}, got ${a}`)}
const ctx={loc:'A',type:'Corrective',cat:'Equipment',assigned:'Tech',due:'2026-12-04',created:'2026-12-01'};
const c=(labor,down,extra={})=>({laborMinutes:labor,unplannedDowntime:down>0,downtimeMinutes:down,assetId:1,reportContext:ctx,...extra});
const task=(id,changes={})=>({id,loc:'A',assetId:1,status:'Completed',completed:'2026-12-04',due:'2026-12-04',type:'Corrective',cat:'Equipment',assigned:'Tech',...changes});
const asset={id:1,name:'Machine',loc:'A',status:'Active',weeklyOperatingHours:70,statsSince:'2026-12-01'};
const state={settings:{priorityNames:['High','On Hold']},assets:[asset,{id:2,name:'Unconfigured',loc:'A',status:'Active'}],tasks:[
 task(1,{completion:c(30,120),completionHistory:[{completed:'2026-12-02',completion:c(10,60)}]}),
 task(2,{completed:'2026-12-05',completion:c(20,0,{reportContext:{...ctx,type:'Preventive'}})}),
 task(3,{status:'Open',priority:2,due:'2026-12-01',completed:'',assetId:null}),
 task(4,{status:'Open',loc:'B',due:'2026-12-01',completed:'',assetId:null}),
 task(5,{completed:'2026-11-30',completion:c(10,60)}),
 task(6,{status:'Open',loc:'A',due:'2026-12-01',completed:'',assetId:null,used:[{qty:2,unitCost:3,usedDate:'2026-12-05',loc:'A'},{qty:1}]}),
 ],inventory:[{qty:12,price:60,pack:6,min:3,loc:'A'}],prs:[{loc:'A',date:'2026-12-04',status:'Ordered',lines:[{qty:4,price:20}]}]};
const period={loc:'A',from:'2026-12-01',to:'2026-12-07',today:'2026-12-07',warning:3};
let r=M.report(state,period);
assert(r.completions===3&&r.workOrders===2&&r.work.completedNow===2,'count each completion, not each WO twice');
assert(r.work.held===1&&r.work.overdue===1,'held work is never overdue');
assert(r.laborMinutes===60&&r.downtimeMinutes===180&&r.incidents===2);
assert(r.planned===1&&r.unplanned===2);
near(r.onTimePct,200/3);
near(r.averageDowntimeMinutes,90);
const a=r.assets.find(x=>x.id===1);
near(a.scheduledMinutes,4200);near(a.uptimeMinutes,4020);near(a.availabilityPct,4020/4200*100);near(a.mtbfMinutes,2010);
assert(r.assets.find(x=>x.id===2).availabilityPct===null);
assert(r.fleet.covered===1&&r.fleet.total===2);near(r.fleet.downtimePct,180/4200*100);near(r.fleet.meanUptimeMinutes,4020);
near(r.inventory.estimatedStockValue,120);near(r.inventory.estimatedUsageValue,6);
assert(r.inventory.undatedUsage===1&&r.purchases.estimatedRequestedValue===80);
state.tasks.push(task(7,{completion:null}));
r=M.report(state,period);
assert(r.assets.find(x=>x.id===1).availabilityPct===null,'do not infer missing downtime as zero');
state.tasks.pop();
let partial=M.assetReliability({...asset,statsSince:'2026-12-05'},M.events(state.tasks),period.from,period.to);
near(partial.scheduledMinutes,1800);near(partial.uptimeMinutes,1800);assert(partial.mtbfMinutes===null);
const tooMuch=M.assetReliability({...asset,weeklyOperatingHours:1},M.events(state.tasks),period.from,period.to);
assert(tooMuch.availabilityPct===null&&tooMuch.uptimeMinutes===null,'no negative uptime');
const moved=task(8,{loc:'B',completion:c(10,30)});
state.tasks.push(moved);r=M.report(state,period);assert(r.incidents===3,'stable historical completion location');
assert(M.validDay('2026-02-30')===false&&M.validDay('2026-02-28')===true);
console.log('Reporting calculations passed: period, reopened work, missing data, hold, operating coverage, stock/usage and purchase estimates.');

// Exact overlapping intervals count once in per-asset reliability.
const exact = [
 {day:'2026-12-04',downtime:60,downtimeStart:'2026-12-04T12:00:00Z',downtimeEnd:'2026-12-04T13:00:00Z'},
 {day:'2026-12-04',downtime:60,downtimeStart:'2026-12-04T12:30:00Z',downtimeEnd:'2026-12-04T13:30:00Z'}
];
const union=M.assetReliability(asset,exact,period.from,period.to);
near(union.uptimeMinutes,4110);
assert(union.overlapAdjusted && union.reliabilityIncidents===1);
near(union.mttrProxyMinutes,90);
