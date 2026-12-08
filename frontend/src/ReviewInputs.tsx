import {useState} from "react";
import {Data, Submit, label} from "./forecast";
import {ContractorChoice} from "./ContractorChoice";

function Field({title,value,onChange,type="text"}:{title:string,value:any,onChange:(v:string)=>void,type?:string}) {
  return <label>{title}<input type={type} value={value??""} onChange={e=>onChange(e.target.value)}/></label>;
}
function Select({title,value,options,onChange}:{title:string,value:any,options:string[],onChange:(v:string)=>void}) {
  return <label>{title}<select value={value??""} onChange={e=>onChange(e.target.value)}>
    <option value="">Unconfirmed</option>{options.map(x=><option key={x} value={x}>{label(x)}</option>)}</select></label>;
}
const optionalNumber=(v:string)=>v===""?null:Number(v);
const money=["hardware","conductor_removal","foundation_removal","construction","right_of_way","other","contracting"];
function MaterialForm({item,set}:{item:Data,set:(m:Data)=>void}) {
  const field=(k:string,v:any)=>set({...item,[k]:v});
  return <div className="fields">
    {["name","supplier","specification"].map(k=><Field key={k} title={label(k)} value={item[k]} onChange={v=>field(k,v)}/>)}
    <Field title="Strand count" value={item.strands} type="number" onChange={v=>field("strands",optionalNumber(v))}/>
    <Select title="Procurement status" value={item.status||"unknown"} options={["unknown","not ordered","reserved","ordered","in stock"]} onChange={v=>field("status",v||"unknown")}/>
    <Field title="Commitment or verification source" value={item.commitment} onChange={v=>field("commitment",v)}/>
    {[["delivery","Verified on-site delivery"],["order_date","Actual order"],["need_by","Earlier fixed need-by"],["earliest_initiation","Earliest procurement initiation"]].map(([k,n])=><Field key={k} title={n} type="date" value={item[k]} onChange={v=>field(k,v||null)}/>)}
    <Field title="Project lead time (weeks)" type="number" value={item.lead_weeks} onChange={v=>field("lead_weeks",optionalNumber(v))}/>
    <Field title="Lead time source" value={item.lead_source} onChange={v=>field("lead_source",v)}/>
    <Field title="Lead time verified on" type="date" value={item.lead_as_of} onChange={v=>field("lead_as_of",v||null)}/>
  </div>;
}
export function ReviewInputs({view,submit,close,section}:{view:Data,submit:Submit,close:()=>void,section:"all"|"materials"|"conductor"}) {
  const [p,setP]=useState<Data>(()=>{
    const project=structuredClone(view.project);
    if(section==="conductor" && project.conductor.applicable==null)project.conductor.applicable=true;
    return project;
  });
  const [choice,setChoice]=useState("");
  const [replacement,setReplacement]=useState<Data>({name:"",specification:""});
  const [allowance,setAllowance]=useState<Data>({});
  const [err,setErr]=useState("");
  const update=(k:string,v:any)=>setP(previous=>({...previous,[k]:v}));
  const c=p.conductor, ref=view.context?.rules.conductor;
  const conductor=(k:string,v:any)=>update("conductor",{...c,[k]:v});
  const updateOption=(i:number,k:string,v:any)=>conductor("options",c.options.map((o:Data,j:number)=>j===i?{...o,[k]:v}:o));
  const material=(i:number,m:Data)=>update("materials",p.materials.map((x:Data,j:number)=>j===i?m:x));
  const dirty=Object.keys(p).filter(k=>JSON.stringify(p[k])!==JSON.stringify(view.project[k]));
  async function save(){
    if(!dirty.length){close();return;}
    if(await submit("edit",Object.fromEntries(dirty.map(k=>[k,p[k]]))))close();
  }
  return <section className="editor"><header><h3>Review inputs</h3><button onClick={close}>Close</button></header>
    <ContractorChoice value={p.contracted_engineering} onChange={v=>update("contracted_engineering",v)}/>
    <details open={section==="all"}><summary>Project and milestones</summary><div className="fields">
      {["project_type","scope","terrain","permitting"].map(k=><Field key={k} title={label(k)} value={p[k]} onChange={v=>update(k,v)}/>)}
      <Field title="Construction start" type="date" value={p.construction_start} onChange={v=>update("construction_start",v)}/>
      <Field title="Construction finish for closeout (optional)" type="date" value={p.construction_finish} onChange={v=>update("construction_finish",v||null)}/>
      <Field title="Affected locations" type="number" value={p.affected_locations} onChange={v=>update("affected_locations",optionalNumber(v))}/>
      <Field title="Line miles" type="number" value={p.line_miles} onChange={v=>update("line_miles",optionalNumber(v))}/>
      <Field title="Scope of work" value={p.scope} onChange={v=>update("scope",v)}/>
      <Field title="Permitting requirements" value={p.permitting} onChange={v=>update("permitting",v||null)}/>
      <Select title="Outage required" value={p.outage_required==null?"":p.outage_required?"yes":"no"} options={["yes","no"]} onChange={v=>update("outage_required",v===""?null:v==="yes")}/>
      <Field title="Outage phases" value={p.outage_phases} onChange={v=>update("outage_phases",v||null)}/>
      <Field title="Interface complexity" value={p.interface_complexity} onChange={v=>update("interface_complexity",v||null)}/>
      <Select title="Complexity" value={p.complexity} options={["standard","high","very_high"]} onChange={v=>update("complexity",v||null)}/>
      <Select title="Confirmed work type" value={p.interface} options={["transmission","distribution","distribution_fiber"]} onChange={v=>update("interface",v||null)}/>
      {[["target_ifc","External IFC"],["permitting_deadline","Permit deadline"]].map(([k,n])=><Field key={k} title={n} type="date" value={p[k]} onChange={v=>update(k,v||null)}/>)}
      <details><summary>Project-specific design deadlines</summary>
        {["30%","60%"].map(k=><Field key={k} title={k+" design deadline"} type="date" value={p.reviewed_design_deadlines?.[k]} onChange={v=>{
          const dates={...p.reviewed_design_deadlines}; if(v) dates[k]=v; else delete dates[k]; update("reviewed_design_deadlines",dates);}}/>)}
        <Field title="Engineering basis for design deadlines" value={p.design_deadline_basis} onChange={v=>update("design_deadline_basis",v)}/></details>
      <details><summary>Preferred design timing</summary>
        {["30%","60%"].map(phase=>{
          const pref=p.design_preferences?.[phase]??"auto";
          const set=(choice:string)=>{const prefs={...p.design_preferences};if(choice==="auto")delete prefs[phase];else prefs[phase]=choice;update("design_preferences",prefs);};
          return <div key={phase}><label>{phase} scheduling preference<select value={["auto","continue","target"].includes(pref)?pref:"date"} onChange={e=>set(e.target.value==="date"?(view.context.guardrails?.milestones.find((m:Data)=>m.phase.startsWith(phase))?.target??p.construction_start):e.target.value)}>
            <option value="auto">Agent recommendation</option><option value="continue">Continue after preceding work</option><option value="target">Use internal target</option><option value="date">Request a finish date</option></select></label>
            {!["auto","continue","target"].includes(pref)&&<Field title={phase+" preferred finish"} value={pref} type="date" onChange={v=>set(v||"auto")}/>}</div>;
        })}</details>
    </div></details>
    <details open={section==="materials"||view.status==="blocked"||undefined}><summary>Materials and procurement</summary>
      {p.materials.map((m:Data,i:number)=><fieldset key={i}><legend>{m.name||"New material"}</legend><MaterialForm item={m} set={x=>material(i,x)}/>
        <button onClick={()=>update("materials",p.materials.filter((_:any,j:number)=>j!==i))}>Remove material</button></fieldset>)}
      <button onClick={()=>update("materials",[...p.materials,{name:"",status:"unknown"}])}>Add material</button>
      <label className="check"><input type="checkbox" checked={p.material_scope_confirmed} onChange={e=>update("material_scope_confirmed",e.target.checked)}/>I have reviewed the required material scope.</label>
    </details>
    {ref && <details open={section==="conductor"||undefined}><summary>Conductor assessment</summary>
      <p>{view.context.conductor.applicable==null ? "Start with the required amps and rating season. Save to calculate the screen and compare candidates." : view.context.conductor_finding}</p><div className="fields">
      <Select title="Assessment applies" value={c.applicable==null?"":c.applicable?"yes":"no"} options={["yes","no"]} onChange={v=>conductor("applicable",v===""?null:v==="yes")}/>
      <Select title="Baseline conductor material" value={c.current_material} options={p.materials.map((m:Data)=>m.name).filter(Boolean)} onChange={v=>conductor("current_material",v)}/>
      <Select title="Rating season" value={c.season} options={["summer","winter"]} onChange={v=>conductor("season",v||null)}/>
      <Field title="Required amps" type="number" value={c.amps} onChange={v=>conductor("amps",optionalNumber(v))}/>
      <Select title={ref.prescreen} value={c.prescreen} options={["yes","no"]} onChange={v=>conductor("prescreen",v||null)}/>
      {ref.questions.map((q:Data)=><Select key={q.row} title={q.question} value={c.answers[q.row]??view.context.conductor.answers[q.row]} options={["yes","no","na"]} onChange={v=>{const a={...c.answers};if(v)a[q.row]=v;else delete a[q.row];conductor("answers",a);}}/>)}
      <Select title="Engineer screening override" value={c.override} options={["go","no_go"]} onChange={v=>conductor("override",v||null)}/>
      <Field title="Override reason" value={c.reason} onChange={v=>conductor("reason",v)}/>
    </div>
    {!!view.context.conductor.rating_matches.length&&<details><summary>Workbook conductors meeting the required rating</summary><p>{view.context.conductor.rating_matches.join(", ")}</p></details>}
    <label className="check"><input type="checkbox" checked={c.workbook_geometry??false} onChange={e=>conductor("workbook_geometry",e.target.checked)}/>Use the workbook geometry of three wire lengths per route mile for candidates without a reviewed length.</label>
    {c.options.map((o:Data,i:number)=><fieldset key={i}><legend>Candidate {i+1}</legend>
      <Select title="Workbook specification" value={o.name} options={Array.from(new Set([o.name,...Object.keys(ref.catalog)])).filter(Boolean)} onChange={v=>updateOption(i,"name",v)}/>
      <Field title="Reviewed length at the catalog price (ft, bundle-feet for bundled options)" value={o.wire_length_ft} type="number" onChange={v=>updateOption(i,"wire_length_ft",optionalNumber(v))}/>
      <details><summary>Structure quantities and other costs</summary><div className="fields">
        {Object.keys(ref.structures).map(k=><Field key={k} title={k} value={o.structures?.[k]} type="number" onChange={v=>{const x={...o.structures};if(v)x[k]=Number(v);else delete x[k];updateOption(i,"structures",x);}}/>)}
        <button onClick={()=>updateOption(i,"structures",{})}>Confirm no structure work</button>
        {money.map(k=><Field key={k} title={label(k)+" ($)"} value={o.costs?.[k]} type="number" onChange={v=>{const x={...o.costs};if(v)x[k]=Number(v);else delete x[k];updateOption(i,"costs",x);}}/>)}
      </div></details><button onClick={()=>conductor("options",c.options.filter((_:any,j:number)=>j!==i))}>Remove candidate</button></fieldset>)}
      <button onClick={()=>conductor("options",[...c.options,{name:""}])}>Compare a candidate</button>
      {!!view.context.conductor.tied_financial_candidates?.length&&<p>Equal normalized cost · {view.context.conductor.tied_financial_candidates.join(", ")}</p>}
      {view.context.conductor.financial_preference&&<p>Financial preference · {view.context.conductor.financial_preference}</p>}
      {view.context.conductor.candidates.map((r:Data)=><p key={r.name}><strong>{r.name}</strong> · {r.eligible===true?"Meets rating":r.eligible===false?"Below required rating":"Rating pending"}.
        {r.total!=null&&<> Estimated cost ${r.total.toLocaleString("en-US",{maximumFractionDigits:2})}. Unit cost {r.unit_cost.toFixed(4)} $M/mile/kA.</>}
        {!!r.missing.length&&<> Needed: {r.missing.join(", ")}.</>}</p>)}
      {!!view.context.conductor.approvable.length && <fieldset><legend>Approve a conductor change</legend>
        <Select title="Assessed option" value={choice} options={view.context.conductor.approvable} onChange={v=>{setChoice(v);setReplacement({name:v,specification:v});setAllowance({});}}/>
        {choice&&<><MaterialForm item={replacement} set={setReplacement}/>
        {/\b(ACCC|ACCR)\b/i.test(choice)&&<div className="fields">
          <Field title="Locations requiring advanced conductor review" type="number" value={allowance.locations} onChange={v=>setAllowance({...allowance,locations:optionalNumber(v)})}/>
          <Field title="Reviewed hours per applicable location" type="number" value={allowance.hours_per_location} onChange={v=>setAllowance({...allowance,hours_per_location:optionalNumber(v)})}/>
          <Field title="Engineering basis for conductor hours" value={allowance.basis} onChange={v=>setAllowance({...allowance,basis:v})}/>
        </div>}
        <button disabled={!!dirty.length} onClick={async()=>{if(await submit("approve_conductor",{candidate:choice,material:replacement,allowance:Object.keys(allowance).length?allowance:null}))close();}}>Approve this specification</button></>}
      </fieldset>}
    </details>}
    <details><summary>Schedule, workload and risks</summary><div className="fields">
      {["engineers","reviewers"].map(k=><Field key={k} title={"Available "+k} type="number" value={p[k]} onChange={v=>update(k,optionalNumber(v))}/>)}
      <Field title="Internal engineering hours available for this project" type="number" value={p.available_engineering_hours} onChange={v=>update("available_engineering_hours",optionalNumber(v))}/>
      <Field title="Staff available from" type="date" value={p.available_from} onChange={v=>update("available_from",v||null)}/>
      {[["engineering_allocation","Engineering"],["qc_allocation","Independent QC"]].map(([k,n])=>
        <label key={k}>{n} availability (% of workweek)<input type="number" min="1" max="100" value={Math.round((p[k]??1)*100)}
          onChange={e=>update(k,Number(e.target.value)/100)}/></label>)}
      <label>Approved holidays (one ISO date per line)<textarea defaultValue={p.holidays?.join("\n")} onChange={e=>update("holidays",e.target.value.split(/\s+/).filter(Boolean))}/></label>
      <button onClick={()=>update("holidays",[])}>Confirm no holiday exclusions</button>
      {(view.plan?.proposal.tasks??[]).map((t:Data)=><div key={t.id}><Field title={t.name+" (reviewed hours)"} value={p.phase_hours?.[t.id]} type="number" onChange={v=>{const x={...p.phase_hours};if(v)x[t.id]=Number(v);else delete x[t.id];update("phase_hours",x);}}/>
        <small>{t.phase} · {t.hours==null?"Effort pending":(p.phase_hours?.[t.id]!=null?"Reviewed":"Proposed")+" effort "+t.hours+" h"}. {t.rationale}</small></div>)}
      {view.plan?.proposal.tasks.every((t:Data)=>t.hours!=null) && <button onClick={()=>update("phase_hours",Object.fromEntries(view.plan.proposal.tasks.map((t:Data)=>[t.id,t.hours])))}>
        Use these proposed task hours</button>}
      <details><summary>Project hours range and confidence (optional)</summary>
        {["low","high"].map(k=><Field key={k} title={k==="low"?"Low project hours":"High project hours"} type="number" value={p.workload_range?.[k]} onChange={v=>update("workload_range",{...p.workload_range,[k]:optionalNumber(v)})}/>)}
        <Field title="Engineer confidence assessment" value={p.workload_range?.confidence} onChange={v=>update("workload_range",{...p.workload_range,confidence:v})}/>
        <Field title="Evidence or basis for the estimate" value={p.workload_range?.basis} onChange={v=>update("workload_range",{...p.workload_range,basis:v})}/>
        {p.workload_range && <button onClick={()=>update("workload_range",null)}>Clear estimate</button>}</details>
      <Field title="Reviewed additional hours" value={p.hour_adjustments.reviewed} type="number" onChange={v=>{const adjustments={...p.hour_adjustments};if(v)adjustments.reviewed=Number(v);else delete adjustments.reviewed;update("hour_adjustments",adjustments);}}/>
      <Field title="Basis and scope of additional hours" value={p.adjustment_basis} onChange={v=>update("adjustment_basis",v)}/>
      <details><summary>Reviewed outage cost estimate (optional)</summary>
        <Field title="ICE estimate in USD" type="number" value={p.ice_cost_usd} onChange={v=>update("ice_cost_usd",optionalNumber(v))}/>
        <Field title="ICE source and outage scenario" value={p.ice_basis} onChange={v=>update("ice_basis",v)}/></details>
    </div></details>
    {err&&<p role="alert">{err}</p>}<button className="primary" onClick={()=>save().catch(e=>setErr(String(e)))}>Save and recalculate</button>
    {view.plan&&!dirty.length&&<button onClick={async()=>{if(await submit("reforecast",{}))close();}}>Reforecast from saved inputs</button>}
  </section>;
}

