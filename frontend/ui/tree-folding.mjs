export function toggleBranch(current,node){
  const next=new Set(current);
  if(next.has(node))next.delete(node);
  else next.add(node);
  return next;
}

export function childCount(node,folds){
  return folds.has(node)?0:node.children.length;
}

export function tipLabel(layout,folds,format){
  let collapsed=0;
  if(folds.size){
    for(const i of layout.leaves)if(folds.has(layout.nodes[i]))collapsed++;
  }
  const label=format({count:(layout.leaves.length-collapsed).toLocaleString()});
  return collapsed?label+" · 已折叠 "+collapsed+" 个分支":label;
}
