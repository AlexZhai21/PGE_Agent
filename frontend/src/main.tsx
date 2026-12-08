import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { ArrowUp, FileText, Menu, Paperclip, Plus, SlidersHorizontal, X } from "lucide-react";
import { Data, Submit, request, describe, label } from "./forecast";
import { Inspector } from "./Inspector";
import { ContractorChoice } from "./ContractorChoice";
import { ReviewInputs } from "./ReviewInputs";
import { ContextReview } from "./ContextReview";
import "./style.css";

function Confirmation({view,submit}:{view:Data,submit:Submit}) {
  const citedLabels:Record<string,string>={aa_risks:"Documented AA risk",aa_critical_paths:"Documented AA critical path",aa_timing_constraints:"Documented design timing constraint"};
  const [start,date]=useState(view.project.construction_start||"");
  const [count,locations]=useState(String(view.project.affected_locations??""));
  const [scope,type]=useState(view.project.project_type||"");
  const askScope=view.events[0]?.output?.scope!=="supported";
  const [completeScope,confirmScope]=useState(false);
  const [engineers,setEngineers]=useState("");
  const [reviewers,setReviewers]=useState("");
  const [contracted,setContracted]=useState<boolean|null>(view.project.contracted_engineering??null);
  const facts:Data[]=view.facts;
  const choices=facts.filter(f=>view.reviewable_facts?.includes(f.evidence_id));
  const [selected,select]=useState<string[]>(()=>choices.filter(f=>
    (["scope","terrain","project_name","project_number","voltage_kv","line_miles","permitting"].includes(f.field)||f.field in citedLabels)
    && ["Local model proposal","OpenAI synthetic AA reader proposal"].includes(f.reason)
    && (f.field in citedLabels||!facts.some(other=>other.field===f.field && other.value!==f.value))
  ).map(f=>f.evidence_id));
  const citations=facts.filter(f=>["construction_start","affected_locations","circuit_structures"].includes(f.field));
  const materials = Array.from(new Set([...view.project.materials.map((m:Data)=>m.name), ...choices.filter(f=>f.field==="materials" && selected.includes(f.evidence_id)).map(f=>String(f.value))]));
  return <form className="prompt" onSubmit={e=>{e.preventDefault();void submit("confirm",{construction_start:start,affected_locations:Number(count),...(scope!==view.project.project_type?{project_type:scope}:{}),transmission_scope_confirmed:askScope,reviewed_fact_ids:selected,material_scope_confirmed:completeScope,
      ...(engineers!==""?{engineers:Number(engineers)}:{}), ...(reviewers!==""?{reviewers:Number(reviewers)}:{}),
      ...(contracted!=null?{contracted_engineering:contracted}:{})});}}>
    {view.project.circuit_structures!=null&&<p>The AA lists <b>{view.project.circuit_structures} circuit structures</b>. Confirm how many locations this project affects.</p>}
    <div className="fields"><label>Construction start<input required type="date" value={start} onChange={e=>date(e.target.value)}/></label>
      <label>Affected locations<input required type="number" min="1" step="1" value={count} onChange={e=>locations(e.target.value)}/></label>
      {askScope&&<label>Project work type<input value={scope} onChange={e=>type(e.target.value)}/></label>}</div>
    {askScope&&<label className="check"><input required type="checkbox"/>I confirm this forecast covers transmission-line work.</label>}
    {!!citations.length&&<details><summary>Source for the intake values</summary>{citations.map(f=><p key={f.evidence_id}>{label(f.field)} · <a href={`/api/sessions/${view.id}/aa#page=${f.page}`} target="_blank" rel="noreferrer">Page {f.page}</a><br/>{f.original_text}</p>)}</details>}
    {!!choices.length&&<fieldset><legend>Choose additional AA facts to use</legend>{choices.map(f=><label key={f.evidence_id} className="check"><input type="checkbox" checked={selected.includes(f.evidence_id)} onChange={e=>select(e.target.checked?[...selected,f.evidence_id]:selected.filter(id=>id!==f.evidence_id))}/><span>{citedLabels[f.field]??(label(f.field)+" · "+String(f.value))} · <a href={`/api/sessions/${view.id}/aa#page=${f.page}`} target="_blank" rel="noreferrer">Page {f.page}</a><br/>{f.original_text}</span></label>)}</fieldset>}
    <details><summary>Material scope and available staff (optional)</summary>
      <p>{materials.length ? "Long-lead materials in this forecast: "+materials.join(", ") : "No long-lead materials identified."}</p>
      <label className="check"><input type="checkbox" checked={completeScope} onChange={e=>confirmScope(e.target.checked)}/>This is the complete long-lead material scope.</label>
      <div className="fields"><label>Available engineers<input type="number" min="0" step="1" value={engineers} onChange={e=>setEngineers(e.target.value)}/></label>
        <label>Available independent QC reviewers<input type="number" min="0" step="1" value={reviewers} onChange={e=>setReviewers(e.target.value)}/></label></div>
      <ContractorChoice value={contracted} onChange={setContracted}/>
    </details>
    <a href={`/api/sessions/${view.id}/aa`} target="_blank" rel="noreferrer">Open original AA</a>
    <button className="primary">Confirm and create forecast</button></form>;
}

function App() {
  const [view,setView]=useState<Data|null>(null),[projects,list]=useState<Data[]>([]);
  const [file,attach]=useState<File|null>(null),[text,write]=useState(""),[busy,working]=useState("");
  const [hostedAvailable,setHostedAvailable]=useState(false),[synthetic,setSynthetic]=useState(false);
  const [checkingFile,checkFile]=useState(false);
  useEffect(()=>{
    let active=true;
    setSynthetic(false);
    if(!file){checkFile(false);return;}
    checkFile(true);
    void (async()=>{
      const digest=await crypto.subtle.digest("SHA-256",await file.arrayBuffer());
      const hex=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
      const config=await request("chat-config?digest="+hex);
      if(active){setHostedAvailable(config.available);setSynthetic(config.available&&config.synthetic_read);}
    })().catch(()=>{}).finally(()=>{if(active)checkFile(false);});
    return ()=>{active=false;};
  },[file]);
  useEffect(()=>{void request("chat-config").then(c=>setHostedAvailable(c.available)).catch(()=>setHostedAvailable(false));},[]);
  const [error,fail]=useState(""),[edit,review]=useState<false | "all" | "materials" | "conductor">(false),[nav,sidebar]=useState(window.innerWidth>760);
  const [dev,inspect]=useState(localStorage.getItem("forecast.developer")==="on");
  const picker=useRef<HTMLInputElement>(null),end=useRef<HTMLDivElement>(null);
  const refresh=()=>request("sessions").then(list);
  async function open(id:string,rev?:number) {
    try{fail("");const v=await request("sessions/"+id+(rev?"?revision="+rev:""));setView(v);review(false);attach(null);write("");location.hash=rev?id+"/"+rev:id;if(window.innerWidth<760)sidebar(false);}
    catch(e){fail((e as Error).message);}
  }
  useEffect(()=>{void refresh().catch(e=>fail(String(e)));const [id,revision]=location.hash.slice(1).split("/");if(id)void open(id,Number(revision)||undefined);},[]);
  useEffect(()=>{end.current?.scrollIntoView({behavior:"smooth",block:"end"});},[view?.revision,view?.id,busy]);
  function reset(){setView(null);location.hash="";write("");attach(null);review(false);fail("");}
  async function handle(activity:string,run:()=>Promise<Data>){
    working(activity);fail("");
    try{const result=await run();setView(result);location.hash=result.id;attach(null);write("");await refresh();return true;}
    catch(e){fail((e as Error).message);return false;}
    finally{working("");}
  }
  const submit:Submit=async(action,values,message="")=>{
    if(!view)return false;
    return handle(action==="chat" && view.chat_model ? "Reading your question and the current forecast…" : action==="accept"?"Saving approval…":"Calculating and preparing your forecast…",()=>request("sessions/"+view.id+"/"+action,{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:view.revision,values,message})}));
  };
  function send(){
    if(busy||checkingFile)return;
    if(file){void handle("Reading the AA…",()=>request("upload?filename="+encodeURIComponent(file.name)+(synthetic?"&synthetic_chat=1&synthetic_read=1":""),{method:"POST",headers:{"Content-Type":"application/pdf"},body:file}));return;}
    if(text.trim()&&view){void submit("chat",{},text.trim());}
  }
  const historical=view&&view.revision!==view.latest;
  const findings:string[]=view?.plan?.schedule.findings??view?.context?.unknowns??[];
  const assessment=view?.plan?.schedule.material_assessment??view?.context?.material_assessment;
  const materialMiss=["infeasible","conditional_miss"].includes(assessment?.status);
  const unresolved=(view?.context?.materials??[]).filter((m:Data)=>!["confirmed","conditional"].includes(m.status)).map((m:Data)=>m.name+" · "+m.status+" procurement");
  const url=view?`/api/sessions/${view.id}/pdf/${view.revision}`:"";
  return <div className="shell">{nav&&<aside className="sidebar"><div className="brand"><span className="mark">T</span>T-Line Forecast</div>
    <button disabled={!!busy} className="new" onClick={reset}><Plus size={16}/> New forecast</button>
    <h4>Recent projects</h4><nav>{projects.map(p=><button key={p.id} disabled={!!busy} className={p.id===view?.id?"active":""} onClick={()=>void open(p.id)}>{p.name}</button>)}</nav>
    <button className="settings" onClick={()=>{inspect(!dev);localStorage.setItem("forecast.developer",dev?"off":"on");}}><SlidersHorizontal size={16}/>Developer mode <b>{dev?"On":"Off"}</b></button></aside>}
    <main><header className="bar"><button title="Toggle sidebar" aria-label="Toggle sidebar" onClick={()=>sidebar(!nav)}><Menu size={19}/></button><span>Forecast Assistant</span>
      {view&&<select aria-label="Forecast revision" value={view.revision} disabled={!!busy} onChange={e=>void open(view.id,Number(e.target.value))}>
        {Array.from({length:view.latest},(_,i)=><option key={i} value={i+1}>Revision {i+1}</option>)}</select>}</header>
    <div className={"body"+(!view?" landing":"")}><div className="thread">
    {!view?<div className="welcome"><h1>What project are we forecasting today?</h1><p>Upload an AA to get started.</p></div>:
    <><h1>{view.name}</h1>{view.messages.map((m:Data,i:number)=><div className={"message "+m.role} key={i}>{m.text}</div>)}
      {!!view.warnings?.length&&<details><summary>AA review notes ({view.warnings.length})</summary>{view.warnings.map((s:string)=><p key={s}>{s}</p>)}</details>}
      <fieldset disabled={!!busy||!!historical} className="actions">
      {view.status==="confirmation"&&<Confirmation key={view.id} view={view} submit={submit}/>}
      {view.context&&<>
        {materialMiss&&<div className="finding" role="status"><b>{assessment.status==="infeasible"?"Requested construction date is infeasible":"The current procurement plan misses construction readiness"}</b><p>{assessment.summary}</p></div>}
        {view.pending_change && <form className="prompt" key={view.pending_change.id} onSubmit={e=>{
          e.preventDefault(); const source = new FormData(e.currentTarget).get("source");
          void submit("confirm_change",{id:view.pending_change.id,source});}}>
          <h3>Proposed change</h3>
          {view.pending_change.changes.map((c:Data)=><p key={c.material+c.field}>{c.material} {label(c.field)} → <b>{label(c.value)}</b></p>)}
          {view.pending_change.changes.some((c:Data)=>["delivery","order_date"].includes(c.field))&&
            <label>Order or delivery confirmation source<input name="source" required/></label>}
          <button className="primary">Apply and recalculate</button>
          <button type="button" onClick={()=>void submit("dismiss_change",{id:view.pending_change.id})}>Keep current inputs</button></form>}
        {view.context.blockers.length>0&&<div className="finding">{view.context.materials.filter((m:Data)=>["blocked","clarify"].includes(m.status)).map((m:Data)=><p key={m.name}><b>{m.name}</b> · Initiate by {describe(m.initiate_by)}. Required on site {m.need_by}. {m.fixed_need_conflict?"An earlier fixed need-by also requires resolution.":"Earliest construction "+describe(m.earliest_construction)+"."}</p>)}</div>}
        {view.pdf_hash&&<div className="document"><FileText size={26}/><div><b>Project forecast PDF</b><small>{view.status==="accepted"?"Approved":"Draft"} · Revision {view.revision}</small>
          <small>{view.plan?.mode==="Offline planning scenario"
            ? (view.plan.attempts?.length ? "Offline plan · model proposal unavailable" : "Offline plan · calculated without an LLM")
            : view.plan?.mode ? "Agent-authored plan · "+view.plan.mode : "Planner information unavailable"}</small>
          </div><a href={url} target="_blank" rel="noreferrer">Open PDF</a><a href={url+"?download=1"}>Download</a></div>}
        {view.plan?.schedule.review_action&&<div className="finding">{view.plan.schedule.review_action}</div>}
        {!edit && <details key={view.id+"/"+view.revision} open={view.status==="blocked"||view.status==="context"||undefined}><summary>See calculations and refine inputs</summary>
          <ContextReview context={view.context} schedule={view.plan?.schedule} submit={submit} review={review}/></details>}
        {!!(findings.length+unresolved.length)&&<details><summary>Open forecast conditions ({findings.length+unresolved.length})</summary><ul>{[...findings,...unresolved].map((x,i)=><li key={i}>{x}</li>)}</ul></details>}
        {view.context.conductor.recommendation&&<p>Recommended conductor · {view.context.conductor.recommendation}</p>}
        <div className="buttons">{!edit&&<button onClick={()=>review("all")}>Review inputs</button>}
        {!edit&&view.context.conductor.applicable&&!view.context.conductor.selected&&<button onClick={()=>review("conductor")}>Continue conductor assessment</button>}
        {view.status==="context"&&<button disabled={!!edit || !!view.pending_change} onClick={()=>void submit("generate",{})}>
          {view.context.conductor.recommendation && !view.context.conductor.selected ? "Keep current specification and create PDF" : "Create forecast PDF"}</button>}
        {view.plan&&!view.plan.schedule.risk_register&&!historical&&<button disabled={!!edit||!!view.pending_change} onClick={()=>void submit("reforecast",{})}>Reforecast with current scheduling and risk checks</button>}
        {view.status==="draft"&&<button disabled={!view.plan?.schedule.risk_register||!!edit||!!view.pending_change||!!findings.length||!!unresolved.length||materialMiss||assessment?.status==="unknown"} title="Accept this revision and its stated forecast assumptions" onClick={()=>void submit("accept",{pdf_hash:view.pdf_hash})}>Approve this PDF</button>}</div>
        {edit&&<ReviewInputs key={view.revision} section={edit} view={view} submit={submit} close={()=>review(false)}/>}
      </>}</fieldset>{historical&&<button onClick={()=>void open(view.id)}>Return to current revision</button>}</>}
    <div ref={end}/></div></div>
    <footer><div className="composerWrap">{error&&<p className="error" role="alert">{error}</p>}{busy&&<p role="status">{busy}</p>}
      {file&&<div className="attachment"><FileText size={16}/>{file.name}<button aria-label="Remove attachment" onClick={()=>attach(null)}><X size={14}/></button></div>}
      {file && hostedAvailable && <label className="check"><input type="checkbox" disabled={checkingFile} checked={synthetic} onChange={e=>setSynthetic(e.target.checked)}/>This AA is synthetic. Use OpenAI to read its text and prepare this forecast.</label>}
      {file && (synthetic ? <small>Local extraction and the OpenAI reader combine findings with page evidence. The agent prepares the forecast after confirmation.</small>
        : <small>The AA stays on this computer. Local extraction and engineering calculations are available.</small>)}
      <form className="composer" onSubmit={e=>{e.preventDefault();send();}}>
        <input ref={picker} hidden type="file" accept=".pdf,application/pdf" aria-label="Choose AA PDF" onChange={e=>{attach(e.target.files?.[0]??null);setSynthetic(false);e.target.value="";fail("");}}/>
        <button aria-label="Attach AA" type="button" disabled={!!busy} onClick={()=>picker.current?.click()}><Paperclip size={19}/></button>
        <input aria-label="Message" placeholder={view?(view.chat_model?"Ask about this forecast or describe a change…":"Enter a forecast revision…"):"Attach an AA to start a forecast…"} value={text} disabled={!!busy||!!historical||!!edit} onChange={e=>write(e.target.value)}/>
        <button className="send" aria-label="Send" disabled={!!busy||checkingFile||(!file&&(!text.trim()||!view||!!historical||!!edit))}><ArrowUp size={18}/></button></form>
    </div></footer></main>{dev&&view&&<Inspector view={view}/>}</div>;
}
createRoot(document.getElementById("root")!).render(<App/>);
