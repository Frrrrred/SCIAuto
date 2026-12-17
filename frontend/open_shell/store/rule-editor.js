import { n as react } from "./sciauto-jsx-runtime.js";

const React = react();
const target = ".sciauto/AGENTS.md";
const failure = text => ({tone:"error", text});

function checkedRules(snapshot, op) {
  if (typeof snapshot?.version !== "string" || !snapshot.version.trim() || typeof snapshot.content !== "string")
    throw Error("未收到完整规则，请重新读取");
  if (op === "project-instructions" && snapshot.path != null && snapshot.path !== target)
    throw Error("项目指令写入目标不匹配，请重新读取");
  return {version:snapshot.version, content:snapshot.content, original:snapshot.content,
    canWrite:snapshot.canWrite !== false};
}

export function ruleSource(hit) {
  const path = ({host:"全局",chat:"会话",project:"项目"})[hit.path || hit.scope] || hit.path || hit.scope;
  const copies = hit.duplicates?.map(item=>item.path).join("、");
  return [path, copies && "合并同文 " + copies, hit.sha256?.slice(0,10)].filter(Boolean).join(" · ");
}

function authority({project,session}) {
  const owner=project ?? {}, chat=session ?? {};
  return [chat.actor ?? owner.actor, chat.generation ?? chat.toolEventStream?.generation ?? owner.generation];
}

export function rulePanelKey(props) {
  const {windowDrafts, project, session, writable} = props;
  return JSON.stringify([windowDrafts?.id, project?.id, session?.id, project?.role, project?.personal,
    writable, ...authority(props)]);
}

function ruleKey(props, op, scope, manual) {
  return JSON.stringify(["instructions",manual ? "rail" : "settings",op,scope?.project,scope?.chat,
    ...authority(props)]);
}

async function runRuleOperation(lease, update, task, reading=false) {
  if (!lease.live || lease.pending) return false;
  lease.pending = true;
  update({busy:true,banner:null});
  try {
    update(await task());
    return lease.live;
  } catch (err) {
    update({...(reading ? {canWrite:false} : {}),banner:failure(err?.message || "规则操作失败，请重试")});
    return false;
  } finally {
    lease.pending = false;
    update({busy:false});
  }
}

// A fresh read may detect a conflict, but never silently rebase an unsaved draft.
function restoreDraft(fresh, drafts, key, discard, prior) {
  if (!drafts || !fresh.canWrite) return fresh;
  const draft = drafts.get(key);
  if (!draft) return fresh;
  if ((discard && prior===draft) || draft.content===fresh.content) {
    drafts.set(key,null);
    return fresh;
  }
  return {...draft,canWrite:true,banner:draft.version===fresh.version
    ? null : failure("磁盘版本已改变，已保留原草稿。请复制草稿后重新读取。")};
}

function ruleReader({lease,update,request,op,scope,drafts,key}, manual, dirty) {
  return (discard=false)=>{
    if (!scope || !request) return false;
    return runRuleOperation(lease,update,async()=>{
      const prior = discard && dirty ? drafts?.get(key) : null;
      const fresh = checkedRules(await request(op,scope),op);
      if (manual && !fresh.canWrite) throw Error("当前项目规则只读");
      return lease.live ? restoreDraft(fresh,drafts,key,discard,prior) : {};
    },true);
  };
}

async function writeRules({lease,request,op,scope,drafts,key,onMutated}, {version,content}) {
  const draft = drafts?.get(key);
  const saved = checkedRules(await request("save-"+op,{...scope,version,content}),op);
  if (saved.content !== content || saved.version === version || saved.version === "absent")
    throw Error("写入回执与草稿不符，已保留草稿");
  if (draft && draft === drafts.get(key)) drafts.set(key,null);
  if (lease.live) onMutated?.();
  return {...saved,banner:{tone:"ok",text:"已保存"}};
}

function hasStoredRule({drafts,key}, s, manual) {
  return manual && s.canWrite!==false && !!drafts?.get(key);
}

function ruleActions(context, s, manual) {
  const {lease,update,writable} = context;
  const dirty = !!s.version && s.content !== s.original;
  const editable = !!(s.version && writable && s.canWrite);
  const read = ruleReader(context,manual,dirty);
  const save = ()=>editable && dirty && runRuleOperation(lease,update,()=>writeRules(context,s));
  const hasDraft = dirty || hasStoredRule(context,s,manual);
  return {dirty,editable,read,save,hasDraft};
}

function ruleChange({lease,update,drafts,key}, {version,original}, editable) {
  return content=>{
    if (!lease.live || !editable || lease.pending) return;
    drafts?.set(key,content === original ? null : {version,original,content});
    update({content,banner:null});
  };
}

export function useRules(props, op, scope, manual=false) {
  const {request,windowDrafts,onMutated} = props;
  const writable = props.writable && props.project?.role !== "reader";
  const key = ruleKey(props,op,scope,manual);
  const lease = React.useMemo(()=>({}),[request,windowDrafts,key,writable]);
  const [state,set] = React.useState({});
  const s = state.lease === lease ? state : {lease, content:""};
  const update = patch => {
    if (lease.live) set(old=>({...(old.lease === lease ? old : {content:""}),...patch,lease}));
  };
  const context = {request,op,scope,lease,update,key,writable,onMutated,drafts:writable ? windowDrafts : null};
  const actions = ruleActions(context,s,manual);
  React.useLayoutEffect(()=>{
    lease.live = true;
    if (!manual) actions.read();
    return ()=>{lease.live = false;};
  },[lease]);
  return {...s,...actions,change:ruleChange(context,s,actions.editable)};
}
