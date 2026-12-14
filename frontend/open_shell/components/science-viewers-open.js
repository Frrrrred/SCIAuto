// Clean-Room MIT 30+ Scientific Format Viewers for SCIAuto Open Shell
// Covers Cryo-EM/MRI volumes, 3D Molecules, 3D Meshes & Point Clouds, N-D Tensors, Sequence Alignments, Phylogenetic Trees & IEEE-754 Office/Tabular Audits.
import { n as react } from "./sciauto-jsx-runtime.js";
import { t as Button } from "./sciauto-button-primitive.js";
import { mrcVolume } from "../../ui/mrc-volume.mjs";
import * as moleculeInputMod from "../../ui/molecule-input.mjs";
import * as pointCloudMod from "../../ui/point-cloud.mjs";
import * as meshMetricsMod from "../../ui/mesh-metrics.mjs";
import * as alignmentSelMod from "../../ui/alignment-selection.mjs";
import * as treeFoldingMod from "../../ui/tree-folding.mjs";
import * as arrayIndexMod from "../../ui/array-index.mjs";
import { PdfFrame, pdfBytes, usePreviewJob } from "./pdf-preview.js";
import { triggerBlobDownload } from "../api/rpc-client.js";
import * as _studioPrim from "../../ui/studio-primitives.js";
const StudioSelect = _studioPrim.StudioSelect || _studioPrim.t;

const React = react(),
  h = React.createElement;

export const SCIENCE_EXTENSIONS_RE =
  /\.(mrc|map|rec|nii|nii\.gz|dcm|dicom|pdb|ent|cif|mmcif|sdf|mol|xyz|ply|pcd|stl|obj|vtk|npy|npz|h5|hdf5|mat|nc|fasta|fa|afa|faa|fna|aln|clustal|nwk|tre|newick|csv|tsv|sav|zsav|xlsx|docx|pptx|drawio)$/i;

export const SCIENTIFIC_HELPER_MODULES = {
  mrcVolume,
  moleculeInputMod,
  pointCloudMod,
  meshMetricsMod,
  alignmentSelMod,
  treeFoldingMod,
  arrayIndexMod,
};

export function isScientificPreviewFile(nameOrPath) {
  return SCIENCE_EXTENSIONS_RE.test(String(nameOrPath || "").trim());
}

export function resolveScienceTargetPath(file) {
  if (file?.stagedPath) return file.stagedPath;
  const stagedMatch = String(file?.text || "").match(/工程内路径:\s*([^\s|\]]+)/);
  if (stagedMatch?.[1] && (!file?.path || file.path === file?.name)) {
    return stagedMatch[1];
  }
  return file?.path || stagedMatch?.[1] || file?.name || "";
}

function HeatmapSlice({ grid, label, onHover, onSelect, levels, inverted = false, pixelAspect = 1 }) {
  const lastHoverKey = React.useRef("");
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
  const safeAspect = Number.isFinite(pixelAspect) && pixelAspect > 0 ? pixelAspect : 1;
  const cellH = Math.max(3, Math.min(14, 240 / (cols * safeAspect), 200 / rows));
  const cellW = cellH * safeAspect;

  function resolveCell(event) {
    const ds = event?.target?.dataset;
    if (!ds || ds.row === undefined || ds.col === undefined) return null;
    const rIdx = Number(ds.row),
      cIdx = Number(ds.col);
    if (!Number.isInteger(rIdx) || !Number.isInteger(cIdx) || !grid[rIdx]) return null;
    return { i: cIdx, j: rIdx, value: grid[rIdx][cIdx], key: `${rIdx}-${cIdx}` };
  }

  return h(
    "div",
    { className: "space-y-1" },
    h("div", { className: "text-[11px] font-medium text-muted-foreground" }, label),
    h(
      "svg",
      {
        width: Math.round(cols * cellW),
        height: Math.round(rows * cellH),
        viewBox: `0 0 ${cols * cellW} ${rows * cellH}`,
        className: "sciauto-science-canvas",
        "aria-label": label,
        onClick: onSelect
          ? (e) => {
              const hit = resolveCell(e);
              if (hit) onSelect({ i: hit.i, j: hit.j, value: hit.value });
            }
          : undefined,
        onMouseMove: onHover
          ? (e) => {
              const hit = resolveCell(e);
              if (hit && lastHoverKey.current !== hit.key) {
                lastHoverKey.current = hit.key;
                onHover({ i: hit.i, j: hit.j, value: hit.value });
              }
            }
          : undefined,
      },
      grid.flatMap((row, rIdx) =>
        row.map((val, cIdx) => {
          const fraction = levels
            ? levels[rIdx]?.[cIdx]
            : minV === maxV
              ? 0.5
              : Number.isFinite(span) && span > 0
                ? (val - minV) / span
                : 0.5;
          const t = inverted ? 1 - fraction : fraction;
          const lum = Math.round(18 + (Number.isFinite(t) ? t : 0) * 225);
          const blue = Math.min(255, Math.round(50 + (Number.isFinite(t) ? t : 0) * 205));
          const fill = (levels ? fraction != null : Number.isFinite(val))
            ? `rgb(${Math.round(lum * 0.75)},${lum},${blue})`
            : ({ "+Inf": "#dd7652", "-Inf": "#577fae", NaN: "#787887" }[val] || "#515565");
          return h("rect", {
            key: `${rIdx}-${cIdx}`,
            x: cIdx * cellW,
            y: rIdx * cellH,
            width: cellW,
            height: cellH,
            fill,
            "data-row": rIdx,
            "data-col": cIdx,
          });
        }),
      ),
    ),
  );
}

function VolumeViewer({ data, select }) {
  const [hover, setHover] = React.useState(null);
  const [draftSlices, setDraftSlices] = React.useState({});
  const debounceTimer = React.useRef(null);
  const keys = ["x", "y", "z"];
  const dims = Array.isArray(data.dimensions) ? data.dimensions : [1, 1, 1];
  const spacing = Array.isArray(data.spacing) ? data.spacing : [1, 1, 1];

  React.useEffect(() => {
    setDraftSlices({});
  }, [data.sliceIndices?.x, data.sliceIndices?.y, data.sliceIndices?.z]);
  React.useEffect(() => () => clearTimeout(debounceTimer.current), []);

  const cursor = keys.map((k) => (draftSlices[k] !== undefined ? draftSlices[k] : (data.sliceIndices?.[k] ?? 0)));

  function onAxisSlide(axis, nextVal) {
    setDraftSlices((prev) => ({ ...prev, [axis]: nextVal }));
    clearTimeout(debounceTimer.current);
    debounceTimer.current = setTimeout(() => select?.({ ["slice" + axis.toUpperCase()]: nextVal }), 80);
  }

  function probe(plane, i, j, value) {
    const pos = cursor.slice();
    const coords = data.sampleCoordinates?.[plane];
    if (coords) {
      pos[keys.indexOf(plane[0])] = coords.cols?.[i] ?? i;
      pos[keys.indexOf(plane[1])] = coords.rows?.[j] ?? j;
    }
    return { pos, value, scope };
  }

  const scope = JSON.stringify([data.path, data.frame, cursor]);
  const active = hover?.scope === scope ? hover : { pos: cursor, value: data.selectedValue };
  const world = data.affine?.slice(0, 3).map((row) =>
    Number((row[3] + active.pos.reduce((sum, v, i) => sum + v * row[i], 0)).toFixed(6)),
  );

  return h(
    "div",
    { "data-science-viewer": "volume", "data-volume-path": data.path, className: "space-y-2.5 text-xs" },
    h("div", { className: "flex flex-wrap items-center justify-between gap-2" },
      h("output", { "aria-label": "体素维度", className: "font-mono font-medium text-foreground" }, `I × J × K: ${dims.join(" × ")}`),
      h("span", { "aria-label": "体素间距", className: "font-mono text-[11px] text-muted-foreground" }, `间距 ${spacing.map((v) => v ?? "未知").join(" × ")} ${data.unit === "unknown" ? "" : data.unit || ""}`),
    ),
    data.stats &&
      h("p", { className: "text-[11px] text-muted-foreground" }, `有限体素 ${data.stats.finiteCount} · 范围 [${data.stats.min}, ${data.stats.max}] · 均值 ${data.stats.mean}`),
    keys.map(
      (axis, i) =>
        dims[i] > 1 &&
        h(
          "label",
          { key: axis, className: "flex items-center gap-2 text-xs" },
          h("span", { className: "font-mono text-[11px]" }, `${axis.toUpperCase()} 轴 (${cursor[i]}/${dims[i] - 1})`),
          h("input", {
            type: "range",
            "aria-label": `${axis.toUpperCase()} 轴切片`,
            min: 0,
            max: dims[i] - 1,
            value: cursor[i],
            onChange: (e) => onAxisSlide(axis, Number(e.target.value)),
            className: "flex-1",
          }),
        ),
    ),
    data.frames > 1 &&
      h(
        "label",
        { className: "flex items-center gap-2 text-xs" },
        "时间帧",
        h("input", {
          type: "number",
          "aria-label": "时间帧",
          min: 0,
          max: data.frames - 1,
          value: data.frame || 0,
          onChange: (e) => select?.({ frame: Number(e.target.value) }),
          className: "w-20 font-mono text-xs",
        }),
      ),
    h("output", { "aria-label": "体素读数", className: "block font-mono text-[11px]" }, `IJK (${active.pos.join(", ")}) = ${active.value ?? "非有限值"}`),
    world && h("output", { "aria-label": "物理坐标", className: "block font-mono text-[11px] text-muted-foreground" }, `${data.worldSpace || "World"} (${world.join(", ")}) ${data.unit || ""}`),
    h(
      "div",
      { className: "flex flex-wrap gap-2.5" },
      ["xy", "xz", "yz"].map((plane) =>
        data.slices?.[plane]
          ? h(HeatmapSlice, {
              key: plane,
              grid: data.slices[plane],
              label: `${plane.toUpperCase()} 正交切面`,
              inverted: Boolean(data.inverted),
              onHover: ({ i, j, value }) => setHover(probe(plane, i, j, value)),
              onSelect: ({ i, j, value }) => {
                const { pos } = probe(plane, i, j, value);
                select?.({ sliceX: pos[0], sliceY: pos[1], sliceZ: pos[2] });
              },
            })
          : null,
      ),
    ),
  );
}

const CPK_COLORS = { H: "#e2e8f0", C: "#64748b", N: "#3b82f6", O: "#ef4444", S: "#eab308", P: "#f97316", FE: "#d97706", MG: "#22c55e" };

function MoleculeViewer({ data, select }) {
  const [yaw, setYaw] = React.useState(28);
  const [pickedAtoms, setPickedAtoms] = React.useState([]);
  const atoms = Array.isArray(data.atoms) ? data.atoms : [];
  const bonds = Array.isArray(data.bonds) ? data.bonds : [];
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
  const scale = 210 / Math.max(maxX - minX, maxY - minY, 1.5);
  const mapPt = (p) => [36 + (p.px - minX) * scale, 230 - (p.py - minY) * scale];

  const measuredDist =
    pickedAtoms.length === 2 && atoms[pickedAtoms[0]] && atoms[pickedAtoms[1]]
      ? Math.hypot(
          atoms[pickedAtoms[0]].x - atoms[pickedAtoms[1]].x,
          atoms[pickedAtoms[0]].y - atoms[pickedAtoms[1]].y,
          atoms[pickedAtoms[0]].z - atoms[pickedAtoms[1]].z,
        ).toFixed(3)
      : null;

  return h(
    "div",
    { "data-science-viewer": "molecule", className: "space-y-2 text-xs" },
    h(
      "div",
      { className: "flex flex-wrap items-center gap-2" },
      h("span", { "data-drawn-atoms": atoms.length, className: "font-mono text-[11px]" }, `原子 ${atoms.length}/${data.atomCount ?? atoms.length}`),
      h("span", { "data-drawn-bonds": bonds.length, className: "font-mono text-[11px] text-muted-foreground" }, `化学键 ${bonds.length}/${data.bondCount ?? bonds.length}`),
      data.availableBlocks?.length > 1 &&
        h(
          StudioSelect,
          {
            "aria-label": "CIF 数据块",
            value: data.selectedBlock || data.availableBlocks[0],
            onChange: (e) => select?.({ dataBlock: e.target.value, model: undefined, altLoc: undefined }),
            className: "text-xs",
          },
          data.availableBlocks.map((b) => h("option", { key: b, value: b }, b)),
        ),
      altLocs.length > 1 &&
        h(
          StudioSelect,
          {
            "aria-label": "PDB 备选构象 altLoc",
            value: data.selectedAltLoc || altLocs[0],
            onChange: (e) => select?.({ altLoc: e.target.value }),
            className: "text-xs",
          },
          altLocs.map((loc) => h("option", { key: loc, value: loc }, `altLoc ${loc}`)),
        ),
      modelCount > 1 &&
        h(
          StudioSelect,
          {
            "aria-label": "PDB 模型帧",
            value: data.selectedModel || 1,
            onChange: (e) => select?.({ model: Number(e.target.value) }),
            className: "text-xs",
          },
          Array.from({ length: modelCount }, (_, i) => h("option", { key: i + 1, value: i + 1 }, `MODEL ${i + 1}`)),
        ),
      molCount > 1 &&
        h(
          StudioSelect,
          {
            "aria-label": "SDF 分子序号",
            value: data.selectedMolecule ?? 0,
            onChange: (e) => select?.({ moleculeIndex: Number(e.target.value) }),
            className: "text-xs",
          },
          Array.from({ length: molCount }, (_, i) => h("option", { key: i, value: i }, `分子 #${i + 1}`)),
        ),
    ),
    h(
      "label",
      { className: "flex items-center gap-2 text-[11px]" },
      h("span", { className: "text-muted-foreground" }, `三维旋转 (${yaw}°)`),
      h("input", {
        type: "range",
        "aria-label": "分子旋转角度",
        min: 0,
        max: 360,
        value: yaw,
        onChange: (e) => setYaw(Number(e.target.value)),
        className: "flex-1",
      }),
    ),
    measuredDist &&
      h("p", { className: "font-mono text-[11px] text-emerald-600" }, `原子间距 #${pickedAtoms[0] + 1}–#${pickedAtoms[1] + 1}: ${measuredDist} Å`),
    h(
      "svg",
      { width: 300, height: 260, viewBox: "0 0 300 260", className: "sciauto-science-canvas" },
      bonds.map(([i, j], idx) => {
        if (!projected[i] || !projected[j]) return null;
        const [x1, y1] = mapPt(projected[i]),
          [x2, y2] = mapPt(projected[j]);
        const order = data.bondOrders?.[idx];
        const offsets = order === 2 ? [-2, 2] : order === 3 ? [-3, 0, 3] : [0];
        const len = Math.hypot(x2 - x1, y2 - y1) || 1;
        return h(
          "g",
          { key: `b-${idx}` },
          offsets.map((off) => {
            const dx = (off * (y2 - y1)) / len,
              dy = (off * (x1 - x2)) / len;
            return h("line", { key: off, x1: x1 + dx, x2: x2 + dx, y1: y1 + dy, y2: y2 + dy, stroke: "#94a3b8", strokeWidth: 1.8 });
          }),
        );
      }),
      projected.map((a, idx) => {
        const [cx, cy] = mapPt(a);
        const elemKey = String(a.element || "C").toUpperCase();
        const isPicked = pickedAtoms.includes(idx);
        return h(
          "g",
          {
            key: `a-${idx}`,
            onClick: () => setPickedAtoms((prev) => (prev.length >= 2 ? [idx] : [...prev, idx])),
          },
          h("circle", {
            cx,
            cy,
            r: elemKey === "H" ? 4.2 : 6.8,
            fill: CPK_COLORS[elemKey] || "#14b8a6",
            stroke: isPicked ? "#facc15" : "#0f172a",
            strokeWidth: isPicked ? 2 : 1,
          }),
          h("title", null, `${a.name || elemKey} (${elemKey}) [${a.x}, ${a.y}, ${a.z}]`),
        );
      }),
    ),
  );
}

function GeometryViewer({ data }) {
  const [yaw, setYaw] = React.useState(25);
  const [pitch, setPitch] = React.useState(18);
  const [active, setActive] = React.useState(0);
  const isMesh = data.category === "mesh";
  const rows = (isMesh ? data.triangles : data.points) || [];
  const ids = (isMesh ? data.triangleIds : data.pointIds) || rows.map((_, i) => i);
  const bounds = data.bounds || [[-1, -1, -1], [1, 1, 1]];

  const plotted = React.useMemo(() => {
    const [lo, hi] = bounds;
    const center = lo.map((a, i) => a / 2 + hi[i] / 2);
    const radius = Math.hypot(...lo.map((v, i) => hi[i] / 2 - v / 2)) || 1;
    const r = Math.PI / 180,
      ca = Math.cos(yaw * r),
      sa = Math.sin(yaw * r),
      cb = Math.cos(pitch * r),
      sb = Math.sin(pitch * r);
    function project(p) {
      const [x, y, z] = p.slice(0, 3).map((v, i) => (v - center[i]) / radius);
      const u = x * ca - z * sa,
        w = x * sa + z * ca;
      return [150 + 120 * u, 135 - 120 * (y * cb - w * sb), y * sb + w * cb];
    }
    return rows
      .map((v, i) => {
        const projected = (isMesh ? v : [v]).map(project);
        return { i, projected, z: projected.reduce((s, p) => s + p[2], 0) / projected.length };
      })
      .sort((a, b) => a.z - b.z);
  }, [rows, bounds, isMesh, yaw, pitch]);

  const curRow = rows[active];
  const xyz = (p) => `(${p.slice(0, 3).join(", ")})`;
  const readout = !curRow
    ? "空几何体"
    : isMesh
      ? curRow.map(xyz).join(" / ")
      : xyz(curRow) + (curRow.length === 6 ? ` · RGB(${curRow.slice(3).join(",")})` : "");

  return h(
    "div",
    { "data-science-viewer": data.category, "data-geometry-path": data.path, className: "space-y-2 text-xs" },
    h(
      "output",
      { "aria-label": isMesh ? "网格测量" : "点云统计", className: "block font-mono text-[11px]" },
      isMesh ? `三角面片 ${data.triangleCount} · 表面积 ${data.surfaceArea}` : `点云顶点 ${data.vertexCount} · 采样 ${rows.length}`,
    ),
    h(
      "svg",
      { viewBox: "0 0 300 270", "aria-label": isMesh ? "网格投影" : "点云投影", className: "sciauto-science-canvas" },
      plotted.map(({ i, projected: p }) => {
        const common = { key: i, "data-source-index": ids[i], onClick: () => setActive(i) };
        if (isMesh) {
          return h("polygon", {
            ...common,
            points: p.map((v) => v.slice(0, 2).join(",")).join(" "),
            fill: i === active ? "#d97706" : "#475569",
            stroke: "#cbd5e1",
            strokeWidth: 0.9,
          });
        }
        const rgb = rows[i].slice(3);
        return h("circle", {
          ...common,
          cx: p[0][0],
          cy: p[0][1],
          r: i === active ? 4.8 : 3.6,
          fill: rgb.length === 3 ? `rgb(${rgb.join(",")})` : "#38bdf8",
        });
      }),
    ),
    h("output", { "aria-label": "几何读数", className: "block font-mono text-[11px]" }, `#${(ids[active] ?? 0) + 1} · ${readout}`),
    [
      [yaw, setYaw, "水平旋转"],
      [pitch, setPitch, "垂直旋转"],
    ].map(([val, setter, lbl]) =>
      h(
        "label",
        { key: lbl, className: "flex items-center gap-2 text-[11px]" },
        lbl,
        h("input", { type: "range", min: -180, max: 180, value: val, "aria-label": lbl, onChange: (e) => setter(Number(e.target.value)), className: "flex-1" }),
      ),
    ),
  );
}

const RESIDUE_PALETTE = {
  A: "#3b82f6", C: "#eab308", D: "#ef4444", E: "#ef4444", F: "#6366f1",
  G: "#f97316", H: "#06b6d4", I: "#3b82f6", K: "#ec4899", L: "#3b82f6",
  M: "#3b82f6", N: "#22c55e", P: "#a855f7", Q: "#22c55e", R: "#ec4899",
  S: "#22c55e", T: "#22c55e", U: "#14b8a6", V: "#3b82f6", W: "#6366f1", Y: "#06b6d4",
};

function AlignmentView({ data }) {
  const [row, setRow] = React.useState(0);
  const [col, setCol] = React.useState(0);
  const sequences = Array.isArray(data.sequences) ? data.sequences : [];
  const seq = sequences[row] || { id: "seq", sequence: "", length: 0 };
  const offset = Math.min(col, Math.max(0, (seq.length || seq.sequence.length || 1) - 1));
  const windowCols = 42;
  const visibleSeqs = sequences.slice(0, 14);

  return h(
    "div",
    { "data-science-viewer": "alignment", className: "space-y-2 text-xs" },
    h("p", { className: "font-mono text-[11px]" }, `序列 ${data.sequenceCount ?? sequences.length} 条 · ${data.aligned ? "对齐长度" : "最大长度"} ${data.alignmentLength ?? seq.sequence.length}`),
    h(
      "div",
      { className: "overflow-x-auto rounded-lg border p-2 sciauto-code-block" },
      visibleSeqs.map((s, sIdx) => {
        const slice = String(s.sequence || "").slice(offset, offset + windowCols);
        return h(
          "div",
          { key: s.id || sIdx, className: "flex items-center gap-2 font-mono text-[11px]" },
          h("span", { className: "w-24 truncate text-muted-foreground" }, s.id),
          h(
            "span",
            { className: "flex" },
            slice.split("").map((ch, cIdx) => {
              const upper = ch.toUpperCase();
              const bg = RESIDUE_PALETTE[upper];
              return h(
                "span",
                {
                  key: cIdx,
                  style: bg ? { backgroundColor: bg, color: "#ffffff", padding: "0 1.5px" } : { padding: "0 1.5px" },
                },
                ch,
              );
            }),
          ),
        );
      }),
    ),
    h(
      "div",
      { className: "flex flex-wrap items-center gap-2" },
      h(
        StudioSelect,
        {
          "aria-label": "选择序列",
          value: row,
          onChange: (e) => {
            setRow(Number(e.target.value));
            setCol(0);
          },
          className: "text-xs",
        },
        sequences.map((s, i) => h("option", { key: i, value: i }, s.id)),
      ),
      h(
        "label",
        { className: "flex items-center gap-1 text-[11px]" },
        "起始列",
        h("input", {
          type: "number",
          min: 1,
          max: Math.max(1, seq.length || seq.sequence.length),
          value: offset + 1,
          "aria-label": "序列起始列",
          onChange: (e) => setCol(Math.max(0, Number(e.target.value) - 1)),
          className: "w-20 font-mono text-xs",
        }),
      ),
    ),
    h("output", { "aria-label": "序列读数", className: "block break-all font-mono text-[11px]" }, `${seq.id} [${offset + 1}..${Math.min(seq.sequence.length, offset + 60)}] ${seq.sequence.slice(offset, offset + 60)}`),
  );
}

function TreeNodeList({ node, depth = 0 }) {
  const [folded, setFolded] = React.useState(false);
  if (!node) return null;
  const children = Array.isArray(node.children) ? node.children : [];
  const label = node.name || (node.support ? `支持度 ${node.support}` : "内部节点");
  const title = label + (node.length == null ? "" : ` :${node.length}`);
  return h(
    "div",
    { style: { marginLeft: depth ? 12 : 0 }, className: "py-0.5 font-mono text-[11px]" },
    children.length > 0
      ? h("button", { type: "button", "aria-expanded": !folded, onClick: () => setFolded((v) => !v), className: "text-left" }, `${folded ? "▸ " : "▾ "}${title}`)
      : h("span", { "data-leaf": node.name }, `• ${title}`),
    !folded && children.map((child, i) => h(TreeNodeList, { key: i, node: child, depth: depth + 1 })),
  );
}

function FlatTree({ nodes = [], rootIndex = 0 }) {
  const [folded, setFolded] = React.useState(() => new Set());
  const pending = [[rootIndex, 0]],
    rows = [];
  while (pending.length) {
    const [id, depth] = pending.pop();
    const node = nodes[id];
    if (!node) continue;
    const children = Array.isArray(node.children) ? node.children : [];
    const label = (node.name || node.support || "内部节点") + (node.length == null ? "" : ` :${node.length}`);
    rows.push(
      h(
        "div",
        { key: id, style: { paddingLeft: Math.min(depth, 24) * 10 }, className: "py-0.5 font-mono text-[11px]" },
        children.length
          ? h(
              "button",
              {
                type: "button",
                "aria-expanded": !folded.has(id),
                onClick: () =>
                  setFolded((prev) => {
                    const next = new Set(prev);
                    if (next.has(id)) next.delete(id);
                    else next.add(id);
                    return next;
                  }),
              },
              `${folded.has(id) ? "▸ " : "▾ "}${label}`,
            )
          : h("span", { "data-leaf": node.name }, `• ${label}`),
      ),
    );
    if (!folded.has(id)) {
      for (let i = children.length - 1; i >= 0; i--) pending.push([children[i], depth + 1]);
    }
  }
  return h("div", { className: "max-h-72 overflow-auto" }, rows);
}

function ArrayViewer({ data, select }) {
  const [probe, setProbe] = React.useState({ i: 0, j: 0 });
  const arrays = Array.isArray(data.arrays) ? data.arrays : [];
  const isComplex = Boolean(data.isComplex || data.complexView || String(data.dtype || "").toLowerCase().includes("complex"));
  const picker =
    arrays.length > 0 &&
    h(
      "label",
      { className: "flex items-center gap-1.5" },
      "数据集",
      h(
        StudioSelect,
        {
          "aria-label": "数组数据集",
          value: data.dataset || arrays[0],
          onChange: (e) => select?.({ dataset: e.target.value, ...(data.complexView ? { complexView: data.complexView } : {}) }),
          className: "text-xs",
        },
        arrays.map((name) => h("option", { key: name, value: name }, name)),
      ),
    );
  const complexPicker =
    isComplex &&
    h(
      "label",
      { className: "flex items-center gap-1.5" },
      "复数视图",
      h(
        StudioSelect,
        {
          "aria-label": "复数数组视图",
          value: data.complexView || "magnitude",
          onChange: (e) => select?.({ ...(data.dataset ? { dataset: data.dataset } : {}), ...(data.index?.length ? { index: data.index } : {}), complexView: e.target.value }),
          className: "text-xs",
        },
        [
          ["magnitude", "模长 |z|"],
          ["phase", "相位 arg(z)"],
          ["real", "实部 Re"],
          ["imag", "虚部 Im"],
        ].map(([k, lbl]) => h("option", { key: k, value: k }, lbl)),
      ),
    );

  if (data.memberError) {
    return h("div", { "data-science-viewer": "array", "data-array-path": data.path, className: "space-y-2 text-xs" }, picker, complexPicker, h("p", { role: "alert", className: "text-destructive" }, data.memberError));
  }

  const shape = Array.isArray(data.shape) ? data.shape : [];
  const index = Array.isArray(data.index) ? data.index : [];
  const slice = Array.isArray(data.slice) ? data.slice : [];
  const coords = data.sampleCoordinates || { rows: [], cols: [] };
  const hasValue = slice.length > 0 && slice[0]?.length > 0;
  const position = [...index];
  if (shape.length >= 2) position.push(coords.rows?.[probe.j] ?? probe.j);
  if (shape.length >= 1) position.push(coords.cols?.[probe.i] ?? probe.i);

  return h(
    "div",
    { "data-science-viewer": "array", "data-array-path": data.path, className: "space-y-2 text-xs" },
    (picker || complexPicker) && h("div", { className: "flex flex-wrap items-center gap-2" }, picker, complexPicker),
    h("p", { "aria-label": "数组元数据", className: "font-mono text-[11px]" }, `维度 [${shape.join(", ")}] · 类型 ${data.dtype}`),
    index.map((n, axis) =>
      h(
        "label",
        { key: axis, className: "flex items-center gap-2 text-[11px]" },
        `第 ${axis} 轴 (${n}/${Math.max(0, (shape[axis] || 1) - 1)})`,
        h("input", {
          type: "range",
          min: 0,
          max: Math.max(0, (shape[axis] || 1) - 1),
          value: n,
          disabled: (shape[axis] || 1) <= 1,
          "aria-label": `第 ${axis} 轴索引`,
          onChange: (e) => select?.({ ...(data.dataset ? { dataset: data.dataset } : {}), index: index.map((v, i) => (i === axis ? Number(e.target.value) : v)) }),
          className: "flex-1",
        }),
      ),
    ),
    h("output", { "aria-label": "数组读数", className: "block font-mono text-[11px]" }, hasValue ? `[${position.join(", ")}] = ${slice[probe.j]?.[probe.i]}` : "空数组"),
    data.nonfinite &&
      h("p", { className: "text-[11px] text-muted-foreground" }, `NaN ${data.nonfinite.NaN ?? 0} · +Inf ${data.nonfinite["+Inf"] ?? 0} · -Inf ${data.nonfinite["-Inf"] ?? 0}`),
    hasValue && h(HeatmapSlice, { grid: slice, levels: data.levels, label: "二维切片热图", onHover: setProbe, onSelect: setProbe }),
  );
}

function useOfficePdf(project,file,request) {
  const [pdf, setPdf] = React.useState(null);
  const [pdfBusy, setPdfBusy] = React.useState(false);
  const [pdfErr, setPdfErr] = React.useState("");
  const job = usePreviewJob(request);

  function convertOfficeToPdf() {
    if (!project || !file || !request) return;
    return job.run(async (send, signal) => {
      setPdf(null);
      setPdfBusy(true);
      setPdfErr("");
      const res = await send("host-office-pdf", { project, item:file });
      const blob = res?.blob || pdfBytes(res?.pdf || res?.base64);
      if (await blob.slice(0,5).text() !== "%PDF-") throw Error("未收到有效的 PDF 预览");
      if (signal.aborted) return;
      if (typeof URL.createObjectURL === "function") setPdf(blob);
      else if (!triggerBlobDownload(res.name || "preview.pdf", res.pdf || res.base64 || blob, "application/pdf"))
        throw Error("当前环境无法预览 PDF");
      setPdfBusy(false);
    }, error => {
      setPdfBusy(false);
      setPdfErr(error.message || "转换办公文档为 PDF 失败");
    });
  }

  return {pdf,pdfBusy,pdfErr,convertOfficeToPdf};
}

function officeSummary(data) {
  if (data.rows != null) return `共 ${data.rows} 行 · ${data.columns?.length ?? 0} 列`;
  if (data.paragraphs) return `预览 ${data.paragraphs.length} / ${data.totalParagraphs ?? data.paragraphs.length} 段`;
  if (data.slides) return `预览 ${data.slides.length} / ${data.slideCount ?? data.slides.length} 页`;
  return data.format || "结构化科研文档";
}

function PrecisionWarnings({warnings}) {
  const [expanded,setExpanded] = React.useState(false);
  const count = warnings.length;
  if (!count) return null;
  return h("div", { role:"alert", className:"rounded-lg px-2.5 py-2 sciauto-banner-warn" },
    h("strong", { className:"block" }, `预览中有 ${count} 处显示值与原值存在舍入偏差`),
    h("div", { className:"max-h-52 overflow-auto" }, (expanded ? warnings : warnings.slice(0,6)).map((w,i) =>
      h("p", {key:i,className:"mt-1 font-mono text-[11px]"}, `${w.sheet}!${w.cell} · 显示 ${w.displayedAs}，原值 ${w.rawValue}`))),
    count > 6 && h(Button,{size:"sm",variant:"outline","aria-expanded":expanded,onClick:()=>setExpanded(v=>!v)},
      expanded ? "收起告警" : `展开全部 ${count} 处告警`));
}

const displayIssues = {
  "unsupported-format":"格式未解析", "field-width":"超出显示宽度",
  "uncached-formula":"无缓存值", missing:"缺失值"
};

function cellDisplay(c) {
  if (c.missing==="system") return "系统缺失";
  if (c.displayedAs==="" && c.displayStatus==="formatted") return "格式隐藏";
  return c.displayedAs ?? displayIssues[c.displayStatus] ?? "";
}

function cellFormula(c) {
  if (c.formula) return "="+c.formula;
  return c.sharedFormulaSource ? "共享公式 · "+c.sharedFormulaSource : "";
}

function cellRow(c,i) {
  return h("tr",{key:c.ref || i},
    h("td",{className:"font-mono font-semibold"},c.ref),
    h("td",{className:"font-mono","data-field":"display",
      title:c.displayStatus==="general-preview"?"常规格式预览，实际显示随列宽而变化":undefined},cellDisplay(c)),
    h("td",{className:"font-mono","data-field":"raw"},c.rawValue ?? c.value ?? "",c.missing==="user"?"（用户缺失码）":null),
    h("td",{className:"font-mono text-muted-foreground"},cellFormula(c)),
    h("td",{className:"font-mono text-muted-foreground"},c.numberFormat));
}

function sheetView(sheet) {
  return h("div",{key:sheet.name,className:"space-y-1.5 rounded-lg border p-2"},
    h("strong",{className:"block text-[11px]"},"工作表："+sheet.name),
    sheet.truncated && h("p",{role:"status"},"达到单元格预览上限，仅展示部分数据。"),
    h("div",{className:"max-h-52 overflow-auto"},
      h("table",{className:"sciauto-booktabs-table"},
        h("thead",null,h("tr",null,["单元格","显示值","原始值","公式","显示格式"].map(name=>h("th",{key:name},name)))),
        h("tbody",null,sheet.cells.map(cellRow)))));
}

function diagramView(page,i) {
  const labels = new Map(page.nodes.filter(n=>n.id).map(n=>[n.id,n.label || n.id]));
  const endpoint = id => labels.get(id) || id || "未连接";
  return h("section",{key:i,"aria-label":"图稿连接",className:"rounded-lg border p-2 space-y-1"},
    h("strong",{className:"block"},`${page.name}（节点 ${page.nodes.length} · 连线 ${page.edges.length}）`),
    page.edges.map((e,j)=>h("p",{key:j,className:"font-mono text-[11px]"},
      endpoint(e.source)+" → "+endpoint(e.target),e.label && " · "+e.label)));
}

function documentText({paragraphs,slides}) {
  if (paragraphs) return h("div",{className:"space-y-1 rounded-lg border p-2.5"},
    paragraphs.map((p,i)=>h("p",{key:i},p)));
  return slides?.map(s=>h("div",{key:s.slide,className:"rounded-lg border p-2"},
    h("strong",{className:"block"},s.slide),
    s.lines.map((line,i)=>h("p",{key:i,className:"text-muted-foreground"},"• "+line))));
}

function DecimalPicker({value,select}) {
  return h("label",{className:"flex items-center gap-1.5 text-[11px]"},"小数位",
    h(StudioSelect,{"aria-label":"预览小数位",value:value ?? "source",className:"text-xs",
      onChange:e=>select(e.target.value==="source"?{}:{display_decimals:Number(e.target.value)})},
      h("option",{value:"source"},"原始精度"),
      Array.from({length:16},(_,i)=>h("option",{key:i,value:i},String(i)))));
}

function OfficePrecisionView({data,project,file,request,select}) {
  const {pdf,pdfBusy,pdfErr,convertOfficeToPdf}=useOfficePdf(project,data.member ?? file,request);
  const canConvert=/\.(docx|pptx|xlsx)$/i.test(data.path || file?.path || file?.name);
  return h("div",{"data-science-viewer":data.category,className:"space-y-2.5 text-xs"},
    h("div",{className:"flex flex-wrap items-center justify-between gap-2"},
      h("span",{className:"font-mono text-[11px]"},officeSummary(data)),
      ["csv","tsv"].includes(data.format) && h(DecimalPicker,{value:data.displayDecimals,select}),
      canConvert && h(Button,{size:"sm",variant:"secondary",disabled:pdfBusy,onClick:convertOfficeToPdf,
        className:"rounded-full"},pdfBusy?"转换 PDF 中…":"在线 PDF 预览")),
    pdfErr && h("p",{role:"alert",className:"text-destructive"},pdfErr),
    pdf && h(PdfFrame,{source:pdf,as:"object",type:"application/pdf","data-office-pdf-viewer":"true","aria-label":"办公文档 PDF 预览"}),
    h(PrecisionWarnings,{warnings:data.precisionWarnings ?? []}),
    data.sheets?.map(sheetView),documentText(data),data.pages?.map(diagramView));
}

function checkedCollection(rows,children=[]) {
  if (!Array.isArray(rows) || rows.some(r=>!r || typeof r!=="object")) throw Error("预览数据不完整");
  for (const key of children) for (const row of rows) checkedCollection(row[key]);
}

function checkDocument(data) {
  if (data.precisionWarnings!=null) checkedCollection(data.precisionWarnings);
  if (data.sheets!=null) checkedCollection(data.sheets,["cells"]);
  if (data.pages!=null) checkedCollection(data.pages,["nodes","edges"]);
  if (data.slides!=null) {
    checkedCollection(data.slides);
    if (data.slides.some(s=>!Array.isArray(s.lines))) throw Error("幻灯片数据不完整");
  }
  if (data.paragraphs!=null && !Array.isArray(data.paragraphs)) throw Error("段落数据不完整");
}

function checkInspectionPath(path,item) {
  if (path===item.path) return;
  if (typeof path!=="string") throw Error("未收到预览文件路径");
  const upload = !item.ticket && !item.path.includes("/") && path.startsWith("uploads/") && path.toLowerCase().endsWith("-"+item.path.toLowerCase());
  if (!upload) throw Error("返回文件与选中文件不符");
}

function checkMember(member,item,path) {
  if (!item.ticket && member==null) return;
  if (member?.path!==path || typeof member.ticket!=="string" || !member.ticket || (item.ticket && member.ticket!==item.ticket))
    throw Error("文件引用已改变，请重新选择");
}

function checkSource({category,sourceSha256,streamed},expected) {
  // The mmap decoders verify the requested digest on the server but do not echo it.
  if (sourceSha256===undefined) {
    if (!expected || (streamed===true && ["array","volume"].includes(category))) return;
    throw Error("未收到附件版本，请重新选择");
  }
  if (typeof sourceSha256!=="string" || !/^[a-f0-9]{64}$/.test(sourceSha256) || (expected && expected!==sourceSha256))
    throw Error("附件版本已改变，请重新选择");
}

function verifyInspection(data,item) {
  if (data?.ok===false) throw Error(data.error?.message || data.error || "预览失败");
  if (!data?.category) throw Error("未收到有效预览");
  checkInspectionPath(data.path,item);
  checkMember(data.member,item,data.path);
  checkSource(data,item.sha256);
  if (data.category==="office" || data.category==="table") checkDocument(data);
}

export function ScientificFileViewer({ project, file, request }) {
  const targetPath = resolveScienceTargetPath(file);
  return h(ScientificFileContents, {
    key: JSON.stringify([project, targetPath, file?.ticket, file?.sha256]),
    project,
    file,
    targetPath,
    request,
  });
}

function useInspection(project,file,targetPath,request,selection) {
  const [state,setState]=React.useState({loading:true});
  const [attempt,retry]=React.useReducer(n=>n+1,0);
  const item=React.useRef({path:targetPath,...(file?.ticket && {ticket:file.ticket}),...(file?.sha256 && {sha256:file.sha256})});
  React.useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    async function inspect() {
      if (!project || !targetPath || !request) throw Error("请先选择项目和文件");
      setState(prev=>({loading:true,data:prev.data}));
      const data=await request("science-inspect",{project,item:item.current,options:selection},signal);
      if (signal.aborted) return;
      verifyInspection(data,item.current);
      if (data.member) item.current={...item.current,path:data.member.path,ticket:data.member.ticket};
      if (data.sourceSha256) item.current={...item.current,sha256:data.sourceSha256};
      setState({data});
    }
    inspect().catch(err=>{if (!signal.aborted) setState({error:err?.message || "解析科学数据文件失败"});});
    return ()=>controller.abort();
  },[project,targetPath,selection,request,attempt]);
  return {...state,retry};
}

function ScientificFileContents({ project, file, targetPath, request }) {
  const [selection,setSelection]=React.useState({});
  const state=useInspection(project,file,targetPath,request,selection);
  if (state.loading && !state.data) {
    return h("p", { role: "status", className: "text-xs text-muted-foreground" }, `正在解析科学数据 ${targetPath}…`);
  }
  if (state.error || !state.data) {
    return h("div",{role:"alert",className:"text-xs text-destructive"},state.error, h(Button,{size:"sm",variant:"outline",onClick:state.retry},"重试"));
  }

  const d = state.data;
  const patchSelection = (patch) => setSelection((old) => ({ ...old, ...patch }));
  if (d.category === "volume") return h(VolumeViewer, { data: d, select: patchSelection });
  if (d.category === "molecule") return h(MoleculeViewer, { data: d, select: patchSelection });
  if (d.category === "array") return h(ArrayViewer, { data: d, select: setSelection });
  if (d.category === "point-cloud" || d.category === "mesh") return h(GeometryViewer, { data: d });
  if (d.category === "alignment") return h(AlignmentView, { data: d });
  if (d.category === "tree") {
    return h(
      "div",
      { "data-science-viewer": "tree", className: "space-y-2 text-xs" },
      h("p", { className: "text-[11px] text-muted-foreground" }, `叶节点数：${d.leafCount ?? 0}`),
      h("div", { className: "rounded-lg border p-2" }, d.nodes ? h(FlatTree, { nodes: d.nodes, rootIndex: d.rootIndex }) : h(TreeNodeList, { node: d.root })),
    );
  }
  return h(OfficePrecisionView, { data: d, project, file, request, select: setSelection });
}
