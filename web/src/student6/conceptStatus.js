// A concept's study status, shared by CoursePage (Phase 4) and Learn's
// concept panel (Phase 5). "ready"/"blocked" only apply before a concept
// has been attempted (mastery[id]==null) - once a graded answer exists
// it's mastered or in-progress regardless of the graph. Mirrors
// learner_model/policy.py's ZPD rule: eligible iff every SEQUENCE_PRECEDES
// predecessor already meets the mastery threshold.
export function statusOf(concept,mastery,threshold){
  const value=mastery[concept.id];
  if(value!=null&&value>=threshold)return {state:"mastered",value};
  if(value!=null)return {state:"in-progress",value};
  const unmet=(concept.predecessors||[]).filter((p)=>(mastery[p.id]??0)<threshold);
  return unmet.length?{state:"blocked",unmet}:{state:"ready"};
}

export const STATUS_META={
  mastered:{dot:"mastered",label:"Mastered"},
  ready:{dot:"ready",label:"Ready"},
  "in-progress":{dot:"progress",label:"In progress"},
  blocked:{dot:"blocked",label:"Needs a prerequisite"},
};
