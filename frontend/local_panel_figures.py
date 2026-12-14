"""Immutable plot programs and model edits, attached to original project vector figures."""
from contextlib import contextmanager
import json
from uuid import uuid4
from workbench import panel_code as code, panel_curve, panel_legend, panel_region, turns
from workbench.project import Busy
import local_data_figures as figures
import local_panel_model
import local_vectors


def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS panel_programs(image TEXT PRIMARY KEY,driver TEXT,data TEXT,environment TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS panel_versions(image TEXT,version TEXT,parent TEXT,source TEXT,svg TEXT,annotation TEXT,model TEXT,PRIMARY KEY(image,version))")
    db.execute("CREATE TABLE IF NOT EXISTS panel_requests(image TEXT,intent TEXT,input TEXT,status TEXT,result TEXT,PRIMARY KEY(image,intent))")


def save_version(db,image,version,parent,source,svg,annotation,model):
    db.execute("INSERT INTO panel_versions VALUES(?,?,?,?,?,?,?)",(image,version,parent,source,svg,dump(annotation),dump(model)))


def version_runtime(db,image,version,base):
    if turns.exists(db,"panel_version_renderers"):
        row=db.execute("SELECT driver,environment FROM panel_version_renderers WHERE image=? AND version=?",(image,version)).fetchone()
        if row:
            return row
    return base


def save_runtime(db,image,version,driver,environment):
    db.execute("CREATE TABLE IF NOT EXISTS panel_version_renderers(image TEXT,version TEXT,driver TEXT,environment TEXT,PRIMARY KEY(image,version))")
    db.execute("INSERT INTO panel_version_renderers VALUES(?,?,?,?)",(image,version,driver,dump(environment)))


def note_fields(note,allowed=("size","label","style")):
    if isinstance(note,str):
        return note,{}
    if not isinstance(note,dict) or note.get("field") not in allowed:
        raise code.plot_data.DataError("请选择该对象支持的修改项")
    return note.get("text"),{"field":note["field"]}


def baseline(project,lease,jobs,secret,chat,item,checksum,intent,settings):
    from uuid import UUID,uuid5
    from workbench import figure_tables, sav_capacity
    local_vectors.identifier(intent)
    spec,block=figures.options(settings|{"method":"ols"})
    figures.access(project,lease,jobs,chat,"write")
    path,data,actual=figures.member(project,lease,secret,item)
    if actual!=checksum:raise Busy("源文件在选择字段后已改变")
    table=figure_tables.read(data,path,[spec["x"],spec["y"]],block)
    recipe,stats,_=figures.computed(table,path,actual,spec,block)
    values=code.series(table["pairs"],stats,spec)
    driver=code.runtime()
    with_legend=settings.get("method")=="panel-lines"
    source=panel_legend.initialize(code.INITIAL,spec["y"]) if with_legend else code.INITIAL
    rendered=code.render(driver,source,values)
    environment={"image":code.IMAGE,"python":rendered["python"],"driverSha256":code.digest(driver),"limits":code.LIMITS}
    recipe.update(settings=settings,layout="observed-residual",precision="centered-rational-v2",environment=environment)
    key=uuid5(UUID(project.id),lease.sid+"/"+str(lease.generation)+"/"+chat+"/"+intent).hex
    def remember(db):
        schema(db)
        head=local_vectors.row(db,key)
        db.execute("INSERT INTO panel_programs VALUES(?,?,?,?)",(key,driver,dump(values),dump(environment)))
        save_version(db,key,head["version"],None,source,head["svg"],{}, {})
    return figures.write(project,lease,jobs,chat,key,recipe,stats,rendered["svg"],data,remember)


class Panel:
    def __init__(self,scope,chat,image):
        self.project,self.lease,self.jobs=scope
        self.chat,self.image=chat,image
        local_vectors.identifier(image)

    @contextmanager
    def db(self,write=False):
        with self.project.transaction(write=write) as db:
            self.project.authorize(db,self.lease,"write" if write else "read")
            self.jobs._chat(db,self.lease,self.chat)
            if not turns.exists(db,"panel_programs"):raise KeyError("本图件没有绘图代码")
            if not db.execute("SELECT 1 FROM data_figures WHERE id=? AND chat=?",(self.image,self.chat)).fetchone():
                raise KeyError("图件不属于此会话")
            yield db

    def head(self,db,expected):
        if local_vectors.row(db,self.image)["version"]!=expected:raise Busy("图件版本已变化，请重开最新版本")

    def program(self,db):
        row=db.execute("SELECT * FROM panel_programs WHERE image=?",(self.image,)).fetchone()
        if not row:raise KeyError("未找到此图件的绘图程序")
        return row

    def read(self,version=None):
        with self.db() as db:
            current=local_vectors.row(db,self.image)
            version=version or current["version"]
            versions=db.execute("SELECT version,parent FROM panel_versions WHERE image=? ORDER BY rowid",(self.image,)).fetchall()
            row=db.execute("SELECT * FROM panel_versions WHERE image=? AND version=?",(self.image,version)).fetchone()
            if not row:raise ValueError("该版本未关联绘图代码")
            program=version_runtime(db,self.image,version,self.program(db))
            return dict(id=self.image,prompt=current["prompt"],version=version,head=current["version"],source=row["source"],svg=row["svg"],
                        annotation=json.loads(row["annotation"]),model=json.loads(row["model"]),versions=[dict(v) for v in versions],
                        environment=json.loads(program["environment"]),**panel_region.locations(row["svg"],code.TARGETS))

    def inputs(self,db,version=None):
        base=self.program(db)
        row=version_runtime(db,self.image,version,base)
        environment=json.loads(row["environment"])
        if (environment["image"],environment["driverSha256"])!=(code.IMAGE,code.digest(row["driver"])):
            raise ValueError("绘图环境版本不符")
        values=json.loads(base["data"])
        check_data(db,self.image,values)
        return row["driver"],values

    def reserve(self,version,intent,annotation):
        identity=dump([version,annotation,self.lease.sid,self.lease.generation])
        with self.db(True) as db:
            row=db.execute("SELECT * FROM panel_requests WHERE image=? AND intent=?",(self.image,intent)).fetchone()
            if row:return prior_request(row,identity)
            self.head(db,version)
            db.execute("INSERT INTO panel_requests VALUES(?,?,?,'pending',NULL)",(self.image,intent,identity))
            return None

    def checked_note(self,version,target,box,note):
        code.validate_box(box)
        record=self.read(version)
        if target in panel_region.IDS:
            text,fields=object_note(note,panel_region.FIELDS)
            choice=note.get("choice")
            hits=panel_region.confirm(record["regionBounds"],box,target,choice)
            return text,dict(fields,candidates=hits,choice=choice)
        if target in panel_curve.IDS:
            curves=record["curveTargets"]
            if [k for k,points in curves.items() if panel_curve.intersects(points,box)]!=[target]:
                raise ValueError("请只圈选一条曲线")
            return object_note(note,panel_curve.DEFAULTS)
        if target in panel_legend.IDS:
            code.selection(target,box,record["legendTargets"])
            return object_note(note,("label","position"))
        code.selection(target,box,record["axisTargets"])
        return note_fields(note)

    def redraw(self,library,version,target,box,note,intent):
        local_vectors.identifier(intent)
        note,fields=self.checked_note(version,target,box,note)
        if not isinstance(note,str) or not 0<len(note.strip())<=360:raise ValueError("请输入批注")
        normalized=[box["x"]/code.WIDTH,box["y"]/code.HEIGHT,box["width"]/code.WIDTH,box["height"]/code.HEIGHT]
        annotation={**fields,"target":target,"rectangle":box,"normalized":normalized,"viewBox":[0,0,code.WIDTH,code.HEIGHT],"note":note.strip(),"parent":version}
        saved=self.reserve(version,intent,annotation)
        if saved:return self.read(saved)
        try:return self.apply(library,version,annotation,intent)
        except Exception:
            with self.db(True) as db:
                db.execute("UPDATE panel_requests SET status='failed' WHERE image=? AND intent=? AND status='pending'",(self.image,intent))
            raise

    def apply(self,library,version,annotation,intent):
        before=self.read(version)
        with self.db() as db:
            driver,values=self.inputs(db)
            chat=self.jobs._chat(db,self.lease,self.chat)
            choice=(chat["model"],chat["label"])
        def guard(send=None):
            with self.db(True) as db:
                self.head(db,version)
                if send:send()
        line,model=local_panel_model.propose(library,choice,before["source"],annotation,guard)
        target=annotation["target"]
        field=annotation.get("field","size")
        source,expected=edited_program(before["source"],target,line,field)
        driver=renderer_for(driver,source)
        rendered=code.render(driver,source,values)
        svg=local_vectors.valid_svg(rendered["svg"])
        check_redraw(before["svg"],svg,expected)
        environment=dict(before["environment"],driverSha256=code.digest(driver),python=rendered["python"])
        with self.db(True) as db:
            self.head(db,version)
            updated=uuid4().hex
            save_runtime(db,self.image,updated,driver,environment)
            save_version(db,self.image,updated,version,source,svg,annotation,model)
            db.execute("UPDATE vector_images SET version=?,svg=? WHERE id=?",(updated,svg,self.image))
            db.execute("UPDATE panel_requests SET status='done',result=? WHERE image=? AND intent=?",(updated,self.image,intent))
        return self.read(updated)

    def replay(self,version=None):
        stored=self.read(version)
        with self.db() as db:driver,values=self.inputs(db,stored["version"])
        svg=code.render(driver,stored["source"],values)["svg"]
        self.project.check(self.lease)
        if svg!=stored["svg"]:raise ValueError("重绘结果与此版本不符")
        return {"version":stored["version"],"svgSha256":code.digest(svg)}


def renderer_for(driver,source):
    lines=source.splitlines()
    curves=any(line.startswith("panel(") and "=" in line for line in lines)
    return code.title_renderer(driver,curves=curves,regions=any(line.startswith("region(") for line in lines))


def check_redraw(before,after,expected):
    target=expected[0]
    if target in panel_region.IDS:return panel_region.check(before,after,*expected)
    if target in panel_curve.IDS:return panel_curve.check(before,after,*expected)
    return code.only_axis_change(before,after,*expected)


def object_note(note,allowed):
    if not isinstance(note,dict):raise ValueError("请选择修改项")
    return note_fields(note,allowed)


def edited_program(source,target,line,field):
    if target in panel_region.IDS:return panel_region.edit(source,target,line,field)
    if target in panel_curve.IDS:return panel_curve.edit(source,target,line,field)
    if target in panel_legend.IDS:
        return panel_legend.edit(source,target,line,field)
    edited=code.patch_source(source,target,line,field)
    return edited,(target,field,code.properties(line,target)[field])


def check_data(db,image,values):
    from workbench import figure_tables, sav_capacity
    row=db.execute("SELECT content,recipe,stats FROM data_figures JOIN plot_sources ON source=sha WHERE id=?",(image,)).fetchone()
    recipe=json.loads(row["recipe"])
    if figures.digest(row["content"])!=recipe["sha256"]:raise ValueError("图件原始数据摘要不符")
    spec=recipe["settings"]
    raw=figure_tables.read(row["content"],recipe["path"],[spec["x"],spec["y"]],recipe.get("rowBlock"),legacy="readerProfile" not in recipe)
    if "xlsxReader" in recipe and figure_tables.reader_digest()!=recipe["readerSha256"]:
        raise ValueError("所存 Excel 读取器与原记录不符")
    if "readerProfile" in recipe and (raw["rowRange"],raw["rows"],sav_capacity.reader_digest())!=(recipe["rowRange"],recipe["totalRows"],recipe["readerSha256"]):
        raise ValueError("所存行范围或读取器版本与原始记录不符")
    exact=code.series(raw["pairs"],json.loads(row["stats"]),spec)
    if recipe.get("precision")=="centered-rational-v2":
        if exact!=values:raise ValueError("绘图数据与原始输入不符")
    else:check_legacy_values(exact,values)


def check_legacy_values(exact,stored):
    from decimal import Decimal
    def pairs(rows):
        return [[Decimal(str(x)),Decimal(str(y))] for x,y in rows]
    observed=pairs(exact["series"]["observed"])
    if pairs(stored["series"]["observed"])!=observed or exact["labels"]!=stored["labels"]:
        raise ValueError("旧图的观测值无法与原数据对应")
    expected=pairs(exact["series"]["residual"])
    previous=pairs(stored["series"]["residual"])
    ys=[y for x,y in observed]
    tolerance=(max(ys)-min(ys))*Decimal("1e-10")
    if len(previous)!=len(expected) or any(x!=u or abs(y-v)>tolerance for (x,y),(u,v) in zip(previous,expected)):
        raise ValueError("旧图的残差无法通过原始数据复算")


def prior_request(row,identity):
    if row["input"]!=identity:raise Busy("同一请求的版本或批注已变化")
    if row["status"]!="done":raise Busy("该请求已登记，请核对结果")
    return row["result"]
