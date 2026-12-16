"""Bounded, read-only comparisons for declared outputs and native CSV plots."""
import base64
import csv
from decimal import Decimal, localcontext
import io
from itertools import zip_longest
import json
from os.path import normcase
import re
import zipfile

import local_data_figures as plots
import local_vectors
from workbench import figure_tables, science_plot, turns
from workbench.delimited_records import MAX_BYTES as MAX_TABLE_BYTES, MAX_RECORD_CHARS, records


MAX_PLOT_DATA_BYTES = 2 << 20
MAX_FIGURE_BYTES = 4 << 20
MAX_FIGURES = 12
# Only lightweight version stamps are retained past the initial batch. Leave room
# in the 4 MiB archive manifest for steps, files, inputs and execution receipts.
MAX_FIGURE_STAMPS = 1 << 20
MAX_AXES_BYTES = 128 << 10  # Aggregate optional geometry, independent of the archive's SVG budget.
MAX_CHANGES = 80
NUMBER = re.compile(r"[+-]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d{1,3})?", re.ASCII)
POSITIONAL = "按表头和数据行位置对比，首条数据为第 1 行。未匹配个体身份。"


def unit_columns(names):
    """Recognize explicit unit fields only. Never infer a conversion from a value."""
    return tuple(i for i, name in enumerate(names)
                 if re.search(r"(?:^|[_ .-])(?:units?|单位)$", name.strip(), re.IGNORECASE))


def _number(value):
    text = str(value)
    if len(text) <= 160 and NUMBER.fullmatch(text):
        number = Decimal(text)
        if abs(number.adjusted()) <= 120:
            return number
    return None


def _difference(before, after):
    a, b = _number(before), _number(after)
    delta = None
    if a is not None and b is not None:
        with localcontext() as context:
            context.prec = 512  # exactly covers both coefficient lengths and exponent span above
            delta = science_plot.show(b - a)
    return dict(before=before, after=after, delta=delta)


def _records(stream, separator):
    return records(stream, separator, MAX_RECORD_CHARS)


def _stream(raw):
    if b"\0" in raw:
        raise ValueError
    return io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="")


def _table(path, before, after):
    row = dict(path=path, changes=[], truncated=False, beforeRows=None, afterRows=None)
    if not path.lower().endswith((".csv", ".tsv")):
        return dict(row, status="unsupported", notice="此格式仅核对文件摘要。")
    if before is None or after is None:
        return dict(row, status="unavailable", notice="缺少原始或重算文件，无法逐格对比。")
    if max(len(before), len(after)) > MAX_TABLE_BYTES:
        return dict(row, status="unsupported", notice="文件超过逐格对比上限。")
    sep = "\t" if path.lower().endswith(".tsv") else ","
    try:
        with _stream(before) as a, _stream(after) as b:
            return _compare_cells(row, _records(a, sep), _records(b, sep), before == after)
    except (csv.Error, ValueError):
        return dict(row, status="unavailable", notice="表头、编码或数据行格式无效，或单条记录超出对比上限。")


def _row_count(position, current, remaining):
    if current is None:
        return position - 1
    return position + sum(1 for _ in remaining)


def _compare_cells(row, left, right, identical):
    names, columns = next(left), next(right)
    if names != columns:
        return dict(row, status="schema", notice="表头或列顺序改变，未配对单元格。",
                    beforeRows=sum(1 for _ in left), afterRows=sum(1 for _ in right))
    # Keep all provisional counts local. A malformed last row invalidates the entire comparison.
    changes = []
    units = unit_columns(names)
    mixed = False
    position = changed_rows = changed_cells = 0
    for position, (old, new) in enumerate(zip_longest(left, right), 1):
        if old is None or new is None:
            return dict(row, status="rows", notice="数据行数改变，未推断行间对应关系。",
                        beforeRows=_row_count(position, old, left), afterRows=_row_count(position, new, right))
        if old != new:
            mixed |= any(old[i] != new[i] for i in units)
            changed_rows += 1
            changed_cells += _append_changes(changes, position, names, old, new)
    notice = POSITIONAL
    if mixed:
        notice += "同一行位置的单位不同，已隐藏差值。请按样本对齐并核对单位。"
        for item in changes:
            item["delta"] = None
    if not identical and not changed_cells:
        notice = "文件字节已变化，解析后的单元格内容一致。"
    return dict(row, status="unchanged" if identical else "changed", notice=notice,
                beforeRows=position, afterRows=position, changedRows=changed_rows,
                changedCells=changed_cells, changes=changes, truncated=changed_cells > len(changes))


def _append_changes(changes, index, names, old, new):
    count = 0
    for name, a, b in zip(names, old, new, strict=True):
        if a != b:
            count += 1
            if len(changes) < MAX_CHANGES and max(len(a), len(b)) <= 256:
                changes.append(dict(row=index, column=name, **_difference(a, b)))
    return count


def _edited(db, row):
    head = db.execute("""SELECT version,svg FROM plot_edits WHERE image=?
                         ORDER BY rowid DESC LIMIT 1""", (row["id"],)).fetchone()
    if head:
        if tuple(head) != (row["version"], row["svg"]):
            raise ValueError
        if turns.exists(db, "workflow_chart_versions"):
            issued = db.execute("SELECT sha FROM workflow_chart_versions WHERE image=? AND version=?",
                                (row["id"],row["version"])).fetchone()
            if issued and issued[0] == plots.digest(row["svg"].encode()):
                return _candidate_ticks(row["initial_svg"]) != row["svg"]
        return True
    if row["initial_svg"] != row["svg"]:
        raise ValueError
    if turns.exists(db, "plot_version_programs"):
        entry = db.execute("SELECT initial FROM plot_version_programs WHERE image=?", (row["id"],)).fetchone()
        if entry and entry[0] != row["version"]:
            raise ValueError
    return False


def _record(db, row, paths):
    local_vectors.identifier(row["id"])
    local_vectors.identifier(row["version"])
    recipe = json.loads(row["recipe"])
    path = paths.get((normcase(recipe["path"]), row["source"]))
    if not path:
        return None
    if recipe.get("layout") or recipe["sha256"] != row["source"]:
        raise ValueError
    sha = plots.digest(row["svg"].encode())
    meta = dict(id=row["id"], version=row["version"], path=path, sha256=row["source"],
                method=recipe["settings"]["method"], edited=_edited(db, row), figureSha256=sha,
                initialSha256=plots.digest(row["initial_svg"].encode()),
                recipeSha256=plots.digest(row["recipe"].encode()), statsSha256=plots.digest(row["stats"].encode()))
    return dict(info=meta, recipe=recipe, stats=json.loads(row["stats"]), initial=row["initial_svg"], svg=row["svg"])


_PLATE_ERRORS = (ValueError, KeyError, TypeError, AttributeError, RecursionError)
_SIZE = """length(CAST(f.initial_svg AS BLOB))+length(CAST(v.svg AS BLOB))+
           length(CAST(f.recipe AS BLOB))+length(CAST(f.stats AS BLOB))"""


def _plate(db, chat, image, paths):
    row = db.execute(f"""SELECT f.id, f.source, f.recipe, f.stats, f.initial_svg, v.version, v.svg, {_SIZE} AS bytes
        FROM data_figures f JOIN vector_images v ON f.id=v.id WHERE f.id=? AND f.chat=?
        {plots.visible_condition(db)} AND {_SIZE}<=?""", (image, chat, MAX_FIGURE_BYTES)).fetchone()
    plate = _record(db, row, paths) if row else None
    if plate:
        plate["bytes"] = row["bytes"]
    return plate


def _first_batch_full(snapshot, size, budget):
    return "deferred" in snapshot or len(snapshot["figures"]) >= MAX_FIGURES or size > budget


def capture(db, chat, identities):
    """Called inside the authorized chat transaction, with digests from committed outputs."""
    snapshot = dict(figures=[], partial=False)
    if not identities or not turns.exists(db, "data_figures"):
        return snapshot
    paths = {(normcase(path), sha): path for path, sha in identities.items()}
    rows = db.execute(f"""SELECT f.id, {_SIZE} AS bytes
        FROM data_figures f JOIN vector_images v ON f.id=v.id
        WHERE f.chat=? {plots.visible_condition(db)}
        AND f.source IN (SELECT value FROM json_each(?)) ORDER BY f.rowid DESC""",
                      (chat, json.dumps(sorted(set(identities.values())))))
    budget, stamps = MAX_FIGURE_BYTES, MAX_FIGURE_STAMPS
    for item in rows:
        if item["bytes"] > MAX_FIGURE_BYTES:
            snapshot["partial"] = True
            continue
        try:
            plate = _plate(db, chat, item["id"], paths)
        except _PLATE_ERRORS:
            snapshot["partial"] = True
            continue
        if not plate:
            continue
        stamps -= len(json.dumps(plate["info"], indent=2)) + 96
        if stamps < 0:
            snapshot["partial"] = True
            break
        if _first_batch_full(snapshot, item["bytes"], budget):
            snapshot.setdefault("deferred", []).append(plate["info"])
        else:
            snapshot["figures"].append(plate)
            budget -= item["bytes"]
        del plate
    return snapshot


def metadata(captured):
    return [dict(item["info"]) for item in captured["figures"]] + list(captured.get("deferred", ()))


def _metrics(stats):
    values = {name: value for name, value in stats.items() if name != "groups"}
    for group in stats.get("groups", ()):
        for key in ("n", "mean", "sd"):
            values[f"x={group['x']} · {key}"] = group[key]
    return values


def _render(plate, before, after):
    recipe = plate["recipe"]
    if plots.digest(before) != recipe["sha256"]:
        raise ValueError
    spec = science_plot.options(recipe["settings"])
    # Reconstruct from local native code only. No saved driver is ever evaluated.
    names = [spec["x"], spec["y"]]
    first = figure_tables.read(before,recipe["path"],names)
    previous, old, initial = plots.computed(first,recipe["path"],recipe["sha256"],spec,None)
    if previous != recipe or old != plate["stats"] or initial != plate["initial"]:
        raise ValueError
    second = figure_tables.read(after,recipe["path"],names)
    current, new, svg = plots.computed(second,recipe["path"],plots.digest(after),spec,None)
    if current != dict(recipe, sha256=current["sha256"]):
        raise ValueError
    return _metrics(old), _metrics(new), svg, (first["pairs"],second["pairs"])


# Only typeset the newly computed native SVG. The paired-v2 source hash, original
# SVG bytes, numeric statistics and data-point titles remain reproducible.
_TICK = re.compile(r'(<text x="[\d.]+" y="[\d.]+" text-anchor="(end|middle)" font-size="12">)([-.\d]+)</text>')


def _tick_label(raw):
    if len(raw) <= 7:
        return raw
    value = Decimal(raw)
    for precision in range(5, 0, -1):
        label = format(value, f".{precision}g")
        if len(label) <= 7:
            return label
    return format(value, ".0e")


def _candidate_ticks(svg):
    previous = {}
    def tick(match):
        start, axis, raw = match.groups()
        label = _tick_label(raw)
        value = Decimal(label)
        if len(label) > 7 or (axis in previous and previous[axis] >= value):
            raise ValueError
        previous[axis] = value
        return start + label + "</text>"
    return _TICK.sub(tick, svg)


def _geometry(rows, method):
    # Reuse the archived method. Retain its original domain, including the two
    # fitted endpoints or the vertical sample-SD bars, without extending either.
    calculate = science_plot.regression if method == "ols" else science_plot.means
    _, points, line, bars = calculate(list(science_plot.pairs(rows)))
    return points, [line] if line else bars


def _axis(spec, name, values):
    unit = spec[name+"Unit"]
    label = spec[name] + (f" ({unit})" if unit else "")
    ticks = [_tick_label(science_plot.show(x)) for x in sorted({min(values),max(values)})]
    if len(label)>32 or any(len(t)>7 for t in ticks):
        raise ValueError
    if len(ticks)==2 and Decimal(ticks[0])>=Decimal(ticks[1]):
        raise ValueError
    return dict(label=label, ticks=ticks)


def _shared_axes(spec, rows):
    # Never change the versioned plot driver or rescale archived SVG pixels.
    # All endpoints are projected directly from the same validated input pairs.
    with localcontext() as context:
        context.prec = 64
        panels = [_geometry(data, spec["method"]) for data in rows]
        extent = [point for dots, _ in panels for point in dots]
        extent.extend(p for _, lines in panels for line in lines for p in line)
        xs, ys = zip(*extent)
        px, py = science_plot.scale(xs,78,560), science_plot.scale(ys,210,48)

        def project(point):
            return [round(px(point[0]),3),round(py(point[1]),3)]

        def panel(points, lines):
            return dict(points=list(map(project,points)), lines=[list(map(project,line)) for line in lines])
        return dict(x=_axis(spec,"x",xs), y=_axis(spec,"y",ys),
                    before=panel(*panels[0]), after=panel(*panels[1]))


def _add_axes(figure, spec, rows, budget):
    if not budget or figure["edited"] or figure["status"]!="changed" or spec["method"] not in ("ols","mean-sd"):
        return
    try:
        axes = _shared_axes(spec, rows)
    except (ValueError, ArithmeticError):
        return
    figure["sharedAxes"] = axes


def _can_redraw(before, after):
    return before is not None and after is not None and max(len(before), len(after)) <= MAX_PLOT_DATA_BYTES


def _figure(plate, before, after, axes_budget):
    info = dict(plate["info"], stats=[], oldSvg="", newSvg="")
    if not info["path"].lower().endswith(".csv"):
        return dict(info, status="unsupported", notice="仅支持原生 CSV 数据图重绘。"), {}
    if not _can_redraw(before, after):
        return dict(info, status="unavailable", notice="图件对应的输出缺失或超过重绘上限。"), {}
    try:
        old, new, svg, rows = _render(plate, before, after)
        left = local_vectors.valid_svg(plate["svg"]).encode()
    except (ValueError, ArithmeticError, KeyError, TypeError, csv.Error):
        return dict(info, status="unavailable", notice="原图配方、统计量或数据无法复核，未生成新图。"), {}
    try:
        formatted = _candidate_ticks(svg)
        right = local_vectors.valid_svg(formatted).encode()
    except ValueError:
        return dict(info, status="unavailable", notice="候选图刻度过近或无法安全显示，请调整单位后复核。"), {}
    names = dict.fromkeys([*old, *new])
    info["stats"] = [dict(name=name, **_difference(old.get(name), new.get(name))) for name in names]
    info["oldSvg"] = base64.b64encode(left).decode()
    info["newSvg"] = base64.b64encode(right).decode()
    info["status"] = "unchanged" if old == new and plate["initial"] == svg else "changed"
    prefix = f"figures/{info['id']}/"
    files = {prefix+"before.svg": left, prefix+"after.svg": right}
    if info["edited"]:
        info["notice"] = "变化判定依据原始图及统计量。"
        files[prefix+"initial.svg"] = plate["initial"].encode()
    if formatted != svg:
        info["tickFormat"] = "compact-v1"
        info["notice"] = info.get("notice", "") + "候选图刻度为简写，统计量保留原精度。"
    _add_axes(info,plate["recipe"]["settings"],rows,axes_budget)
    return info, files


def _missing(info, status, notice):
    return dict(info, status=status, stats=[], oldSvg="", newSvg="", notice=notice), {}


def _batch(items):
    """One budget for both the initial archive and each read-only preview page."""
    figures, files, remaining = [], {}, MAX_FIGURE_BYTES
    axes_budget = MAX_AXES_BYTES
    for info, rendered in items:
        figure, images = rendered
        size = sum(map(len, images.values())) + len(json.dumps(figure["stats"]))
        if images and size > remaining:
            if figures and size <= MAX_FIGURE_BYTES:
                break  # This pair fits a fresh page. Never split or silently omit it.
            figure, images = _missing(info, "unavailable", "单张图件对比超出展示上限，无法核对。")
        if images:
            remaining -= size
        if "sharedAxes" in figure:
            size = len(json.dumps(figure["sharedAxes"]))
            if size <= axes_budget:
                axes_budget -= size
            else:
                del figure["sharedAxes"]
        figures.append(figure)
        files.update(images)
    return figures, files


def compare(captured, before, after):
    """Return a JSON-ready bounded preview and passive SVGs for the result archive."""
    tables = [_table(path, before.get(path), after.get(path)) for path in sorted(before.keys() | after.keys())]
    partial = captured["partial"] or any(t["truncated"] or t["status"] not in ("changed", "unchanged") for t in tables)
    def render():
        for plate in captured["figures"]:
            path = plate["info"]["path"]
            yield plate["info"], _figure(plate, before.get(path), after.get(path), MAX_AXES_BYTES)
    figures, files = _batch(render())
    report = dict(tables=tables, figures=figures, partial=partial or any(not f["newSvg"] for f in figures))
    deferred = metadata(captured)[len(figures):]
    if deferred:
        report["deferredFigures"] = deferred
        report["partial"] = True  # Older clients cannot request these pages.
    return report, files


def _archived_table(archive, output, side):
    key = side + "Sha256"
    if not output[key]:
        return None
    member = archive.getinfo(side + "/" + output["path"])
    if member.file_size > MAX_PLOT_DATA_BYTES:
        return None
    raw = archive.read(member)
    if plots.digest(raw) != output[key]:
        raise ValueError("plot source differs from the confirmed snapshot")
    return raw


def _deferred(db, chat, stamps, archive, outputs):
    remaining = MAX_FIGURE_BYTES
    for info in stamps:
        path = info["path"]
        try:
            plate = _plate(db, chat, info["id"], {(normcase(path), info["sha256"]): path})
        except _PLATE_ERRORS:
            plate = None
        if not plate or plate["info"] != info:
            yield info, _missing(info, "conflict", "原图缺失或版本、配方、统计量已变化，无法按原快照重绘。")
            continue
        remaining -= plate["bytes"]
        if remaining < 0:
            break
        before, after = (_archived_table(archive, outputs[path], side) for side in ("before", "after"))
        yield info, _figure(plate, before, after, MAX_AXES_BYTES)
        del plate, before, after


def figure_page(db, chat, result, bundle, offset):
    """Page only through stamps in the verified comparison, never caller-supplied paths or IDs."""
    stamps = result["comparison"].get("deferredFigures", ())
    if type(offset) is not int or not 0 <= offset < len(stamps):
        raise ValueError("invalid figure page")
    outputs = {row["path"]: row for row in result["outputs"]}
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        batch = _deferred(db, chat, stamps[offset:offset + MAX_FIGURES], archive, outputs)
        figures, _ = _batch(batch)
    end = offset + len(figures)
    return dict(offset=offset, total=len(stamps), nextOffset=end if end < len(stamps) else None,
                figures=figures, partial=any(not f["newSvg"] for f in figures))
