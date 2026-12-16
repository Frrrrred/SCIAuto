"""Read and export one immutable version within the selected project's chat."""
import json
import platform
from pathlib import Path
from workbench import figure_archive as archive, figure_tables, plot_data, sav_capacity, turns
import local_vectors


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def apply_builtin_edits(base, source):
    """Apply ordered edits to the regenerated base within the desktop SVG size limit."""
    edit = json.loads(source)
    if not isinstance(edit, dict) or edit.get("baseSha256") != archive.digest(base.encode()):
        raise ValueError("手工编辑所用的底图不符")
    replacements = edit.get("replacements")
    if not isinstance(replacements, list):
        raise ValueError("图件编辑记录无效")
    cursor = size = 0
    parts = []
    for replacement in replacements:
        if not isinstance(replacement, list) or len(replacement) != 3:
            raise ValueError("图件编辑记录无效")
        start, end, value = replacement
        if (type(start) is not int or type(end) is not int or not cursor <= start <= end <= len(base)
                or not isinstance(value, str)):
            raise ValueError("图件编辑区间无效")
        unchanged = base[cursor:start]
        size += len(unchanged.encode()) + len(value.encode())
        if size > 16 * 1024 * 1024:
            raise ValueError("图件超过大小限制")
        parts.extend((unchanged, value))
        cursor = end
    tail = base[cursor:]
    if size + len(tail.encode()) > 16 * 1024 * 1024:
        raise ValueError("图件超过大小限制")
    parts.append(tail)
    return "".join(parts)


def save_program(db, image, recipe, pairs):
    db.execute("""CREATE TABLE IF NOT EXISTS plot_version_programs(
        image TEXT PRIMARY KEY,initial TEXT,driver TEXT,data TEXT,python TEXT,driver_sha TEXT,data_sha TEXT)""")
    head = local_vectors.row(db, image)["version"]
    driver=archive.driver(recipe)
    data=packed(dict(settings=recipe["settings"], pairs=pairs))
    db.execute("INSERT INTO plot_version_programs VALUES(?,?,?,?,?,?,?)",
               (image, head, driver, data, platform.python_version(),archive.digest(driver.encode()),archive.digest(data.encode())))


def save_edit(db, image, child, parent, baseline, svg):
    db.execute("""CREATE TABLE IF NOT EXISTS plot_edit_sources(
        image TEXT,version TEXT,parent TEXT,source TEXT,PRIMARY KEY(image,version))""")
    db.execute("INSERT INTO plot_edit_sources VALUES(?,?,?,?)",
               (image, child, parent, packed(archive.edit_source(baseline, svg))))


def initial_record(db, image, head, edits, *, metadata_only=False):
    """Only the first edit is needed to recover the initial identity in legacy archives."""
    fields = "initial" if metadata_only else "*"
    program = db.execute(f"SELECT {fields} FROM plot_version_programs WHERE image=?", (image,)).fetchone() if turns.exists(db,"plot_version_programs") else None
    initial = program["initial"] if program else archive.initial_version(image, head, edits)
    if not program and edits and turns.exists(db,"plot_edit_sources"):
        first=db.execute("SELECT parent FROM plot_edit_sources WHERE image=? AND version=?",(image,edits[0])).fetchone()
        if first:initial=first[0]
    return program, initial


def version_list(db, image, head, *, metadata_only=False):
    edits = [r[0] for r in db.execute("SELECT version FROM plot_edits WHERE image=? ORDER BY rowid", (image,))]
    program, initial = initial_record(db, image, head, edits, metadata_only=metadata_only)
    ids = [initial, *edits]
    if ids[-1] != head:
        raise ValueError("图件编辑历史与当前版本不符")
    return program, initial, [dict(version=key,parent=prev) for key,prev in zip(ids,[None,*ids[:-1]])]


def stored_science(db, row, head, version):
    image = row["id"]
    program, initial, versions = version_list(db, image, head)
    by_id = {v["version"]:v for v in versions}
    if version not in by_id:
        raise KeyError("图件没有这个版本")
    svg = row["initial_svg"]
    if version != initial:
        svg = db.execute("SELECT svg FROM plot_edits WHERE image=? AND version=?", (image, version)).fetchone()[0]
    persisted = db.execute("SELECT parent,source FROM plot_edit_sources WHERE image=? AND version=?",(image,version)).fetchone() if turns.exists(db,"plot_edit_sources") else None
    parent = by_id[version]["parent"]
    if persisted and persisted["parent"] != parent:
        raise ValueError("图件父版本不符")
    source = persisted["source"] if persisted else packed(archive.edit_source(row["initial_svg"], svg))
    return dict(id=image, version=version, parent=parent, head=head, versions=versions, svg=svg, source=source,
                initial=initial, recovered=program is None, editRecovered=bool(parent and not persisted)), program


def legacy_inputs(row, recipe):
    reader = sav_capacity.reader_digest() if "readerProfile" in recipe else archive.digest(Path(plot_data.__file__).read_bytes())
    if "xlsxReader" in recipe:
        reader = figure_tables.reader_digest()
    if reader != recipe["readerSha256"]:
        raise ValueError("缺少与原记录一致的数据读取程序")
    spec = recipe["settings"]
    raw = figure_tables.read(row["content"],recipe["path"],[spec["x"],spec["y"]],recipe.get("rowBlock"),legacy="readerProfile" not in recipe)
    if raw["engine"] != recipe["engine"]:
        raise ValueError("数据读取器版本与原记录不同")
    return dict(pairs=raw["pairs"], settings=spec)


def science_payload(row, recipe, program):
    if program:
        if archive.digest(program["data"].encode())!=program["data_sha"]:
            raise ValueError("归档绘图输入摘要不符")
        return program["driver"],json.loads(program["data"]),dict(createdPython=program["python"],origin="archived",driverSha256=program["driver_sha"])
    return archive.driver(recipe),legacy_inputs(row,recipe),dict(origin="recovered-from-matching-program")


def source_data(project, row, recipe, lease, *, full=False):
    """Check a live member without loading the archived source or running its renderer."""
    from workbench import agent_tools, file_evidence
    from local_research_impact import upstream
    relative, expected = recipe["path"], recipe["sha256"]
    origin = None
    if row["source"] != expected:
        raise ValueError("图件原始数据版本与绘图设置不符")
    try:
        check = file_evidence.FileCheck(project, full=full)
        path, _ = agent_tools.resolve_workspace_path(project.path, relative)
        actual = check.digest(path)
        status = "current" if actual == expected else "changed"
        if status == "current":
            origin = upstream(project, lease, row["chat"], relative, expected, check)
        check.finish()
    except file_evidence.Deferred:
        status = "deferred"
    except (OSError, ValueError):
        status = "unavailable"
    data = dict(path=relative, sha256=expected, status=status, stats=json.loads(row["stats"]))
    if origin and status == "current":
        data["upstream"] = origin
    return data


class FigureArchive:
    def __init__(self, scope, chat, image):
        self.project, self.lease, self.jobs = scope
        self.chat, self.image = chat, image
        local_vectors.identifier(image)

    def figure(self, db, bundle):
        self.project.authorize(db,self.lease)
        self.jobs._chat(db,self.lease,self.chat)
        if turns.exists(db,"data_figures"):
            from local_data_figures import visible_condition
            content = "s.content," if bundle else ""
            row=db.execute(f"""SELECT f.*,{content}v.version AS head,v.prompt FROM data_figures f
                JOIN plot_sources s ON s.sha=f.source JOIN vector_images v ON v.id=f.id
                WHERE f.id=? AND f.chat=? {visible_condition(db)}""",(self.image,self.chat)).fetchone()
            if row is not None:return row
        raise KeyError("当前会话中没有此图件")

    def attachment(self, version):
        """Explicit user request to recheck a current plot, even for large inputs."""
        record = self.record(version, full=True)
        with self.project.transaction() as db:
            head = self.figure(db, False)["head"]
            if head != version or head != record["head"] or local_vectors.row(db, self.image)["svg"] != record["svg"]:
                raise ValueError("核对期间图件版本已改变，请刷新图件。")
        return {k: record[k] for k in ("id", "head", "version", "svg", "sourceData")}

    def record(self, version, *, bundle=False, full=False):
        with self.project.transaction() as db:
            row=self.figure(db,bundle)
            version=version or row["head"]
            recipe=json.loads(row["recipe"])
            if bundle and archive.digest(row["content"]) != recipe["sha256"]:
                raise ValueError("原始输入摘要不符")
            if recipe.get("layout"):
                if not bundle:raise ValueError("请用双面板图件的版本入口")
                return self.panel(db,row,version,recipe)
            record,program=stored_science(db,row,row["head"],version)
            record["prompt"]=row["prompt"]
            if not bundle:
                if program:
                    record["algorithm"]=program["driver"]
                elif archive.digest(Path(archive.science_plot.__file__).read_bytes())==recipe["codeSha256"]:
                    record["algorithm"]=archive.driver(recipe)
        if not bundle:
            record["sourceData"] = source_data(self.project, row, recipe, self.lease, full=full)
            self.project.check(self.lease)
            return record
        driver,data,env=science_payload(row,recipe,program)
        return self.payload(row,recipe,record,driver,data,env)

    def panel(self, db, row, version, recipe):
        from local_panel_figures import version_runtime,check_data
        base=db.execute("SELECT * FROM panel_programs WHERE image=?",(self.image,)).fetchone()
        found=db.execute("SELECT * FROM panel_versions WHERE image=? AND version=?",(self.image,version)).fetchone()
        if not found:
            raise KeyError("图件没有这个版本")
        rt=version_runtime(db,self.image,version,base)
        record=dict(found)
        data=json.loads(base["data"])
        check_data(db,self.image,data)
        return self.payload(row,recipe,record,rt["driver"],data,json.loads(rt["environment"]))

    def payload(self, row, recipe, record, driver, data, env):
        default=archive.digest(driver.encode())
        if env.get("driverSha256",default)!=default:
            raise ValueError("绘图驱动摘要不符")
        if "image" in env:
            from workbench import panel_code
            if env["image"] != panel_code.IMAGE:
                raise ValueError("绘图运行环境不符")
        return dict(record=record,driver=driver,data=data,raw=row["content"],recipe=recipe,env=env,
                    storedStats=row["stats"],initialSvg=row["initial_svg"])

    def reproduced(self, version):
        contents=self.record(version,bundle=True)
        rec=contents["record"]
        recipe = contents["recipe"]
        if (not recipe.get("layout")
                and recipe.get("codeSha256") == archive.digest(Path(archive.science_plot.__file__).read_bytes())
                and contents["driver"] == archive.driver(recipe)):
            data = contents["data"]
            settings = archive.science_plot.options(data["settings"])
            stats, base = archive.science_plot.calculate(data["pairs"], settings)
            if settings != recipe["settings"] or stats != json.loads(contents["storedStats"]):
                raise ValueError("复算结果中的统计量或字段设置与图件记录不符")
            if base != contents["initialSvg"]:
                raise ValueError("复算结果与归档底图不符")
            contents["analysis"] = dict(statistics=stats,baseSha256=archive.digest(base.encode()),
                                        edited=rec["svg"] != base)
            svg = apply_builtin_edits(base, rec["source"])
            runtime = dict(backend="builtin-science", replayPython=platform.python_version())
        else:
            from workbench import panel_code
            result = panel_code.render(contents["driver"], rec["source"], contents["data"])
            svg = result["svg"]
            runtime = dict(backend="isolated-container", image=panel_code.IMAGE,
                           limits=panel_code.LIMITS, replayPython=result["python"])
        if svg!=rec["svg"]:
            raise ValueError("复算结果与所选版本不符")
        self.project.check(self.lease)
        return contents,runtime

    def replay(self, version):
        contents,runtime=self.reproduced(version)
        return {"svgSha256":archive.digest(contents["record"]["svg"].encode()),"version":contents["record"]["version"],
                "backend":runtime["backend"]}

    def export(self, version):
        contents,runtime=self.reproduced(version)
        rec=contents["record"]
        manifest=dict(format="sciauto-figure-v1",project=self.project.id,chat=self.chat,image=self.image,version=rec["version"],
                      parent=rec["parent"],recipe=contents["recipe"],environment={**contents["env"], **runtime},
                      recovered=rec.get("recovered",False),
                      editRecovered=rec.get("editRecovered",False))
        if "analysis" in contents:
            manifest["analysis"] = contents["analysis"]
        raw="original"+Path(contents["recipe"]["path"]).suffix.lower()
        files={"render.py":contents["driver"].encode(), "input.json":packed(dict(data=contents["data"],source=rec["source"])).encode(),
               "figure.svg":rec["svg"].encode(),raw:contents["raw"]}
        return archive.encoded_package(manifest,files)
