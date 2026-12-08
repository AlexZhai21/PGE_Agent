import { Data, Submit, describe } from "./forecast";

export function ContextReview({context, schedule, submit, review}: {
  context: Data; schedule?: Data; submit: Submit; review: (section: "materials" | "conductor") => void;
}) {
  const h = context.hours;
  const guard = context.guardrails;
  const assessment = context.conductor;
  return <section className="prompt" aria-label="Saved forecast context">
    <h3>{context.blockers.length ? "Procurement review" : "Saved forecast context"}</h3>
    <details aria-label="Engineering basis and deadlines"><summary>Engineering basis and deadlines</summary>
      <p>Requested construction {context.project.confirmed_start}. Calculation date {context.as_of}.</p>
      {context.material_verdict && <p>{schedule?.material_verdict??context.material_verdict}</p>}
      {h && <p>{h.affected_locations} affected locations × {h.rate} hours = {h.baseline} baseline hours.
        {" "}Total with reviewed adjustments: {describe(h.total)} hours.</p>}
      {guard && <p>{guard.complexity.replace("_"," ")} complexity{guard.provisional ? " (provisional)" : ""}.</p>}
      {guard?.milestones.map((m:Data)=><p key={m.phase}><b>{m.phase}</b> · latest {m.latest}, internal target {m.target}.
        {schedule?.phases && <> Forecast finish {schedule.phases[m.phase.split(" ")[0]]?.finish ?? "pending"}.
          {schedule.phases[m.phase.split(" ")[0]]?.continuous_finish&&<> Continuing after preceding work would finish {schedule.phases[m.phase.split(" ")[0]].continuous_finish} with the same resources.</>}
          {" "}{schedule.phases[m.phase.split(" ")[0]]?.timing?.rationale}</>}</p>)}
      {schedule && <p><b>Forecast IFC</b> {schedule.forecast_ifc ?? "pending dated design and independent QC"}.
        {" "}External target {context.project.target_ifc ?? "not supplied"}.</p>}
      {context.materials.map((m:Data)=><div key={m.name}><b>{m.name}</b> · {m.status}. Required on site {m.need_by}.
        {m.formal_order_by && <p>Procurement initiation deadline: {m.initiate_by}. Order by {m.formal_order_by}. Lead: {m.lead_weeks} weeks ({m.lead_source}, {m.lead_as_of}).</p>}
        {m.historical_scenario && <p>{m.historical_scenario.source}. Under this estimate, start procurement by {m.historical_scenario.initiate_by}
          {m.historical_scenario.formal_order_by && <> and place the order by {m.historical_scenario.formal_order_by}</>}.</p>}
        {(m.assumed_order_date || m.historical_scenario?.assumed_order_date) && <p>For a new order, procurement starts {m.calculation_inputs.earliest_initiation}
          {m.calculation_inputs.earliest_initiation === context.as_of ? " in this estimate, using the forecast calculation date" : " in this estimate, using the later procurement availability date"}.
          {" "}Earliest order before the walkdown check is {m.assumed_order_date || m.historical_scenario.assumed_order_date}. On that assumption delivery would be {m.expected_delivery || m.historical_scenario.arrival}.
          {" "}Formal ordering also requires the walkdown and comments to be complete.</p>}
        {schedule?.procurement?.filter((order:Data)=>order.material===m.name && order.planned_order).map((order:Data)=>
          <p key={order.material}><b>Scheduled formal order</b> {order.planned_order} after walkdown and comments. Projected site delivery {order.projected_delivery}.</p>)}
        {m.actual_order_date && <p>Recorded order date: {m.actual_order_date}.</p>}
        <p>{m.calculation_inputs.readiness_days} days of site readiness. For new orders, {m.calculation_inputs.provisional_allowance_days} days of provisional procurement allowance.</p>
        {m.confirmed_delivery && <p>Verified delivery {m.confirmed_delivery} · {m.evidence}</p>}
        {m.earliest_construction && <p>Earliest construction supported by this material: {m.earliest_construction}.</p>}
        {m.fixed_need_conflict && <p>The earlier fixed need date also needs resolution.</p>}
      </div>)}
      {context.history && <p>Historical comparison · {context.history.status}. {context.history.limitations.join(" ")}</p>}
      <p>{context.rules.version}</p>
    </details>
    {h && <details><summary>Refine the workload</summary>
      <label>Confirmed work type for all {h.affected_locations} affected locations
        <select value={context.project.interface_confirmed ? context.project.interface : ""}
          onChange={e=>void submit("edit",{interface:e.target.value || null},
            "Updated the project-wide work type to " + e.target.selectedOptions[0].text + ".")}>
          <option value="">Unconfirmed</option><option value="transmission">T-Line only</option>
          <option value="distribution">T-Line and distribution</option>
          <option value="distribution_fiber">T-Line, distribution and fiber</option>
        </select></label>
    </details>}
    {assessment.applicable == null && <div className="buttons">
      <button onClick={()=>review("conductor")}>Assess conductors</button>
      <button onClick={()=>void submit("edit",{conductor:{...context.project.conductor,applicable:false}},
        "Conductor assessment is outside the project scope.")}>No conductor assessment needed</button>
    </div>}
    {assessment.applicable && <details><summary>Show conductor comparison</summary>
      <p>{context.conductor_finding}</p>
      <p>Screening: {assessment.screen}. Weighted score: {describe(assessment.score)}.
        {" "}Required rating: {describe(context.project.conductor.amps)} A ({describe(context.project.conductor.season)}).</p>
      <details><summary>Workbook screening and weights</summary>
        <p>{assessment.source}. Yes contributes the weight, No subtracts it, and N/A contributes zero.
          {" "}Pre-screen exclusion: {describe(context.project.conductor.prescreen)}.</p>
        {context.rules.conductor.questions.map((q:Data)=><p key={q.row}>{q.question} · {assessment.answers[q.row] ?? "Awaiting input"} · weight {q.weight}</p>)}
        {context.project.conductor.override && <p>Engineer override: {context.project.conductor.override}. {context.project.conductor.reason}</p>}
      </details>
      {assessment.candidates.map((c:Data)=><p key={c.name}><b>{c.name}</b> · {describe(c.ampacity)} A.
        {" "}{c.eligible === true ? "Meets rating." : c.eligible === false ? "Below rating." : "Rating pending."}
        {c.total != null && <> {describe(c.wire_length_ft)} priced ft × ${describe(context.rules.conductor.catalog[c.name]?.cost_ft)}/ft
          {" "}= ${describe(c.conductor_cost)} wire. Structures ${describe(c.structures_cost)}, total including other costs ${describe(c.total)}. {describe(c.unit_cost)} $M/mile/kA.</>}
        {!!c.missing.length && <> Needed: {c.missing.join(", ")}.</>}</p>)}
      <button onClick={()=>review("conductor")}>Review conductor inputs and selection</button>
    </details>}
    {(schedule?.risk_register??context.risk_register)?.length>0&&<details><summary>Critical path and risk sources</summary>
      {(schedule?.risk_register??context.risk_register).map((r:Data,i:number)=><p key={i}><b>{r.driver}</b> · {r.source==="AA"?"AA page "+r.page:"Calculated from "+r.rule}. {r.impact} {r.action}</p>)}</details>}
    {context.materials.map((m:Data)=><details key={m.name}><summary>Update procurement for {m.name}</summary>
      {m.supplier_candidates?.map((candidate:Data)=><button key={candidate.supplier + candidate.specification}
        onClick={()=>void submit("edit",{materials:context.project.materials.map((item:Data)=>
          item.name===m.name ? {...item,supplier:candidate.supplier} : item)},
          "Confirmed " + candidate.supplier + " as supplier for " + m.name + ".")}>
        Confirm {candidate.supplier} · {candidate.specification} ({candidate.weeks} weeks)</button>)}
      <form onSubmit={e=>{
        e.preventDefault(); const fields=new FormData(e.currentTarget);
        const materials=context.project.materials.map((item:Data)=>item.name===m.name ? {...item,
          delivery:fields.get("delivery"),commitment:String(fields.get("source")).trim()} : item);
        void submit("edit",{materials}, "Verified site delivery for " + m.name + " on " + fields.get("delivery") + ".");
      }}><label>Verified site delivery date<input required name="delivery" type="date" defaultValue={m.confirmed_delivery || ""}/></label>
        <label>Verification source<input required pattern=".*\S.*" name="source" defaultValue={m.evidence || ""}/></label>
        <button>Recheck delivery</button></form>
    </details>)}
    {!context.project.material_scope_confirmed && <button onClick={()=>review("materials")}>Review required material scope</button>}
  </section>;
}

