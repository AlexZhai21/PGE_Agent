import {useId} from "react";

export function ContractorChoice({value,onChange}:{value:boolean|null|undefined,onChange:(value:boolean|null)=>void}) {
  const group=useId();
  return <fieldset className="contractorChoice"><legend>Use contracted engineering?</legend>
    {[false,true].map(choice=><label key={String(choice)}><input type="radio" name={group}
      checked={value===choice} onChange={()=>onChange(choice)}/>{choice?"Yes":"No"}</label>)}
    {value!=null&&<button type="button" onClick={()=>onChange(null)}>Clear</button>}
  </fieldset>;
}
