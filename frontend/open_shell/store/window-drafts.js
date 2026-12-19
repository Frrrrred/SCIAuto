import { n as react } from "./sciauto-jsx-runtime.js";

const React=react();
let nextId=0;

export function draftScope(project,session,...parts) {
  const owner=project??{}, chat=session??{};
  const actor=chat.actor??owner.actor;
  const generation=chat.generation??chat.toolEventStream?.generation??owner.generation;
  return JSON.stringify([owner.id,chat.id,actor,generation,...parts]);
}

function unloadGuard(target) {
  function warn(event) {
    event.preventDefault();
    if(typeof event.returnValue==="string")event.returnValue=" ";
  }
  return enabled=>{
    // The native window checks for pending edits before disposing its WebView.
    for(const name of ["beforeunload","sciauto-check-drafts"]) {
      if(enabled)target?.addEventListener?.(name,warn);
      else target?.removeEventListener?.(name,warn);
    }
  };
}

// One owner per workbench. Do not serialize text, attachments or file bindings.
export function createWindowDrafts(target=globalThis.window) {
  const entries=new Map(), views=new Map();
  const listen=unloadGuard(target);
  let disposed=false;
  function reportGuard(event){if(!disposed)event.present=true;}
  target?.addEventListener?.("sciauto-draft-guard",reportGuard);
  return {
    id:++nextId,
    views,
    get:key=>entries.get(key),
    set(key,value) {
      if(disposed)return;
      const hadDrafts=entries.size>0;
      if(value==null)entries.delete(key);
      else entries.set(key,value);
      if(hadDrafts!==(entries.size>0))listen(entries.size>0);
    },
    dispose() {
      disposed=true;
      target?.removeEventListener?.("sciauto-draft-guard",reportGuard);
      listen(false);
      entries.clear();
      views.clear();
    }
  };
}

// The home editor has no session yet. Guard all editors without copying their text or files.
export function useComposerDraftGuard(windowDrafts, draftStore, attachmentsByChat, stagingBatches) {
  React.useLayoutEffect(()=>{
    const sync=()=>windowDrafts.set("composer:text",Object.keys(draftStore.getSnapshot()).length ? true : null);
    sync();
    const unsubscribe=draftStore.subscribe(sync);
    return ()=>{
      unsubscribe();
      windowDrafts.set("composer:text",null);
      windowDrafts.set("composer:files",null);
    };
  },[draftStore,windowDrafts]);
  React.useLayoutEffect(()=>{
    const pending=stagingBatches.length || Object.keys(attachmentsByChat).length;
    windowDrafts.set("composer:files",pending ? true : null);
  },[attachmentsByChat,stagingBatches,windowDrafts,draftStore]);
}

export function useWindowDrafts(shared,owner,request) {
  const drafts=React.useMemo(()=>shared||createWindowDrafts(),[shared,owner,request]);
  React.useLayoutEffect(()=>{
    if(!shared)return ()=>drafts.dispose();
  },[drafts,shared]);
  return drafts;
}
