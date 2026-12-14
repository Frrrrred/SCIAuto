export function cellAt(x,y,grid,scrollX,scrollY){
  if(x<grid.left||y<grid.top||x>=grid.width||y>=grid.height)return null;
  const col=Math.floor((x-grid.left+scrollX)/grid.cw);
  const row=Math.floor((y-grid.top+scrollY)/grid.ch);
  return row>=0&&row<grid.rows&&col>=0&&col<grid.cols?[row,col]:null;
}

export function rectangle([r1,c1],[r2,c2]){
  return {top:Math.min(r1,r2),bottom:Math.max(r1,r2),left:Math.min(c1,c2),right:Math.max(c1,c2)};
}

export function excerpt(rows,box){
  const end=Math.min(box.right+1,box.left+80);
  return rows.slice(box.top,Math.min(box.bottom+1,box.top+4)).map(row=>
    row.name+"  "+row.residues.slice(box.left,end).padEnd(end-box.left,"-")+(end<=box.right?"…":""));
}
