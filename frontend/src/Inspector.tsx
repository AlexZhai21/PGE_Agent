import { Data, describe, label } from "./forecast";
export function Records({value}: {value: any}) {
  if (value == null || typeof value !== "object") return <span>{describe(value)}</span>;
  const entries = Object.entries(value);
  if (!entries.length) return <span className="muted">None recorded</span>;
  return <dl className="records">{entries.map(([k,v])=><div key={k}><dt>{label(k)}</dt><dd>
    {typeof v === "object" && v != null ? <details><summary>{Array.isArray(v)?v.length+" entries":"Details"}</summary><Records value={v}/></details>:describe(v)}</dd></div>)}</dl>;
}
export function Inspector({view}:{view:Data}) {
  return <aside className="inspector"><h2>Developer mode</h2><p>Revision {view.revision} · {label(view.status)}</p>
    <details><summary>AA evidence</summary>{view.facts.map((f:Data)=><p key={f.evidence_id}><a href={`/api/sessions/${view.id}/aa#page=${f.page}`} target="_blank" rel="noreferrer">Page {f.page}</a> · {label(f.field)}<br/>{f.original_text}</p>)}</details>
    {view.events.map((e:Data,i:number)=><details key={i}><summary>{e.stage}</summary><h4>Inputs</h4><Records value={e.inputs}/><h4>Output</h4><Records value={e.output}/></details>)}
    {view.context?.applied_rules&&<details><summary>Rules applied to this project</summary><Records value={view.context.applied_rules}/></details>}
    {view.plan?.prompts&&<details><summary>Agent instructions used for this forecast</summary>
      {view.plan.retained_from_revision&&<p>Reused the work plan from revision {view.plan.retained_from_revision} and recalculated its schedule.</p>}
      <Records value={view.plan.prompts}/></details>}
    {view.plan?.timing_input&&<details><summary>Schedule options shown to the agent</summary>
      <Records value={view.plan.timing_input}/>{!!view.plan.timing_feedback?.length&&<Records value={view.plan.timing_feedback}/>}</details>}
    {view.context && <details><summary>{view.status==="blocked"?"Saved inputs at the procurement interrupt":"Exact saved planner input"}</summary><pre>{JSON.stringify(view.context,null,2)}</pre></details>}
    <details><summary>Revision changes</summary><Records value={view.changes}/></details>
  </aside>;
}

