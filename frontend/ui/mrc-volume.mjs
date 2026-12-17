// NIfTI-1 adapter for the WebGL reader. Source voxels stay in column/row/section order.
export function mrcVolume(bytes, geometry){
  const source=new DataView(bytes);
  if(source.byteLength<1024)throw Error("MRC 文件头不完整");
  const little=!(source.getUint8(212)===17&&source.getUint8(213)===17);
  const i32=at=>source.getInt32(at,little);
  const dims=[i32(0),i32(4),i32(8)],mode=i32(12),axes=[i32(64)-1,i32(68)-1,i32(72)-1];
  const types={0:[256,1],1:[4,2],2:[16,4],6:[512,2],12:[16,2]};
  if(!types[mode]||dims.some(x=>x<=0||x>32767)||[...axes].sort().join()!=="0,1,2")
    throw Error("此 MRC 体素类型或维度无法送入三维查看器");
  const [dtype,inSize]=types[mode],outSize=mode===12?4:inSize;
  const n=dims.reduce((a,b)=>a*b,1),offset=1024+i32(92);
  if(offset<1024||offset+n*inSize>bytes.byteLength)throw Error("MRC 体素数据不完整");
  const out=new ArrayBuffer(352+n*outSize),header=new DataView(out);
  header.setInt32(0,348,true);
  [3,...dims,1,1,1,1].forEach((x,i)=>header.setInt16(40+2*i,x,true));
  header.setInt16(70,dtype,true); header.setInt16(72,outSize*8,true);
  header.setFloat32(76,1,true);
  // The source transform uses angstroms. NIfTI unit code 3 denotes micrometres.
  const affine=geometry.affine;
  for(let j=0;j<3;j++)header.setFloat32(80+4*j,geometry.spacing?.[axes[j]]?geometry.spacing[axes[j]]*1e-4:1,true);
  header.setFloat32(108,352,true); header.setFloat32(112,1,true);
  if(affine){
    header.setUint8(123,3);
    header.setInt16(254,1,true);
    for(let i=0;i<3;i++)for(let j=0;j<4;j++)
      header.setFloat32(280+16*i+4*j,affine[i][j===3?3:axes[j]]*1e-4,true);
  }
  new Uint8Array(out,344,4).set([110,43,49,0]);
  const data=new Uint8Array(bytes,offset,n*inSize),dest=new Uint8Array(out,352);
  if(mode===12){
    for(let i=0;i<n;i++){
      const v=source.getUint16(offset+i*2,little),e=(v>>10)&31,m=v&1023;
      const value=e===31?(m?NaN:Infinity):e===0?m*2**-24:(1+m/1024)*2**(e-15);
      header.setFloat32(352+i*4,v&32768?-value:value,true);
    }
  }else if(little||inSize===1)dest.set(data);
  else for(let i=0;i<n;i++)for(let j=0;j<inSize;j++)dest[i*inSize+j]=data[(i+1)*inSize-1-j];
  return out;
}

// Shared by the open and legacy orthogonal slice viewers. I/J/K refer to the
// original voxel grid, not the sampled preview or the WebGL coordinate system.
export const volumeAxes = ["x", "y", "z"];
export const sliceKey = axis => "slice" + axis.toUpperCase();
export const validIndex = (index, size) => Number.isInteger(index) && index >= 0 && index < size;

export function volumeSelection(data) {
  const {x, y, z} = data.sliceIndices;
  return {sliceX:x, sliceY:y, sliceZ:z, ...(data.frames > 1 && {frame:data.frame})};
}

function validSlices({dimensions, sliceIndices}) {
  if (!Array.isArray(dimensions) || dimensions.length !== 3) return false;
  return dimensions.every((size, i) =>
    Number.isSafeInteger(size) && validIndex(sliceIndices?.[volumeAxes[i]], size));
}

function validFrame({frames = 1, frame}) {
  if (frame === undefined && frames === 1) return true;
  return Number.isSafeInteger(frames) && validIndex(frame, frames);
}

function rectangular(grid) {
  if (!Array.isArray(grid) || !grid[0]?.length) return false;
  return grid.every(row => Array.isArray(row) && row.length === grid[0].length);
}

export function checkVolume(data, selection) {
  if (data?.category !== "volume") throw Error("未收到体数据切片");
  if (!validSlices(data) || !validFrame(data)) throw Error("体数据维度或切片索引无效");
  const confirmed = volumeSelection(data);
  if (Object.keys(selection).some(key => selection[key] !== confirmed[key]))
    throw Error("切片或时间帧与请求不符");
  if (!["xy", "xz", "yz"].every(name => rectangular(data.slices?.[name])))
    throw Error("体数据切片矩阵不完整");
}

function sampleAxis(indices, count, size) {
  if (indices == null && count === size) return Array.from({length:count}, (_, i) => i);
  if (!Array.isArray(indices) || indices.length !== count) return null;
  return indices.every((v, i) => validIndex(v, size) && (!i || v > indices[i - 1])) ? indices : null;
}

function planeProbe(data, name, a, b, cols, rows) {
  const coords = data.sampleCoordinates?.[name];
  const x = sampleAxis(coords?.cols, cols, data.dimensions[a]);
  const y = sampleAxis(coords?.rows, rows, data.dimensions[b]);
  if (!x || !y) return null;
  return ({i, j, value}) => {
    const pos = volumeAxes.map(axis => data.sliceIndices[axis]);
    pos[a] = x[i];
    pos[b] = y[j];
    return {data, pos, value};
  };
}

export function volumePlane(data, name, spacing) {
  const grid = data.slices[name];
  const a = volumeAxes.indexOf(name[0]), b = volumeAxes.indexOf(name[1]);
  const width = data.dimensions[a], height = data.dimensions[b];
  const cols = grid[0].length, rows = grid.length;
  const probe = planeProbe(data, name, a, b, cols, rows);
  const ratio = (width * spacing[a]) / (height * spacing[b]);
  const scaled = Number.isFinite(ratio) && ratio > 0;
  const sampling = width !== cols || height !== rows
    ? `抽样 ${cols} × ${rows} / ${width} × ${height}` : `全量 ${cols} × ${rows}`;
  const caption = [sampling, scaled ? "间距比例" : "索引比例", !probe && "坐标缺失，无法定位"].filter(Boolean).join(" · ");
  return {probe, caption, pixelAspect: (scaled ? ratio : width / height) * rows / cols};
}

function worldPosition(affine, pos) {
  if (!Array.isArray(affine) || affine.length < 3) return null;
  const rows = affine.slice(0, 3);
  if (!rows.every(row => Array.isArray(row) && row.length >= 4 && row.slice(0, 4).every(Number.isFinite))) return null;
  const world = rows.map(row => Number((row[3] + pos.reduce((sum, v, i) => sum + v * row[i], 0)).toPrecision(12)));
  return world.every(Number.isFinite) ? world : null;
}

export function volumeReadout(data, selection, hover, pending) {
  const spacing = volumeAxes.map((_, i) => {
    const step = data.spacing?.[i];
    return Number.isFinite(step) && step > 0 ? step : null;
  });
  const cursor = volumeAxes.map(axis => selection[sliceKey(axis)] ?? data.sliceIndices[axis]);
  if (pending) return {cursor, spacing, text:"正在加载切片，下方仍为上次预览…"};
  const active = hover?.data === data ? hover : {pos:cursor, value:data.selectedValue};
  const text = `IJK (${active.pos.join(", ")}) = ${active.value ?? "未提供"}`;
  return {cursor, spacing, text, world:worldPosition(data.affine, active.pos)};
}

function checkInspectionPath(path,item) {
  if (path===item.path) return;
  if (typeof path!=="string") throw Error("未收到预览文件路径");
  const upload = !item.ticket && !item.path.includes("/") && path.startsWith("uploads/") && path.toLowerCase().endsWith("-"+item.path.toLowerCase());
  if (!upload) throw Error("返回文件与选中文件不符");
}

function checkMember(member,item,path) {
  if (member==null && !item.ticket) return;
  if (member?.path!==path || typeof member.ticket!=="string" || !member.ticket || (item.ticket && member.ticket!==item.ticket))
    throw Error("文件引用已改变，请重新选择");
}

function checkSource({category,sourceSha256,streamed},expected) {
  // Legacy mmap responses verify the requested digest on the server without echoing it.
  if (sourceSha256===undefined) {
    if (!expected || (streamed===true && ["array","volume"].includes(category))) return;
    throw Error("未收到附件版本，请重新选择");
  }
  if (!validDigest(sourceSha256) || (expected && expected!==sourceSha256))
    throw Error("附件版本已改变，请重新选择");
}

function validDigest(value) {
  return typeof value==="string" && /^[a-f0-9]{64}$/.test(value);
}

export function checkedPreviewItem(item, data) {
  checkInspectionPath(data.path,item);
  checkMember(data.member,item,data.path);
  checkSource(data,item.sha256);
  const next = {...item};
  if (data.member) Object.assign(next, {path:data.member.path, ticket:data.member.ticket});
  if (data.sourceSha256) next.sha256=data.sourceSha256;
  return next;
}
