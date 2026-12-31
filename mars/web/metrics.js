/* MARS reporting: derived figures from persisted work and inventory history.
   No fabricated runtime, repair dates, purchase spend or historical completion details. */
(function (root) {
  'use strict';
  const DAY = 86400000;
  const validDay = s => typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) &&
    Number.isFinite(Date.parse(s)) && new Date(s).toISOString().slice(0,10) === s;
  const shiftDay = (s,n) => new Date(Date.parse(s)+n*DAY).toISOString().slice(0,10);
  const inPeriod = (s,from,to) => validDay(s) && s>=from && s<=to;
  const mins = n => typeof n === 'number' && Number.isFinite(n) && n>=0 ? n : null;
  const rate = (n,d) => d>0 ? 100*n/d : null;
  const sum = (arr,key) => arr.reduce((s,x)=>s+(x[key]??0),0);
  const planned = new Set(['Preventive','Routine','Inspection']);
  const unplanned = new Set(['Corrective','Work request']);
  function events(tasks) {
    const out=[];
    for (const t of tasks) {
      const records=[...(Array.isArray(t.completionHistory)?t.completionHistory:[])];
      if (t.status==='Completed') records.push({completed:t.completed,completion:t.completion});
      for (const r of records) {
        if (!r || !validDay(r.completed)) continue;
        const c=r.completion;
        const ctx=c?.reportContext;
        const labor=mins(c?.laborMinutes);
        const downtime=c?.unplannedDowntime===false && c?.downtimeMinutes===0?0:
          c?.unplannedDowntime===true && mins(c?.downtimeMinutes)>0?c.downtimeMinutes:null;
        out.push({taskId:t.id,day:r.completed,assetId:c && Object.hasOwn(c,'assetId')?c.assetId:(t.assetId??null),
          assetName:c?.assetName||t.asset||'',loc:ctx?.loc??t.loc,type:ctx?.type??t.type,cat:ctx?.cat??t.cat,
          assigned:ctx?.assigned??t.assigned,due:validDay(ctx?.due)?ctx.due:null,
          created:validDay(ctx?.created)?ctx.created:null,labor,downtime,notes:c?.notes||''});
      }
    }
    return out;
  }
  function totals(records) {
    const tracked=records.filter(x=>x.downtime!==null);
    const failures=tracked.filter(x=>x.downtime>0);
    const labor=records.filter(x=>x.labor!==null);
    const due=records.filter(x=>x.due!==null);
    const plannedN=records.filter(x=>planned.has(x.type)).length;
    const unplannedN=records.filter(x=>unplanned.has(x.type)).length;
    const withLead=records.filter(x=>x.created && x.created<=x.day);
    return {completions:records.length,workOrders:new Set(records.map(x=>x.taskId)).size,
      planned:plannedN,unplanned:unplannedN,other:records.length-plannedN-unplannedN,
      laborMinutes:sum(labor,'labor'),laborCount:labor.length,downtimeMinutes:sum(failures,'downtime'),
      downtimeCount:tracked.length,incidents:failures.length,
      averageDowntimeMinutes:failures.length?sum(failures,'downtime')/failures.length:null,
      onTimeCount:due.filter(x=>x.day<=x.due).length,dueCount:due.length,
      onTimePct:rate(due.filter(x=>x.day<=x.due).length,due.length),
      averageCloseDays:withLead.length?withLead.reduce((n,x)=>n+(Date.parse(x.day)-Date.parse(x.created))/DAY,0)/withLead.length:null,
      closeDateCount:withLead.length};
  }
  function assetReliability(asset,records,from,to) {
    const result={coverageFrom:null,coverageTo:null,scheduledMinutes:null,uptimeMinutes:null,
      availabilityPct:null,mtbfMinutes:null,mttrProxyMinutes:null,reliabilityIncidents:null,reason:'Set expected operating hours and tracking start date.'};
    const weekly=asset.weeklyOperatingHours;
    if (typeof weekly!=='number'||!Number.isFinite(weekly)||weekly<=0||weekly>168||!validDay(asset.statsSince))return result;
    if (asset.status==='Retired')return {...result,reason:'Retired asset; operating coverage is unknown.'};
    const start=asset.statsSince>from?asset.statsSince:from;
    if(start>to)return {...result,reason:'Tracking starts after this period.'};
    const covered=records.filter(x=>inPeriod(x.day,start,to));
    const t=totals(covered);
    const expected=((Date.parse(to)-Date.parse(start))/DAY+1)*weekly*60/7;
    const base={...result,coverageFrom:start,coverageTo:to,scheduledMinutes:expected,
      reliabilityIncidents:t.incidents,mttrProxyMinutes:t.averageDowntimeMinutes};
    if(t.downtimeCount!==t.completions)return {...base,reason:'Some covered completions lack downtime records.'};
    if(t.downtimeMinutes>expected)return {...base,reason:'Logged downtime exceeds estimated scheduled hours.'};
    const uptime=expected-t.downtimeMinutes;
    return {...base,uptimeMinutes:uptime,availabilityPct:rate(uptime,expected),
      mtbfMinutes:t.incidents?uptime/t.incidents:null,reason:''};
  }
  function report(state,{from,to,loc='All buildings',today=to,warning=3}={}) {
    if(!validDay(from)||!validDay(to)||from>to)throw new Error('Invalid reporting period');
    const matches=x=>loc==='All buildings'||x.loc===loc;
    const allEvents=events(state.tasks);
    const selected=allEvents.filter(x=>matches(x)&&inPeriod(x.day,from,to));
    const work=state.tasks.filter(matches);
    const active=work.filter(t=>t.status!=='Completed');
    const held=t=>['on hold','waiting'].includes(String(t.status||'').toLowerCase())||
      String(state.settings?.priorityNames?.[t.priority-1]||'').trim().toLowerCase()==='on hold';
    const due=active.filter(t=>!held(t)&&validDay(t.due));
    const groups=(key,rows=selected)=>[...new Set(rows.map(x=>x[key]||'Unspecified'))].sort().map(label=>
      ({label,...totals(rows.filter(x=>(x[key]||'Unspecified')===label))}));
    const assets=state.assets.filter(matches).map(a=>{
      // Reliability uses all recorded work for that asset, even after a building move.
      const records=allEvents.filter(x=>x.assetId===a.id&&inPeriod(x.day,from,to));
      const r=assetReliability(a,records,from,to);
      return {id:a.id,name:a.name,loc:a.loc,...totals(records),...r};
    }).sort((a,b)=>a.name.localeCompare(b.name));
    const eligible=assets.filter(a=>a.availabilityPct!==null);
    const expected=sum(eligible,'scheduledMinutes'),uptime=sum(eligible,'uptimeMinutes');
    const inventory=state.inventory.filter(matches);
    const unitCost=i=>mins(i.price)>0 && mins(i.pack)>0 ? i.price/i.pack:null;
    const usage=state.tasks.flatMap(t=>(t.used||[]).map(u=>({...u,loc:u.loc??t.loc}))).filter(matches);
    const datedUsage=usage.filter(u=>inPeriod(u.usedDate,from,to));
    const request=state.prs.filter(p=>matches(p)&&inPeriod(p.date,from,to));
    return {from,to,work:{open:active.length,held:active.filter(held).length,
        overdue:due.filter(t=>t.due<today).length,dueSoon:due.filter(t=>t.due>=today&&t.due<=shiftDay(today,warning)).length,
        inProgress:active.filter(t=>t.status==='In progress'&&!held(t)).length,
        created:work.filter(t=>inPeriod(t.created,from,to)).length,completedNow:work.filter(t=>t.status==='Completed'&&inPeriod(t.completed,from,to)).length},
      ...totals(selected),byType:groups('type'),byCategory:groups('cat'),byAssignee:groups('assigned'),assets,
      fleet:{covered:eligible.length,total:assets.length,scheduledMinutes:expected||null,uptimeMinutes:eligible.length?uptime:null,availabilityPct:rate(uptime,expected),downtimePct:rate(expected-uptime,expected),meanUptimeMinutes:eligible.length?uptime/eligible.length:null},
      inventory:{items:inventory.length,low:inventory.filter(i=>i.min>0&&i.qty<i.min).length,
        estimatedStockValue:inventory.reduce((n,i)=>n+(unitCost(i)??0)*i.qty,0),
        pricedItems:inventory.filter(i=>unitCost(i)!==null).length,
        usageEntries:datedUsage.length,undatedUsage:usage.filter(u=>!validDay(u.usedDate)).length,
        pricedUsage:datedUsage.filter(u=>mins(u.unitCost)!==null).length,
        estimatedUsageValue:datedUsage.reduce((n,u)=>n+(mins(u.unitCost)??0)*(mins(u.qty)??0),0)},
      purchases:{requests:request.length,active:state.prs.filter(p=>matches(p)&&!['Received','Cancelled'].includes(p.status)).length,
        received:request.filter(p=>p.status==='Received').length,
        estimatedRequestedValue:request.filter(p=>p.status!=='Cancelled').flatMap(p=>p.lines||[]).reduce((n,l)=>n+(mins(l.qty)??0)*(mins(l.price)??0),0)}};
  }
  const api={report,events,totals,shiftDay,assetReliability,validDay};
  if(typeof module==='object'&&module.exports)module.exports=api;
  else root.MarsMetrics=api;
})(globalThis);
