"""Lazy-loaded PDB/mmCIF/V2000/V3000/XYZ molecule & OOXML/drawio document parsers."""
from __future__ import annotations

import io
import math
import re
import zipfile

from . import science_precision
from .plot_data import DataError


def infer_spatial_bonds(atoms):
    """O(N) voxel spatial-hash distance bonding up to 5,000 atoms."""
    cell_size = 2.0
    grid = {}
    bonds = []
    for idx, atom in enumerate(atoms):
        gx = int(math.floor(atom["x"] / cell_size))
        gy = int(math.floor(atom["y"] / cell_size))
        gz = int(math.floor(atom["z"] / cell_size))
        for nx in (gx - 1, gx, gx + 1):
            for ny in (gy - 1, gy, gy + 1):
                for nz in (gz - 1, gz, gz + 1):
                    for prev_idx in grid.get((nx, ny, nz), ()):
                        other = atoms[prev_idx]
                        dx = atom["x"] - other["x"]
                        dy = atom["y"] - other["y"]
                        dz = atom["z"] - other["z"]
                        d2 = dx * dx + dy * dy + dz * dz
                        cutoff = 1.25 if "H" in (atom["element"], other["element"]) else 1.95
                        if 0.1225 <= d2 <= cutoff * cutoff:
                            bonds.append([prev_idx, idx])
        grid.setdefault((gx, gy, gz), []).append(idx)
    bonds.sort()
    return bonds


def parse_pdb_models_and_altloc(text: str, opts: dict):
    lines = text.splitlines()
    models = []
    cur_model = []
    in_model = False
    for line in lines:
        rec = line[:6].strip()
        if rec == "MODEL":
            in_model = True
            cur_model = []
        elif rec == "ENDMDL":
            if in_model:
                models.append(cur_model)
                cur_model = []
                in_model = False
        elif in_model:
            cur_model.append(line)
    if not models:
        models = [lines]
    sel_model = int(opts.get("model") or 1)
    if not 1 <= sel_model <= len(models):
        raise DataError(f"PDB 模型帧索引超出范围 (1..{len(models)})")
    chosen_lines = models[sel_model - 1]
    alt_locs = sorted(
        {line[16:17].strip() for line in chosen_lines if line[:6].strip() in ("ATOM", "HETATM") and len(line) >= 54 and line[16:17].strip()}
    )
    default_alt = "A" if ("A" in alt_locs or not alt_locs) else alt_locs[0]
    sel_alt = str(opts.get("altLoc") or default_alt).strip()
    atoms, bonds, serial_idx, links = [], [], {}, set()
    for line in chosen_lines:
        rec = line[:6].strip()
        if rec in ("ATOM", "HETATM") and len(line) >= 54:
            alt = line[16:17].strip()
            if alt and alt != sel_alt:
                continue
            try:
                serial = int(line[6:11].strip() or len(atoms) + 1)
                name = line[12:16].strip()
                res = line[17:20].strip()
                chain = line[21:22].strip() or "A"
                x, y, z = float(line[30:38]), float(line[38:46]), float(line[46:54])
                elem = (line[76:78].strip() if len(line) >= 78 else "") or re.sub(r"[^A-Za-z]", "", name)[:1] or "C"
                serial_idx[serial] = len(atoms)
                atoms.append({"serial": serial, "name": name, "element": elem.capitalize(), "resName": res, "chain": chain, "x": x, "y": y, "z": z})
            except ValueError as error:
                raise DataError("PDB 原子坐标无效") from error
        elif rec == "CONECT":
            fields = [line[i : i + 5].strip() for i in range(6, len(line), 5)]
            ids = [int(v) for v in fields if v.isdigit()]
            if ids:
                for other in ids[1:]:
                    links.add(tuple(sorted((ids[0], other))))
    for a, b in sorted(links):
        if a in serial_idx and b in serial_idx:
            bonds.append([serial_idx[a], serial_idx[b]])
        elif not alt_locs and len(models) == 1:
            raise DataError("PDB 连接引用了缺失的原子")
    return atoms, bonds, [], {"modelCount": len(models), "selectedModel": sel_model, "availableAltLocs": alt_locs, "selectedAltLoc": sel_alt}


def parse_v3000_block(lines: list[str]):
    atoms, bonds, orders = [], [], []
    atom_id_map = {}
    mode = None
    for raw in lines:
        line = raw.strip()
        if not line.startswith("M  V30 "):
            continue
        body = line[7:].strip()
        if body in ("BEGIN ATOM", "END ATOM", "BEGIN BOND", "END BOND"):
            mode = "atom" if body == "BEGIN ATOM" else "bond" if body == "BEGIN BOND" else None
            continue
        parts = body.split()
        if mode == "atom" and len(parts) >= 5:
            aid, elem = int(parts[0]), parts[1]
            x, y, z = float(parts[2]), float(parts[3]), float(parts[4])
            atom_id_map[aid] = len(atoms)
            atoms.append({"serial": len(atoms) + 1, "name": elem, "element": elem.capitalize(), "chain": "A", "x": x, "y": y, "z": z})
        elif mode == "bond" and len(parts) >= 4:
            order, a1, a2 = int(parts[1]), int(parts[2]), int(parts[3])
            if a1 in atom_id_map and a2 in atom_id_map:
                bonds.append([atom_id_map[a1], atom_id_map[a2]])
                orders.append(order)
    return atoms, bonds, orders


def cif_tokens(text: str):
    lines = iter(text.splitlines())
    for line in lines:
        if line.startswith(";"):
            value = [line[1:]]
            for continuation in lines:
                if continuation.startswith(";"):
                    break
                value.append(continuation)
            else:
                raise DataError("CIF 多行字段缺少终止符")
            yield "\n".join(value), False
            continue
        offset = 0
        while offset < len(line):
            if line[offset].isspace():
                offset += 1
                continue
            if line[offset] == "#":
                break
            quote = line[offset]
            if quote in ("'", '"'):
                start = offset + 1
                offset = start
                while True:
                    offset = line.find(quote, offset)
                    if offset < 0:
                        raise DataError("CIF 带引号字段缺少结束引号")
                    if offset + 1 == len(line) or line[offset + 1].isspace():
                        break
                    offset += 1
                yield line[start:offset], False
                offset += 1
            else:
                start = offset
                while offset < len(line) and not line[offset].isspace():
                    offset += 1
                value = line[start:offset]
                key = value.lower()
                control = key.startswith(("_", "data_", "save_")) or key in {"loop_", "stop_", "global_"}
                yield value, control


def parse_cif_molecule(text: str, opts: dict):
    def number(value):
        try:
            return float(re.sub(r"\(\d+\)$", "", value))
        except ValueError as error:
            raise DataError("CIF 坐标或晶胞字段不是数值") from error

    cell = {}
    rows = []
    blocks = {"": (cell, rows)}
    tokens = iter(cif_tokens(text))
    current = next(tokens, None)
    while current:
        value, control = current
        key = value.lower()
        current = next(tokens, None)
        if control and key.startswith("data_"):
            label = value[5:]
            if label in blocks:
                raise DataError("CIF 数据块名称不唯一")
            cell, rows = {}, []
            blocks[label] = cell, rows
            continue
        if control and key.startswith(("_cell_", "_cell.")) and key[6:] in {
            "length_a", "length_b", "length_c", "angle_alpha", "angle_beta", "angle_gamma"
        } and current and not current[1]:
            cell[key[6:]] = number(current[0])
        if not (control and key == "loop_"):
            continue
        headers = []
        while current and current[1] and current[0].startswith("_"):
            headers.append(re.sub(r"^_atom_site[._]", "", current[0].lower()))
            current = next(tokens, None)
        if not any(h.lower() in {"fract_x", "cartn_x"} for h in headers) or rows:
            continue
        row = []
        while current and not current[1]:
            row.append(current[0])
            if len(row) == len(headers):
                rows.append(dict(zip(headers, row)))
                row = []
            current = next(tokens, None)
        if row or not rows:
            raise DataError("CIF 原子循环的字段数量与表头不符")
    available = [label for label, (_, atoms) in blocks.items() if atoms]
    if not available:
        raise DataError("mmCIF 缺少 _atom_site 坐标循环表")
    selected = opts.get("dataBlock", available[0])
    if selected not in available:
        raise DataError("CIF 数据块不存在或缺少原子坐标")
    cell, rows = blocks[selected]

    def coordinates(row):
        if "cartn_x" in row:
            if not all("cartn_" + axis in row for axis in "xyz"):
                raise DataError("CIF 笛卡尔坐标字段不完整")
            return [number(row["cartn_" + axis]) for axis in "xyz"]
        try:
            a, b, c = (cell["length_" + axis] for axis in "abc")
            alpha, beta, gamma = (math.radians(cell["angle_" + k]) for k in ("alpha", "beta", "gamma"))
            x, y, z = (number(row["fract_" + k]) for k in "xyz")
            if min(a, b, c) <= 0 or not all(0 < v < math.pi for v in (alpha, beta, gamma)):
                raise ValueError()
            cg, cb = math.cos(gamma), math.cos(beta)
            cy = (math.cos(alpha) - cb * cg) / math.sin(gamma)
            cz = 1 - cb * cb - cy * cy
            if not cz > 0:
                raise ValueError()
            return [a * x + b * cg * y + c * cb * z, b * math.sin(gamma) * y + c * cy * z, c * math.sqrt(cz) * z]
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
            raise DataError("CIF 分数坐标缺少有效晶胞") from error

    alt_locs = sorted({r.get("label_alt_id", ".") for r in rows if r.get("label_alt_id") not in (None, ".", "?")})
    sel_alt = str(opts.get("altLoc") or ("A" if "A" in alt_locs or not alt_locs else alt_locs[0])).strip()
    models = sorted({int(r["pdbx_pdb_model_num"]) for r in rows if str(r.get("pdbx_pdb_model_num", "")).isdigit()}) or [1]
    sel_model = int(opts.get("model") or models[0])
    atoms = []
    for r in rows:
        if r.get("pdbx_pdb_model_num") and str(r["pdbx_pdb_model_num"]).isdigit() and int(r["pdbx_pdb_model_num"]) != sel_model:
            continue
        alt = r.get("label_alt_id", ".")
        if alt not in (".", "?", "") and alt != sel_alt:
            continue
        elem = (r.get("type_symbol") or "C").strip()
        name = (r.get("label_atom_id") or r.get("auth_atom_id") or r.get("label") or elem).strip()
        res = (r.get("label_comp_id") or r.get("auth_comp_id") or "UNK").strip()
        chain = (r.get("auth_asym_id") or r.get("label_asym_id") or "A").strip()
        x, y, z = coordinates(r)
        atoms.append({
            "serial": len(atoms) + 1, "name": name, "element": re.sub(r"[^A-Za-z]", "", elem)[:2].capitalize() or "C",
            "resName": res, "chain": chain, "x": x, "y": y, "z": z,
        })
    return atoms, [], [], {
        "availableBlocks": available, "selectedBlock": selected, "modelCount": len(models),
        "selectedModel": sel_model, "availableAltLocs": alt_locs, "selectedAltLoc": sel_alt,
    }


def parse_molecule(text: str, ext: str, options: dict | None = None):
    opts = options or {}
    atoms, bonds, orders, extra_meta = [], [], [], {}
    bond_source = "file"
    if len(text) > 64_000_000:
        raise DataError("分子结构超过文本预览上限")
    if ext in (".pdb", ".ent"):
        atoms, bonds, orders, extra_meta = parse_pdb_models_and_altloc(text, opts)
    elif ext in (".cif", ".mmcif"):
        atoms, bonds, orders, extra_meta = parse_cif_molecule(text, opts)
    elif ext == ".xyz":
        lines = text.splitlines()
        if len(lines) < 2 or not lines[0].strip().isdigit():
            raise DataError("XYZ 缺少原子数量和注释行")
        count = int(lines[0])
        content = [line.split() for line in lines[2:] if line.strip()]
        if len(content) != count or any(len(parts) < 4 for parts in content):
            raise DataError("XYZ 原子数与正文不符")
        for idx, (el, x, y, z, *_) in enumerate(content, 1):
            atoms.append({"serial": idx, "name": el, "element": el.capitalize(), "chain": "A", "x": float(x), "y": float(y), "z": float(z)})
    else:
        records = [blk for blk in re.split(r"(?m)^\$\$\$\$\s*$", text) if blk.strip()]
        if not records:
            raise DataError("MOL/SDF 文件为空")
        mol_idx = int(opts.get("moleculeIndex") or 0)
        if not 0 <= mol_idx < len(records):
            raise DataError(f"SDF 分子索引超出范围 (0..{len(records) - 1})")
        extra_meta = {"moleculeCount": len(records), "selectedMolecule": mol_idx}
        lines = records[mol_idx].lstrip("\r\n").splitlines()
        if any("V3000" in ln for ln in lines[:6]):
            atoms, bonds, orders = parse_v3000_block(lines)
        elif len(lines) >= 4:
            raw_counts = lines[3]
            counts = (
                [raw_counts[:3].strip(), raw_counts[3:6].strip()]
                if raw_counts[:3].strip().isdigit() and raw_counts[3:6].strip().isdigit()
                else raw_counts.split()
            )
            if len(counts) >= 2 and counts[0].isdigit() and counts[1].isdigit():
                na, nb = int(counts[0]), int(counts[1])
                if len(lines) < 4 + na + nb:
                    raise DataError("MOL 连接表截断")
                for i in range(4, 4 + na):
                    p = lines[i].split()
                    if len(p) >= 4:
                        atoms.append({"serial": len(atoms) + 1, "name": p[3], "element": p[3].capitalize(), "chain": "A", "x": float(p[0]), "y": float(p[1]), "z": float(p[2])})
                for j in range(4 + na, min(4 + na + nb, len(lines))):
                    p = [lines[j][k : k + 3].strip() for k in (0, 3, 6)]
                    if not all(v.isdigit() for v in p):
                        p = lines[j].split()
                    if len(p) >= 3 and all(v.isdigit() for v in p[:3]):
                        bonds.append([int(p[0]) - 1, int(p[1]) - 1])
                        orders.append(int(p[2]))
                if len(atoms) != na or len(bonds) != nb:
                    raise DataError("MOL 原子或键记录无效")

    if not atoms or not all(math.isfinite(a[k]) for a in atoms for k in ("x", "y", "z")):
        raise DataError("缺少有限的原子坐标")
    if any(i < 0 or i >= len(atoms) for edge in bonds for i in edge):
        raise DataError("键索引超出原子范围")
    if not bonds and ext in (".pdb", ".ent", ".cif", ".mmcif", ".xyz") and len(atoms) <= 5000:
        bond_source = "distance"
        bonds = infer_spatial_bonds(atoms)
    atom_limit = max(1, min(int(opts.get("atomLimit") or 600), 10000))
    bond_limit = max(1, min(int(opts.get("bondLimit") or 900), 20000))
    visible_atoms = atoms[:atom_limit]
    drawable = [k for k, (a, b) in enumerate(bonds) if a < len(visible_atoms) and b < len(visible_atoms)]
    chosen = drawable[:bond_limit]
    counts_by_elem = {}
    for a in atoms:
        counts_by_elem[a["element"]] = counts_by_elem.get(a["element"], 0) + 1
    return {
        "category": "molecule", "format": ext.lstrip("."), "atomCount": len(atoms), "bondCount": len(bonds),
        "elements": counts_by_elem, "atoms": visible_atoms, "bonds": [bonds[i] for i in chosen],
        "bondOrders": [orders[i] for i in chosen] if orders else [],
        "preview": {
            "drawnAtoms": len(visible_atoms), "drawnBonds": len(chosen), "drawableBonds": len(drawable),
            "atomLimit": atom_limit, "bondLimit": bond_limit, "truncated": len(atoms) > atom_limit or len(bonds) > len(chosen),
            "selection": "按源顺序选择原子；从两端可见的键中按解析顺序取样",
        },
        "bondSource": bond_source if bonds or ext in (".sdf", ".mol") else "unknown",
        **extra_meta,
    }


def parse_office_or_drawio(raw: bytes, ext: str, options: dict | None = None):
    opts = options or {}
    if ext == ".xlsx":
        return {"category": "office", "format": "xlsx", **science_precision.inspect_xlsx_bytes(raw, max_cells=int(opts.get("maxCells") or 250))}
    if ext == ".drawio":
        from .drawio_preview import read

        return read(raw)
    from .archive_budget import ArchiveBudget
    from .ooxml_parts import MAX_SHEETS, WorkbookBudget, ordered_parts, xml_part

    stream = io.BytesIO(raw)
    budget = WorkbookBudget(ArchiveBudget(members=4096, expanded=32 << 20))
    if not budget.archive.inspect(stream):
        raise DataError("Office 文件不是有效的 OOXML 包")

    def paragraphs(root, limit):
        kept = []
        count = 0
        for paragraph in root.iterfind(".//{*}p"):
            pieces = []
            nonempty = False
            for node in paragraph.iterfind(".//{*}t"):
                if node.text:
                    nonempty = True
                    if len(kept) < limit:
                        budget.charge_output({"text": node.text})
                        pieces.append(node.text)
            if nonempty:
                count += 1
                if pieces:
                    kept.append("".join(pieces))
        return kept, count

    with zipfile.ZipFile(stream) as zf:
        budget.archive.preflight(zf.infolist())
        if len(zf.namelist()) != len(set(zf.namelist())):
            raise DataError("Office 包含重复部件")
        if ext == ".docx":
            doc = xml_part(zf, "word/document.xml", budget)
            items, count = paragraphs(doc, max(0, min(4096, int(opts.get("maxParagraphs") or 400))))
            return {"category": "office", "format": "docx", "paragraphs": items, "totalParagraphs": count, "precisionWarnings": []}
        parts = ordered_parts(zf, "ppt/presentation.xml", "sldId", "ppt/slides", budget)
        slides = []
        limit = max(0, min(MAX_SHEETS, int(opts.get("maxSlides") or 200)))
        for i, (_, name) in enumerate(parts[:limit], 1):
            page = xml_part(zf, name, budget)
            lines, _ = paragraphs(page, 50)
            budget.charge_output({"part": name})
            slides.append({"slide": "幻灯片 " + str(i), "part": name, "lines": lines})
        return {"category": "office", "format": "pptx", "slideCount": len(parts), "slides": slides, "precisionWarnings": []}
