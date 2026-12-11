import config from "./pretest-placement.json";

function responseKa(response){
  if(response.ka_id)return response.ka_id;
  const match=String(response.item_id||"").match(/^mcq-v1::(KA\d+)::/);
  return match?.[1]||null;
}

function bandFor(score,total){
  if(total<config.minimum_questions_per_course)return {key:"insufficient",label:"Review basics",start_unit:1};
  return config.bands.find((band)=>
    (band.minimum==null||score>=band.minimum)&&
    (band.maximum_exclusive==null||score<band.maximum_exclusive)
  )||config.bands[0];
}

// Students receive per-course totals only (course_scores), never per-question results; older or
// admin results still carry responses.
export function buildPretestPlacement(result){
  const responses=Array.isArray(result?.responses)?result.responses:[];
  const totals=Object.fromEntries((result?.course_scores||[]).map((row)=>[row.ka_id,row]));
  const courses=Object.entries(config.courses).map(([kaId,course])=>{
    const questions=result?.course_scores?[]:responses.filter((response)=>responseKa(response)===kaId);
    const correct=result?.course_scores?(totals[kaId]?.correct||0):questions.filter((response)=>response.correct).length;
    const total=result?.course_scores?(totals[kaId]?.total||0):questions.length;
    const score=total?correct/total:0;
    const band=bandFor(score,total);
    return {kaId,...course,questions,correct,total,score,band,unit:course.units[String(band.start_unit)]};
  });
  const tieRank=Object.fromEntries(config.tie_break_order.map((ka,index)=>[ka,index]));
  const recommended=[...courses].sort((a,b)=>a.score-b.score||(tieRank[a.kaId]??99)-(tieRank[b.kaId]??99))[0];
  return {configVersion:config.version,courses,recommended};
}

export {config as pretestPlacementConfig};
