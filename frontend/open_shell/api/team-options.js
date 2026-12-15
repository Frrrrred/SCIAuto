// Keep input text until submit: an empty price is not a quote for a free model.
export const DEFAULT_ROLE_TOKENS=4096;
export const MIN_ROLE_TOKENS=256;

export function teamDraft({maxAgents,models,learn,maxOutputTokens,prices}) {
  return {maxAgents,models:[...models],
    ...(learn!==undefined && {learn}),
    ...(maxOutputTokens!==undefined && {maxOutputTokens}),
    ...(prices?.length && {prices:prices.map(({model,input,output})=>({model,input,output}))})};
}

export function changeTeamOption(team,change) {
  const next={...teamDraft(team),...change};
  if (change.models && next.prices)
    next.prices=next.prices.filter(p=>p.model===team.primary || change.models.includes(p.model));
  return next;
}

export function changeTeamPrice(team,model,side,value) {
  const prices=(team.prices||[]).filter(p=>p.model!==model);
  const row={model,input:"",output:"",...team.prices?.find(p=>p.model===model),[side]:value};
  if (row.input!=="" || row.output!=="") prices.push(row);
  return changeTeamOption(team,{prices});
}

function validRate(value) {
  return /^(?:\d+(?:\.\d{1,6})?|\.\d{1,6})$/.test(String(value)) && Number(value)<=1000000;
}

function priceError(team) {
  const remaining=new Set([team.primary,...team.models]);
  for(const row of team.prices || []) {
    if (!remaining.delete(row.model)) return "单价仅适用于本轮已选模型，每个模型只填一次。";
    if (!validRate(row.input) || !validRate(row.output))
      return "输入和输出单价请同时填写或留空。可填 0 至 1000000，最多 6 位小数。";
  }
}

export function teamOptionError(team) {
  if (team.learn!==undefined && typeof team.learn!=="boolean") return "请重新确认本工程历史表现选项。";
  const limit=team.maxOutputTokens;
  if (limit!==undefined && (!/^\d+$/.test(String(limit)) || +limit<MIN_ROLE_TOKENS || +limit>DEFAULT_ROLE_TOKENS))
    return "每路输出 Token 目标应为 "+MIN_ROLE_TOKENS+" 至 "+DEFAULT_ROLE_TOKENS+" 的整数。";
  return priceError(team);
}

export function teamPayload(team) {
  const message=teamOptionError(team);
  if (message) throw Error(message);
  const body=teamDraft(team);
  if (body.maxOutputTokens!==undefined) body.maxOutputTokens=Number(body.maxOutputTokens);
  if (body.prices) body.prices=body.prices.map(({model,input,output})=>({model,input:Number(input),output:Number(output)}));
  return {mode:"adaptive",...body};
}
