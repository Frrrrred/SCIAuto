// The server owns lifecycle and approval decisions. Only older snapshots need active translated.
const legacy = new Map([
  [true, "running"], [1, "running"], ["armed","running"], ["sent","running"], ["running","running"],
  ["queued","queued"], ["unknown","unknown"], ["failed","failed"], ["stopped","stopped"], ["done","done"],
]);
const fallbackLabels = {
  idle:"空闲", running:"运行中", queued:"排队中", unknown:"状态待核对", failed:"执行失败",
  stopped:"已停止", done:"上轮已完成", awaiting_human:"待处理", stopping:"正在停止", cancelled:"已取消",
};

function resolveStatus(value,active) {
  if (value==null) return active ? legacy.get(active) ?? "unknown" : "idle";
  return Object.hasOwn(fallbackLabels,value) ? value : "unknown";
}

export function taskState(row) {
  const state = row?.taskState;
  const status = resolveStatus(state?.status,row?.active);
  return {...state,status,label:state?.label || fallbackLabels[status],running:status==="running",
    needsAttention:["awaiting_human","unknown","failed"].includes(status)};
}

export function sameTaskState(a,b) {
  return a===b || !!a && !!b && a.job===b.job && a.status===b.status && a.raw===b.raw && a.label===b.label;
}

function updateTask(row,session) {
  const active=Object.hasOwn(session,"active") ? session.active : row.active;
  if (row.active===active && sameTaskState(row.taskState,session.taskState)) return row;
  const next={...row,active};
  if (session.taskState) next.taskState=session.taskState;
  else delete next.taskState;
  return next;
}

export function projectWithTask(project,session) {
  if (!project || project.id!==session.project) return project;
  const row=project.chats?.find(c=>c.id===session.id);
  if (!row) return project;
  const next=updateTask(row,session);
  if (next===row) return project;
  return {...project,chats:project.chats.map(c=>c===row ? next : c)};
}
