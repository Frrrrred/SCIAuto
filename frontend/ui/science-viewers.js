import { n as react } from "./sciauto-jsx-runtime.js";
import {mrcVolume, checkedPreviewItem, checkVolume, sliceKey, validIndex, volumeAxes, volumePlane, volumeReadout, volumeSelection} from "./sciauto-mrc-volume.js";
import { t as Button } from "./sciauto-button-primitive.js";
import * as _studioPrim from "./studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

const SCIENCE_EXTENSIONS_RE_SOURCE =
  /\.(mrc|map|rec|nii|nii\.gz|dcm|dicom|pdb|ent|cif|mmcif|sdf|mol|xyz|ply|pcd|stl|obj|vtk|npy|npz|h5|hdf5|mat|nc|fasta|fa|afa|faa|fna|aln|clustal|nwk|tre|newick|csv|tsv|sav|zsav|xlsx|docx|pptx|drawio)$/i;
export const SCIENCE_EXTENSIONS_RE = SCIENCE_EXTENSIONS_RE_SOURCE;

const safeLazy = (loader) => (typeof React.lazy === "function" ? React.lazy(loader) : () => null);
const safeMemo = (Comp) => (typeof React.memo === "function" ? React.memo(Comp) : Comp);
const useMemoSafe = React.useMemo || ((fn) => fn());
const LazyMolecule3D = safeLazy(() =>
  import("./MoleculeViewer-CmnpWh9h.js").then((m) => ({ default: m.MoleculeViewer })),
);
const LazyVolume3D = safeLazy(() =>
  import("./VolumeViewer-C53yuTYk.js").then((m) => ({ default: m.VolumeViewer })),
);
const LazyMesh3D = safeLazy(() =>
  import("./MeshViewer-BZ7Z3byB.js").then((m) => ({ default: m.MeshViewer })),
);
const LazySequenceCanvas = safeLazy(() =>
  import("./SequenceViewer-BkuViMGg.js").then((m) => ({ default: m.SequenceViewer })),
);

function Webgl3DBridge({ kind, project, path, file, request,geometry }) {
  const [open3D, setOpen3D] = React.useState(false);
  const [payload, setPayload] = React.useState(null);
  const [err, setErr] = React.useState("");
  React.useEffect(() => () => setPayload(null), []);
  if (!request || !project || !path) return null;

  async function toggle3D() {
    if (open3D) {
      setOpen3D(false);
      setPayload(null);
      return;
    }
    setErr("");
    setOpen3D(true);
    if (payload) return;
    try {
      if(!file?.ticket||file.size>256*1024*1024)throw Error("此文件请使用流式切片或下载原件");
      const {blob}=await request("host-download",{project,item:file});
      const bytes=await blob.arrayBuffer();
      if(file.sha256){
        const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),x=>x.toString(16).padStart(2,"0")).join("");
        if(digest!==file.sha256)throw Error("文件已变化，请重新打开");
      }
      if(geometry?.format==="mrc")setPayload({bytes:mrcVolume(bytes,geometry),name:"volume.nii"});
      else setPayload(kind==="molecule"?{text:new TextDecoder("utf-8",{fatal:true}).decode(bytes)}:{bytes});
    } catch (e) {
      setErr(e?.message || "加载 3D WebGL 原始流失败");
    }
  }

  const fileName = path.split("/").pop() || path;
  return h(
    "div",
    { "data-webgl-3d-bridge": kind, className: "rounded-xl border border-border/60 bg-card/40 p-2 text-xs" },
    h(
      "div",
      { className: "flex items-center justify-between gap-2" },
      h("span", { className: "text-muted-foreground" }, "高精度 3D WebGL 硬件加速引擎与科学审计双模融合"),
      h(
        Button,
        {
          type: "button",
          size: "sm",
          variant: open3D ? "secondary" : "outline",
          className: "h-6.5 rounded-full px-2.5 text-[11px]",
          onClick: toggle3D,
        },
        open3D ? "收起 3D WebGL 渲染" : "切换 3D WebGL 渲染",
      ),
    ),
    err && h("p", { role: "alert", className: "mt-1.5 text-destructive" }, err),
    open3D &&
      !err &&
      h(
        "div",
        { className:"mt-2 overflow-hidden rounded-lg border bg-slate-950/95",style:{height:360,minHeight:280,display:"flex",flexDirection:"column",position:"relative"} },
        !payload
          ? h("p", { role: "status", className: "p-4 text-muted-foreground" }, "正在载入 3D WebGL 渲染器…")
          : h(
              React.Suspense,
              { fallback: h("p", { role: "status", className: "p-4 text-muted-foreground" }, "初始化 WebGL 上下文…") },
              kind === "molecule"
                ? h(LazyMolecule3D, {
                    data: payload.text,
                    name: fileName,
                  })
                : kind === "volume"
                  ? h(LazyVolume3D, {
                      bytes: payload.bytes,
                      name: payload.name||fileName,
                    })
                  : h(LazyMesh3D, {
                      bytes: payload.bytes,
                      name: fileName,
                    }),
            ),
      ),
  );
}

export function isScientificPreviewFile(nameOrPath) {
  return SCIENCE_EXTENSIONS_RE.test(String(nameOrPath || "").trim());
}

const HeatmapSlice = safeMemo(function HeatmapSlice({ grid, label, onHover, onSelect, onLeave, caption, levels, inverted=false, pixelAspect=1 }) {
  const lastHoverKey = React.useRef("");
  React.useEffect(() => { lastHoverKey.current = ""; }, [grid, !!onHover]);
  if (!grid?.length || !grid[0]?.length) {
    return h("p", { className: "text-xs text-muted-foreground" }, "暂无二维切片矩阵");
  }
  const rows = grid.length,
    cols = grid[0].length;
  let minV = Infinity,
    maxV = -Infinity;
  for (const r of grid) {
    for (const v of r) {
      if (!Number.isFinite(v)) continue;
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    }
  }
  const span = maxV - minV;
  const cellH = Math.min(14, 260 / (cols * pixelAspect), 220 / rows);
  const cellW = cellH * pixelAspect;
  function resolveCell(event) {
    const ds = event?.target?.dataset;
    if (!ds || ds.row === undefined || ds.col === undefined) return null;
    const rIdx = Number(ds.row), cIdx = Number(ds.col);
    if (!Number.isInteger(rIdx) || !Number.isInteger(cIdx) || !grid[rIdx] || cIdx < 0 || cIdx >= cols) return null;
    return { i: cIdx, j: rIdx, value: grid[rIdx][cIdx], key: rIdx + "-" + cIdx };
  }
  return h(
    "div",
    { className: "space-y-1" },
    h("div", { className: "text-[11px] font-medium text-muted-foreground" }, label),
    caption && h("div", { className: "text-[11px] text-muted-foreground" }, caption),
    h(
      "svg",
      {
        width: cols * cellW,
        height: rows * cellH,
        viewBox: `0 0 ${cols * cellW} ${rows * cellH}`,
        className: "max-w-full rounded-lg border bg-slate-950",
        "aria-label": label,
        onMouseLeave: onLeave && (() => { lastHoverKey.current = ""; onLeave(); }),
        onClick: onSelect ? (e) => { const hit = resolveCell(e); if (hit) onSelect({ i: hit.i, j: hit.j, value: hit.value }); } : undefined,
        onMouseMove: onHover ? (e) => { const hit = resolveCell(e); if (hit && lastHoverKey.current !== hit.key) { lastHoverKey.current = hit.key; onHover({ i: hit.i, j: hit.j, value: hit.value }); } } : undefined,
      },
      grid.flatMap((row, rIdx) =>
        row.map((val, cIdx) => {
          const fraction = levels ? levels[rIdx][cIdx] : minV === maxV ? 0.5 : Number.isFinite(span) ? (val - minV) / span : (val/2 - minV/2) / (maxV/2 - minV/2);
          const t = inverted ? 1-fraction : fraction;
          const lum = Math.round(18 + t * 225);
          const blue = Math.min(255, Math.round(50 + t * 205));
          return h("rect", {
            key: rIdx + "-" + cIdx,
            x: cIdx * cellW,
            y: rIdx * cellH,
            width: cellW,
            height: cellH,
            fill: (levels ? fraction != null : Number.isFinite(val))?`rgb(${Math.round(lum * 0.75)},${lum},${blue})`:({"+Inf":"#dd7652","-Inf":"#577fae","NaN":"#787887"}[val] || "#515565"),
            "data-row":rIdx,"data-col":cIdx,
          });
        }),
      ),
    ),
  );
});

function VolumeViewer({ data, selection, pending, select }) {
  const [hover,setHover] = React.useState(null);
  React.useEffect(() => { if (pending) setHover(null); }, [pending]);
  const dims=data.dimensions;
  const {cursor, spacing, text, world}=volumeReadout(data, selection, hover, pending);
  function renderPlane(name) {
    const plane=volumePlane(data,name,spacing);
    const probe=!pending && plane.probe;
    return h(HeatmapSlice,{
      key:name,grid:data.slices[name],label:name.toUpperCase()+" 正交切面",inverted:data.inverted,
      pixelAspect:plane.pixelAspect,caption:plane.caption,
      onHover:probe ? hit=>setHover(probe(hit)) : undefined,
      onLeave:()=>setHover(null),
      onSelect:probe ? hit=>{
        const {pos}=probe(hit);
        select({sliceX:pos[0],sliceY:pos[1],sliceZ:pos[2]});
      } : undefined,
    });
  }
  return h("div",{"data-science-viewer":"volume","data-volume-path":data.path,className:"space-y-3"},
    h("output",{"aria-label":"体素维度",className:"font-mono"},`I × J × K: ${dims.join(" × ")}`),
    h("p",{"aria-label":"体素间距"},`体素间距 ${spacing.map(v=>v??"未知").join(" × ")} ${data.unit==="unknown"?"单位未知":data.unit||""}`),
    data.stats&&h("p",{className:"text-xs"},pending?"正在读取全帧统计…":`当前帧全部有限体素（${data.stats.finiteCount}） · 范围 [${data.stats.min}, ${data.stats.max}] · 均值 ${data.stats.mean}`),
    ...volumeAxes.map((axis,i)=>dims[i]>1&&h("label",{key:axis,className:"flex items-center gap-2 text-xs"},
      h("span",null,`${axis.toUpperCase()} 轴切片 (${cursor[i]} / ${dims[i]-1})`),
      h("input",{type:"range","aria-label":axis.toUpperCase()+" 轴切片",min:0,max:dims[i]-1,value:cursor[i],
        onChange:e=>select({[sliceKey(axis)]:Number(e.target.value)})}))),
    data.frames>1&&h("label",null,"时间帧 ",h("input",{type:"number","aria-label":"时间帧",min:0,max:data.frames-1,value:selection.frame??data.frame,
      onChange:e=>{
        const frame=Number(e.target.value);
        if(e.target.value!==""&&validIndex(frame,data.frames))select({frame});
        else e.target.value=selection.frame??data.frame;
      }})),
    h("output",{"aria-label":"体素读数",className:"block font-mono text-xs"},text),
    !pending&&h("output",{"aria-label":"物理坐标",className:"block font-mono text-xs"},
      world?`${data.worldSpace||"World"} (${world.join(", ")}) ${data.unit||""}`:"物理坐标未知"),
    h("div",{className:"flex flex-wrap gap-3","aria-busy":String(pending)},...["xy","xz","yz"].map(renderPlane)));
}

const CPK_COLORS = { H: "#e2e8f0", C: "#475569", N: "#2563eb", O: "#dc2626", S: "#ca8a04", P: "#ea580c" };

function MoleculeViewer({ data, select }) {
  const [yaw, setYaw] = React.useState(28);
  const atoms = data.atoms || [];
  const bonds = data.bonds || [];
  const altLocs = Array.isArray(data.availableAltLocs) ? data.availableAltLocs : [];
  const modelCount = Number(data.modelCount || 1);
  const molCount = Number(data.moleculeCount || 1);
  const rad = (yaw * Math.PI) / 180;
  const cos = Math.cos(rad),
    sin = Math.sin(rad);
  const projected = atoms.map((a) => ({
    ...a,
    px: a.x * cos - a.z * sin,
    py: a.y,
    pz: a.x * sin + a.z * cos,
  }));
  const xs = projected.map((p) => p.px),
    ys = projected.map((p) => p.py);
  const minX = Math.min(...xs, -1),
    maxX = Math.max(...xs, 1);
  const minY = Math.min(...ys, -1),
    maxY = Math.max(...ys, 1);
  const scale = 220 / Math.max(maxX - minX, maxY - minY, 1.5);
  const mapPt = (p) => [40 + (p.px - minX) * scale, 240 - (p.py - minY) * scale];

  return h(
    "div",
    { "data-science-viewer": "molecule", className: "space-y-2.5" },
    h(
      "div",
      { className: "flex flex-wrap items-center gap-2 text-xs" },
      h("span", {"data-drawn-atoms":atoms.length},`原子 · 实绘 ${atoms.length} / 源总数 ${data.atomCount}`),
      h("span", {"data-drawn-bonds":bonds.length},`${data.bondSource==="distance"?"按距离推断的连接":data.bondSource==="unknown"?"未提供键记录":"文件键记录"} · 实绘 ${bonds.length} / 总数 ${data.bondCount}`),
      data.availableBlocks?.length > 1 && h("label", null, "CIF 数据块 ",
        h(StudioSelect, { value: data.selectedBlock, onChange: e => select?.({ dataBlock: e.target.value, model: undefined, altLoc: undefined }) },
          data.availableBlocks.map(block => h("option", { key: block, value: block }, block)))),
      altLocs.length > 1 &&
        h(
          "label",
          { className: "inline-flex items-center gap-1" },
          h("span", { className: "text-muted-foreground" }, "构象 altLoc"),
          h(
            StudioSelect,
            {
              "aria-label": "PDB 备选构象 altLoc",
              value: data.selectedAltLoc || altLocs[0],
              onChange: (e) => select?.({ altLoc: e.target.value }),
              className: "rounded border bg-background px-1.5 py-0.5 text-xs",
            },
            altLocs.map((loc) => h("option", { key: loc, value: loc }, loc)),
          ),
        ),
      modelCount > 1 &&
        h(
          "label",
          { className: "inline-flex items-center gap-1" },
          h("span", { className: "text-muted-foreground" }, "MODEL 帧"),
          h(
            StudioSelect,
            {
              "aria-label": "PDB 模型帧",
              value: data.selectedModel || 1,
              onChange: (e) => select?.({ model: Number(e.target.value) }),
              className: "rounded border bg-background px-1.5 py-0.5 text-xs",
            },
            Array.from({ length: modelCount }, (_, i) => h("option", { key: i + 1, value: i + 1 }, `MODEL ${i + 1}`)),
          ),
        ),
      molCount > 1 &&
        h(
          "label",
          { className: "inline-flex items-center gap-1" },
          h("span", { className: "text-muted-foreground" }, "SDF 分子"),
          h(
            StudioSelect,
            {
              "aria-label": "SDF 分子序号",
              value: data.selectedMolecule ?? 0,
              onChange: (e) => select?.({ moleculeIndex: Number(e.target.value) }),
              className: "rounded border bg-background px-1.5 py-0.5 text-xs",
            },
            Array.from({ length: molCount }, (_, i) => h("option", { key: i, value: i }, `#${i + 1}`)),
          ),
        ),
      data.preview?.truncated&&h("p",{role:"status"},"预览已截断。"+data.preview.selection+
        "。两端可绘的键 "+data.preview.drawableBonds+"，原子上限 "+data.preview.atomLimit+"，键上限 "+data.preview.bondLimit+"。"),
      h(
        "label",
        { className: "ml-auto flex items-center gap-1.5" },
        h("span", { className: "text-muted-foreground" }, "三维旋转"),
        h("input", {
          type: "range",
          "aria-label": "分子旋转角度",
          min: 0,
          max: 360,
          value: yaw,
          onChange: (e) => setYaw(Number(e.target.value)),
          className: "w-28",
        }),
      ),
    ),
    h(
      "svg",
      { width: 320, height: 280, viewBox: "0 0 320 280", className: "max-w-full rounded-xl border bg-slate-950/90" },
      bonds.map(([i, j], idx) => {
        if (!projected[i] || !projected[j]) return null;
        const [x1, y1] = mapPt(projected[i]),
          [x2, y2] = mapPt(projected[j]);
        const order=data.bondOrders?.[idx];
        const offsets=order===2?[-2,2]:order===3?[-3,0,3]:[0];
        const length=Math.hypot(x2-x1,y2-y1)||1;
        return h("g",{key:"b"+idx,"data-bond-order":order??null},
          h("title",null,`键 ${i+1}–${j+1} · ${Math.hypot(atoms[i].x-atoms[j].x,atoms[i].y-atoms[j].y,atoms[i].z-atoms[j].z).toFixed(2)} Å`),
          offsets.map(off=>{const dx=off*(y2-y1)/length,dy=off*(x1-x2)/length;
            return h("line",{key:off,x1:x1+dx,x2:x2+dx,y1:y1+dy,y2:y2+dy,stroke:"#94a3b8",strokeWidth:2});}));
      }),
      projected.map((a, idx) => {
        const [cx, cy] = mapPt(a);
        return h(
          "g",
          { key: "a" + idx },
          h("circle", {
            cx,
            cy,
            r: a.element === "H" ? 4.5 : 7,
            fill: CPK_COLORS[a.element] || "#14b8a6",
            stroke: "#0f172a",
            strokeWidth: 1,
          }),
          h("title", null, `${a.name} (${a.element}) [${a.x}, ${a.y}, ${a.z}]`),
        );
      }),
    ),
  );
}

function GeometryViewer({data}) {
  const [yaw,setYaw]=React.useState(25), [pitch,setPitch]=React.useState(18);
  const [active,setActive]=React.useState(0);
  const isMesh=data.category==="mesh";
  const rows=isMesh?data.triangles:data.points, ids=isMesh?data.triangleIds:data.pointIds;
  const plotted = useMemoSafe(() => {
    const [lo,hi]=data.bounds;
    const center=lo.map((a,i)=>a/2+hi[i]/2);
    const radius=Math.hypot(...lo.map((v,i)=>hi[i]/2-v/2))||1;
    const r=Math.PI/180, ca=Math.cos(yaw*r), sa=Math.sin(yaw*r), cb=Math.cos(pitch*r), sb=Math.sin(pitch*r);
    function project(p){
      const [x,y,z]=p.slice(0,3).map((v,i)=>(v-center[i])/radius);
      const u=x*ca-z*sa, w=x*sa+z*ca;
      return [152+124*u,137-124*(y*cb-w*sb),y*sb+w*cb];
    }
    return rows.map((v,i)=>{
      const projected=(isMesh?v:[v]).map(project);
      return {i, projected, z:projected.reduce((s,p)=>s+p[2],0)/projected.length};
    }).sort((a,b)=>a.z-b.z);
  }, [rows, data.bounds, isMesh, yaw, pitch]);
  const row=rows[active];
  const xyz=p=>"("+p.slice(0,3).join(", ")+")";
  const value=isMesh?row.map(xyz).join(" / "):xyz(row)+(row.length===6?" · RGB ("+row.slice(3).join(", ")+")":"");
  const label=isMesh?"面":"点";
  return h("div",{"data-science-viewer":data.category,"data-geometry-path":data.path,className:"space-y-2 text-xs"},
    h("output",{"aria-label":isMesh?"网格测量":"点云统计",className:"font-mono"},
      isMesh?`三角面片 ${data.triangleCount} · 表面积 ${data.surfaceArea}`:`点云顶点数 ${data.vertexCount} · 已采样 ${rows.length} 点`+(data.invalidPointCount?` · 无效坐标 ${data.invalidPointCount}`:"")),
    h("svg",{viewBox:"0 0 304 274","aria-label":isMesh?"网格投影":"点云投影",className:"max-h-64 w-full rounded-lg bg-slate-950"},
      plotted.map(({i,projected:p})=>{
        const common={key:i,"data-source-index":ids[i],onClick:()=>setActive(i)};
        if(isMesh) return h("polygon",{...common,points:p.map(v=>v.slice(0,2).join(",")).join(" "),
          fill:i===active?"#cd9753":"#537a8a",stroke:"#b8d9df",strokeWidth:1});
        const rgb=rows[i].slice(3);
        return h("circle",{...common,cx:p[0][0],cy:p[0][1],r:i===active?5:4,
          fill:rgb.length?"rgb("+rgb.join(",")+")":"#82bbc9",stroke:i===active?"white":"#1a2730"});
      })),
    h("output",{"aria-label":"几何读数",className:"block font-mono"},label+" #"+(ids[active]+1)+" · "+value),
    h("label",null,"选取"+label,h("input",{type:"range",min:0,max:rows.length-1,value:active,
      "aria-label":"选择"+label,onChange:e=>setActive(+e.target.value)})),
    [[yaw,setYaw,"水平旋转"],[pitch,setPitch,"垂直旋转"]].map(([v,set,name])=>
      h("label",{key:name,className:"flex items-center gap-2"},name,h("input",{type:"range",min:-180,max:180,
        value:v,"aria-label":name,onChange:e=>set(+e.target.value)}))),
    isMesh&&data.triangleCount>rows.length&&h("p",null,`图中抽样 ${rows.length} 面，面积按全网格计算。`));
}

function AlignmentView({data}) {
  const [row,setRow]=React.useState(0),[col,setCol]=React.useState(0);
  const seq=data.sequences[row],offset=Math.min(col,Math.max(0,seq.length-1));
  return h("div",{"data-science-viewer":"alignment",className:"space-y-2 text-xs"},
    h("p",null,`序列条数 ${data.sequenceCount} · ${data.aligned?"比对长度":"序列不等长，最长"} ${data.alignmentLength}`),
    h("div",{style:{height:"270px"},className:"flex min-w-0 flex-col"},
      React.Suspense ? h(React.Suspense,{fallback:h("p",{role:"status"},"载入比对画布")},h(LazySequenceCanvas,{text:data.sourceText,name:data.path})) : h(LazySequenceCanvas,{text:data.sourceText,name:data.path})),
    h("label",null,"序列",h(StudioSelect,{"aria-label":"选择序列",value:row,
      onChange:e=>{setRow(+e.target.value);setCol(0);}},data.sequences.map((s,i)=>h("option",{key:i,value:i},s.id)))),
    h("label",null,"起始列",h("input",{type:"number",min:1,max:seq.length,value:offset+1,"aria-label":"序列起始列",
      onChange:e=>setCol(Math.max(0,Number(e.target.value)-1))})),
    h("output",{"aria-label":"序列读数",className:"block break-all font-mono"},
      seq.id+" ["+(offset+1)+"–"+Math.min(seq.length,offset+80)+"] "+seq.sequence.slice(offset,offset+80)));
}

function FlatTree({nodes,rootIndex}){
  const [folded,setFolded]=React.useState(()=>new Set());
  const pending=[[rootIndex,0]],rows=[];
  while(pending.length){
    const [id,depth]=pending.pop(),node=nodes[id],children=node.children;
    const label=(node.name||node.support||"内部节点")+(node.length==null?"":" :"+node.length);
    const toggle=()=>setFolded(previous=>{
      const next=new Set(previous);
      if(next.has(id))next.delete(id);else next.add(id);
      return next;
    });
    rows.push(h("div",{key:id,style:{paddingLeft:Math.min(depth,24)*8}},
      children.length?h("button",{onClick:toggle,"aria-expanded":!folded.has(id)},label):h("span",{"data-leaf":node.name},label)));
    if(!folded.has(id))for(let i=children.length-1;i>=0;i--)pending.push([children[i],depth+1]);
  }
  return h("div",{className:"max-h-96 overflow-auto"},rows);
}

function TreeNodeList({node,depth=0}) {
  const [folded,setFolded]=React.useState(false);
  const internal=node.children.length>0;
  const label=node.name||(node.support?"支持度 "+node.support:"内部节点");
  const title=label+(node.length==null?"":" :"+node.length);
  return h("div",{style:{marginLeft:depth?12:0},className:"py-0.5 font-mono text-xs"},
    internal?h("button",{type:"button","aria-expanded":!folded,onClick:()=>setFolded(!folded)},(folded?"▸ ":"▾ ")+title):
      h("span",{"data-leaf":node.name},"• "+title),
    !folded&&node.children.map((child,i)=>h(TreeNodeList,{key:i,node:child,depth:depth+1})));
}

function OfficePrecisionView({ data, select }) {
  const [showAllWarnings, setShowAllWarnings] = React.useState(false);
  const warnings = data.precisionWarnings || [];
  const shownWarnings = showAllWarnings ? warnings : warnings.slice(0, 8);
  return h(
    "div",
    { "data-science-viewer": data.category, className: "space-y-2.5 text-xs" },
    ["csv","tsv"].includes(data.format) && h("label",null,"预览小数位",
      h(StudioSelect,{"aria-label":"预览小数位",value:data.displayDecimals??"source",
        onChange:e=>select(e.target.value==="source"?{}:{display_decimals:Number(e.target.value)})},
        h("option",{value:"source"},"源文本"),...Array.from({length:16},(_,i)=>h("option",{key:i,value:i},i)))),
    data.rows!=null && h("p",null,`共 ${data.rows} 行 · ${data.columns.length} 列`),
    warnings.length > 0 &&
      h(
        "div",
        { role: "alert", className: "rounded-xl border border-amber-500/40 bg-amber-500/10 p-2.5 text-xs" },
        h("p", { className: "font-semibold" }, `检测到 ${warnings.length} 处显示格式四舍五入精度掩盖告警（IEEE-754 核查）`),
        shownWarnings.map((w, i) =>
          h(
            "p",
            { key: i, className: "mt-1 font-mono" },
            `${w.sheet}!${w.cell}：显示为 "${w.displayedAs}"（格式 ${w.numberFormat}），真实底层值 = ${w.rawValue}${w.formula ? " · 公式 =" + w.formula : ""}`,
          ),
        ),
        warnings.length > 8 &&
          h(
            "button",
            {
              type: "button",
              "aria-label": showAllWarnings ? "收起精度告警" : `展开全部 ${warnings.length} 处告警`,
              onClick: () => setShowAllWarnings((v) => !v),
              className: "mt-1.5 rounded-full border border-amber-500/40 px-2.5 py-0.5 text-[11px] font-medium hover:bg-amber-500/15",
            },
            showAllWarnings ? "收起告警" : `展开全部 ${warnings.length} 处告警`,
          ),
      ),
    data.sheets?.map((sh) =>
      h(
        "div",
        { key: sh.name, className: "rounded-xl border bg-card/50 p-2.5 space-y-1.5" },
        h("h4", { className: "font-semibold" }, `工作表：${sh.name}`),
        sh.truncated && h("p",null,"已达到单元格预览上限，仅展示部分数据。"),
        h(
          "div",
          { className: "max-h-56 overflow-auto" },
          h(
            "table",
            { className: "w-full border-collapse font-mono text-[11px]" },
            h(
              "thead",
              null,
              h(
                "tr",
                { className: "border-b text-left text-muted-foreground" },
                h("th", { className: "py-1 pr-2" }, "单元格"),
                h("th", { className: "py-1 pr-2" }, "显示值"),
                h("th", { className: "py-1 pr-2" }, "底层全精度值"),
                h("th", { className: "py-1 pr-2" }, "公式"),
                h("th", { className: "py-1" }, "显示格式"),
              ),
            ),
            h(
              "tbody",
              null,
              (sh.cells || []).map((c) =>
                h(
                  "tr",
                  { key: c.ref, className: "border-b border-border/50" },
                  h("td", { className: "py-1 pr-2 font-semibold" }, c.ref),
                  h("td", { "data-field":"display",title:c.displayStatus==="general-preview"?"常规格式预览，Excel 会随列宽调整":undefined,className:"py-1 pr-2" }, c.displayedAs ?? (c.displayStatus==="field-width"?"超出显示宽度":c.displayStatus==="unsupported-format"?"格式未解析":c.type==="formula"?"无缓存值":c.missing==="system"?"系统缺失":"")),
                  h("td", { "data-field":"raw",className:"py-1 pr-2" }, c.rawValue ?? c.value ?? "",c.missing==="user"?"（用户缺失码）":null),
                  h("td", { className: "py-1 pr-2 text-muted-foreground" }, c.formula ? "=" + c.formula : c.sharedFormulaSource ? "共享公式 · "+c.sharedFormulaSource : ""),
                  h("td", { className: "py-1 text-muted-foreground" }, c.numberFormat || ""),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
    data.paragraphs &&
      h(
        "div",
        { className: "space-y-1 rounded-xl border bg-card/40 p-3 leading-relaxed" },
        data.paragraphs.map((p, i) => h("p", { key: i }, p)),
      ),
    data.slides &&
      data.slides.map((s) =>
        h(
          "div",
          { key: s.slide, className: "rounded-xl border bg-card/40 p-2.5" },
          h("p", { className: "font-semibold" }, s.slide),
          (s.lines || []).map((ln, idx) => h("p", { key: idx, className: "mt-0.5 text-muted-foreground" }, "• " + ln)),
        ),
      ),
    data.pages?.map((p,i)=>{
      const labels=new Map(p.nodes.map(n=>[n.id,n.label||n.id]));
      return h("section",{key:i,"aria-label":"图稿连接"},
        h("h4",null,p.name),h("p",null,`节点 ${p.nodes.length} · 连线 ${p.edges.length}`),
        p.nodes.map(n=>h("span",{key:n.id,className:"mr-2"},n.label||n.id)),
        p.edges.map((e,j)=>h("p",{key:j},(labels.get(e.source)||e.source||"自由端点")+" → "+(labels.get(e.target)||e.target||"自由端点")+(e.label?" · "+e.label:""))));
    }),
    data.xmlPreview && h("details",null,h("summary",null,"查看 XML"),h("pre",null,data.xmlPreview)),
  );
}

export function resolveScienceTargetPath(file) {
  if (file?.stagedPath) return file.stagedPath;
  const stagedMatch = String(file?.text || "").match(/工程内路径:\s*([^\s|\]]+)/);
  if (stagedMatch?.[1] && (!file?.path || file.path === file?.name)) {
    return stagedMatch[1];
  }
  return file?.path || stagedMatch?.[1] || file?.name || "";
}

function ArrayViewer({data, select}) {
  const [probe, setProbe] = React.useState({i:0, j:0});
  const isComplex = Boolean(data.isComplex || data.complexView || String(data.dtype || "").toLowerCase().includes("complex"));
  const picker = data.arrays.length > 0 && h("label", {className:"flex items-center gap-2"}, "数据集",
      h(StudioSelect, {"aria-label":"数组数据集", value:data.dataset,
        onChange:e=>select({dataset:e.target.value, ...(data.complexView ? {complexView:data.complexView} : {})})},
        data.arrays.map(name=>h("option",{key:name,value:name},name))));
  const complexPicker = isComplex && h("label", {className:"flex items-center gap-2"}, "复数视图",
      h(StudioSelect, {"aria-label":"复数数组视图", value:data.complexView || "magnitude",
        onChange:e=>select({...(data.dataset ? {dataset:data.dataset} : {}), ...(data.index?.length ? {index:data.index} : {}), complexView:e.target.value})},
        [["magnitude","模长 |z|"],["phase","相位 arg(z)"],["real","实部 Re"],["imag","虚部 Im"]].map(([k,lbl])=>h("option",{key:k,value:k},lbl))));
  if (data.memberError) return h("div",{"data-science-viewer":"array","data-array-path":data.path},
    picker, complexPicker, h("p",{role:"alert"},data.memberError));
  const {shape, index, slice, sampleCoordinates:coords} = data;
  const hasValue = slice.length > 0 && slice[0].length > 0;
  const position = [...index];
  if (shape.length >= 2) position.push(coords.rows[probe.j]);
  if (shape.length >= 1) position.push(coords.cols[probe.i]);
  return h("div", {"data-science-viewer":"array", "data-array-path":data.path, className:"space-y-2.5 text-xs"},
    h("div",{className:"flex flex-wrap items-center gap-3"},picker,complexPicker),
    h("p", {"aria-label":"数组元数据", className:"font-mono"},
      `维度 [${shape.join(", ")}] · 类型 ${data.dtype}` + (data.order ? ` · ${data.order} 序` : "") + (data.format==="nc"?" · 原始存储值":"")),
    data.storageAttributes && Object.keys(data.storageAttributes).length>0 &&
      h("p",{"aria-label":"存储属性",className:"font-mono"},
        Object.entries(data.storageAttributes).map(([k,v])=>k+"="+v).join(" · ")),
    index.map((n, axis)=>h("label",{key:axis,className:"flex items-center gap-2"},
      `第 ${axis} 轴索引 (${n}/${Math.max(0,shape[axis]-1)})`,
      h("input",{type:"range",min:0,max:Math.max(0,shape[axis]-1),value:n,disabled:shape[axis]<=1,
        "aria-label":`第 ${axis} 轴索引`,
        onChange:e=>select({...(data.dataset ? {dataset:data.dataset} : {}),
          index:index.map((v,i)=>i===axis?Number(e.target.value):v)})}))),
    h("output",{"aria-label":"数组读数",className:"block font-mono"},
      hasValue ? `[${position.join(", ")}] = ${slice[probe.j][probe.i]}` : "空数组"),
    h("p",{className:"text-muted-foreground"},
      `显示网格中 NaN ${data.nonfinite.NaN} · +Inf ${data.nonfinite["+Inf"]} · -Inf ${data.nonfinite["-Inf"]}`),
    hasValue && h(HeatmapSlice,{grid:slice,levels:data.levels,label:"二维数组切片预览",onHover:setProbe,onSelect:setProbe}));
}

export function ScientificFileViewer(props) {
  return h(ScientificFileContents,{...props,key:JSON.stringify([props.project,resolveScienceTargetPath(props.file),props.file?.ticket,props.file?.sha256])});
}

function ScientificFileContents({project,file,request}) {
  const [selection,setSelection]=React.useState({});
  const [state, setState] = React.useState({ loading: true, data: null, error: "" });
  const targetPath = resolveScienceTargetPath(file);
  const item = React.useRef({path:targetPath,...(file?.ticket && {ticket:file.ticket}),...(file?.sha256 && {sha256:file.sha256})});

  React.useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    setState((prev) => ({ loading: true, data: prev?.data ?? null, error: "" }));
    async function inspect() {
      try {
        const data = await request("science-inspect", {project,item:item.current,options:selection}, signal);
        if (signal.aborted) return;
        if (data?.category === "volume" || selection.sliceX != null) {
          checkVolume(data, selection);
          item.current = checkedPreviewItem(item.current, data);
        }
        setState({ loading:false, data, selection, error:"" });
      } catch (err) {
        if (!signal.aborted) setState({ loading:false, data:null, error:err?.message || "读取科学格式失败" });
      }
    }
    const timer = selection.sliceX != null ? setTimeout(inspect, 80) : undefined;
    if (selection.sliceX == null) inspect();
    return () => { clearTimeout(timer); controller.abort(); };
  }, [project, targetPath, selection, file?.ticket, file?.sha256]);

  if (state.loading && !state.data) {
    return h("p", { role: "status", className: "text-xs text-muted-foreground" }, `正在解析科学数据文件 ${targetPath}…`);
  }
  if (state.error || !state.data) {
    return h("p", { role: "alert", className: "text-xs text-destructive" }, state.error || "无法预览该科学文件");
  }
  const d = state.data;
  if (d.category === "volume") {
    return h(
      "div",
      { className: state.loading ? "space-y-2.5 opacity-80 transition-opacity" : "space-y-2.5" },
      h(VolumeViewer, { data:d, selection, pending:state.loading || state.selection !== selection,
        select:patch=>setSelection(old=>({...volumeSelection(d), ...old, ...patch})) }),
      h(Webgl3DBridge, { kind: "volume",geometry:d, project, path:d.path||targetPath,file:{...d.member,sha256:d.sourceSha256},request }),
    );
  }
  if (d.category === "molecule") {
    return h(
      "div",
      { className: "space-y-2.5" },
      h(MoleculeViewer, { data: d, select: (patch) => setSelection((old) => ({ ...old, ...patch })) }),
      h(Webgl3DBridge, { kind: "molecule", project, path:d.path||targetPath,file:{...d.member,sha256:d.sourceSha256},request }),
    );
  }
  if (d.category === "array") {
    return h(ArrayViewer,{data:d, select:next=>{
      setState(prev => ({loading:true, data:prev?.data ?? null, error:""}));
      setSelection(next);
    }});
  }
  if (d.category === "point-cloud" || d.category === "mesh") {
    return h(
      "div",
      { className: "space-y-2.5" },
      h(GeometryViewer, { data: d }),
      d.category === "mesh" && h(Webgl3DBridge, { kind: "mesh", project, path:d.path||targetPath,file:{...d.member,sha256:d.sourceSha256},request }),
    );
  }
  if (d.category === "alignment") {
    return h(AlignmentView,{data:d});
  }
  if (d.category === "tree") {
    return h(
      "div",
      { "data-science-viewer": "tree", role: "group", "aria-roledescription": "系统发育树", className: "space-y-2 text-xs" },
      h("p", { className: "text-muted-foreground" }, `叶节点数：${d.leafCount}`),
      h("div", { className: "rounded-xl border bg-card/50 p-2.5" }, d.nodes?h(FlatTree,{nodes:d.nodes,rootIndex:d.rootIndex}):h(TreeNodeList,{node:d.root})),
    );
  }
  return h(OfficePrecisionView, { data:d,select:setSelection });
}
