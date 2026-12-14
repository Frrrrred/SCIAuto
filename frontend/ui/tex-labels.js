// Index literal TeX commands in the active manuscript and its included sources.
const literalRegions=/\\begin\s*\{(verbatim\*?|lstlisting|minted|comment)\}[\s\S]*?(?:\\end\s*\{\1\}|$)|\\verb\*?([^a-zA-Z\s])([^\n]*?)(?:\2|(?=\n)|$)|%[^\n]*|\\(?:[A-Za-z@]+|[\s\S])/g;
function visibleSource(source){
  return source.replace(literalRegions,(text,env,delimiter)=>{
    if(env||delimiter||text.startsWith("%"))return text.replace(/[^\n]/g," ");
    return text;
  });
}
const commands=/\\(input|include|label|ref|eqref|autoref|pageref|nameref|cref|Cref|vref|labelcref)\*?\s*\{([^{}]*)\}|\\(?:[a-zA-Z@]+|[\s\S])/g;
function members(command,body,offset,location){
  if(command==="input"||command==="include")return [{include:body.trim()}];
  const rows=[];
  for(const item of body.matchAll(/[^,]+/g)){
    const key=item[0].trim();
    if(!/^[^\s\\{}#%,]+$/.test(key))continue;
    const prefix=item[0].indexOf(key),start=offset+item.index+prefix;
    rows.push({...location,key,start,end:start+key.length,definition:command==="label"});
  }
  return rows;
}
function scan(file,source){
  const text=visibleSource(source),rows=[];
  let line=1,last=0;
  for(const match of text.matchAll(commands)){
    if(!match[1])continue;
    const offset=match.index+match[0].indexOf("{")+1;
    line+=text.slice(last,match.index).split("\n").length-1;
    rows.push(...members(match[1],match[2],offset,{file,line}));
    last=match.index;
  }
  return rows;
}
function includePath(name){
  const path=name.replace(/^(\.\/)+/,"");
  return /\.tex$/i.test(path)?path:path+".tex";
}
function grouped(rows){
  const byKey=new Map();
  for(const row of rows){
    if(!byKey.has(row.key))byKey.set(row.key,[]);
    byKey.get(row.key).push(row);
  }
  return byKey;
}
function reachable(entry,source,files){
  const documents=new Map(Object.entries(files||{}));documents.set(entry,source);
  const visits=new Map(),stack=new Set(),definitions=[],references=[];
  function walk(file){
    const count=visits.get(file)||0;
    if(count>=2||stack.has(file)||!documents.has(file))return;
    visits.set(file,count+1);stack.add(file);
    for(const row of scan(file,documents.get(file))){
      if(row.include!==undefined)walk(includePath(row.include));
      else if(row.definition)definitions.push(row);
      else references.push(row);
    }
    stack.delete(file);
  }
  walk(entry);
  return {definitions:grouped(definitions),references};
}
export function labelIndex(entry,source,files){
  const {definitions,references}=reachable(entry,source,files),keys=[],issues=[];
  for(const [key,locations] of definitions){
    if(locations.length===1)keys.push(key);
    else issues.push({type:"duplicate",key,locations});
  }
  for(const [key,locations] of grouped(references)){
    if(!definitions.has(key))issues.push({type:"missing",key,locations});
  }
  return {keys,issues,references,definitions};
}
export function targetAt(index,file,offset){
  const ref=index.references.find(row=>row.file===file&&row.start<=offset&&offset<=row.end);
  if(ref)return {key:ref.key,targets:index.definitions.get(ref.key)||[]};
}
