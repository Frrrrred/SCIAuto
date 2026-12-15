"""Generate and reopen research figures from a selected member of the current project."""
import hashlib
import json
import os
import re
from pathlib import Path
from uuid import UUID,uuid5

import local_members
import local_vectors
from workbench import figure_tables,figure_store,plot_data,science_plot,turns,sav_capacity,sav_table
from workbench.project import Busy
from workbench.plot_data import DataError


def digest(data):
    return hashlib.sha256(data).hexdigest()


def member(project,lease,secret,item):
    with local_members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        path=item["path"]
        if directory or not path.lower().endswith((".csv",".sav",".xlsx")):
            raise DataError("请选择工程内的 SAV、CSV 或 XLSX 文件")
        sav_capacity.check_size(path,stat.st_size)
        data=os.read(fd,stat.st_size+1)
        if len(data)!=stat.st_size or os.fstat(fd).st_mtime_ns!=stat.st_mtime_ns:raise Busy("文件已改变，请重新选择")
    project.check(lease)
    return path,data,digest(data)


def access(project,lease,jobs,chat,operation):
    with project.transaction() as db:
        project.authorize(db,lease,operation)
        jobs._chat(db,lease,chat)


def fields(project,lease,jobs,secret,chat,item):
    access(project,lease,jobs,chat,"read")
    path,data,checksum=member(project,lease,secret,item)
    metadata=figure_tables.read(data,path)
    project.check(lease)
    return metadata|{"sha256":checksum,"path":path}


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS plot_sources(
        sha TEXT PRIMARY KEY, content BLOB NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS data_figures(
        id TEXT PRIMARY KEY REFERENCES vector_images(id),chat TEXT NOT NULL REFERENCES chats(id),
        source TEXT REFERENCES plot_sources(sha), recipe TEXT NOT NULL, stats TEXT NOT NULL, initial_svg TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS plot_edits(
        image TEXT REFERENCES data_figures(id),version TEXT,svg TEXT NOT NULL,PRIMARY KEY(image,version))""")


def visible_condition(db):
    if not turns.exists(db,"rewound_figures"):
        return ""
    return "AND NOT EXISTS(SELECT 1 FROM rewound_figures r WHERE r.chat=f.chat AND r.image=f.id)"


def manuscript_figures(db,chat):
    """Offer a bounded list of native charts without reading the SVGs or statistics."""
    if not turns.exists(db,"data_figures"):
        return []
    rows=db.execute(f"""SELECT f.id,v.prompt,v.version FROM data_figures f JOIN vector_images v
        ON v.id=f.id WHERE f.chat=? {visible_condition(db)} AND
        CASE WHEN json_valid(f.recipe) THEN json_extract(f.recipe,'$.layout') IS NULL ELSE 0 END
        ORDER BY f.rowid DESC LIMIT 100""",(chat,))
    return [dict(row) for row in rows]


def chat_figures(db,chat):
    if not turns.exists(db,"data_figures"):return []
    condition = visible_condition(db)
    rows=db.execute(f"""SELECT f.id,f.recipe,f.stats,v.prompt,v.version FROM data_figures f JOIN vector_images v
                    ON f.id=v.id WHERE chat=? {condition} ORDER BY f.rowid DESC""",(chat,))
    return [dict(id=r["id"],recipe=json.loads(r["recipe"]),stats=json.loads(r["stats"]),prompt=r["prompt"],version=r["version"]) for r in rows]


def prior(db,key,recipe):
    row=db.execute("SELECT recipe,stats FROM data_figures WHERE id=?",(key,)).fetchone()
    if row:
        if json.loads(row["recipe"])!=recipe:raise Busy("该绘图请求所用的数据或设置已经改变")
        return {"id":key,"stats":json.loads(row["stats"])}


def remember_edit(db,key,version,svg):
    row = db.execute("SELECT initial_svg FROM data_figures WHERE id=?",(key,)).fetchone() if turns.exists(db,"data_figures") else None
    if row:
        from local_figure_archive import save_edit
        save_edit(db,key,version,local_vectors.row(db,key)["version"],row[0],svg)
        db.execute("INSERT INTO plot_edits VALUES(?,?,?)",(key,version,svg))


def write(project,lease,jobs,chat,key,recipe,stats,svg,data,remember=None):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,chat)
        schema(db)
        previous=prior(db,key,recipe)
        if previous:return previous
        insert_chart(db, chat, key, recipe, stats, svg, data)
        if remember:remember(db)
        return {"id":key,"stats":stats}


def insert_chart(db, chat, key, recipe, stats, svg, data):
    spec=recipe["settings"]
    method={"ols":"线性回归","mean-sd":"均值 ± 样本标准差","panels":"观测值与残差","panel-lines":"观测曲线与残差 · 图例"}[spec["method"]]
    title=f"{recipe['path']} · {spec['y']} / {spec['x']} · {method}"
    if recipe.get("rowBlock"):
        first,last=recipe["rowRange"]
        title+=f" · 第 {first}–{last} 行 / 共 {recipe['totalRows']} 行"
    figure_store.insert(db,key,title,local_vectors.valid_svg(svg))
    db.execute("INSERT OR IGNORE INTO plot_sources VALUES(?,?)",(recipe["sha256"],data))
    db.execute("INSERT INTO data_figures VALUES(?,?,?,?,?,?)",
               (key,chat,recipe["sha256"],json.dumps(recipe,ensure_ascii=False),json.dumps(stats),svg))


def options(settings):
    spec = dict(settings)
    block = spec.pop("rowBlock", None)
    if block is not None and (type(block) is not int or block < 1):
        raise DataError("请选择有效的绘图行范围")
    return science_plot.options(spec), block


def calculate(result, spec):
    try:
        return science_plot.calculate(result["pairs"], spec)
    except DataError as error:
        first = result.get("rowRange", [1])[0]
        match = re.match(r"第 (\d+) 行：(.*)", str(error))
        if match and first > 1:
            raise DataError(f"第 {first+int(match[1])-1} 行：{match[2]}") from error
        raise


def computed(result, path, actual, spec, block):
    selected={f["name"]:f for f in result["fields"] if f["numeric"]}
    names=[spec["x"],spec["y"]]
    if not set(names)<=selected.keys():raise DataError("所选字段须为连续数值")
    stats,svg=calculate(result,spec)
    recipe=dict(path=path,sha256=actual,settings=spec,fields=[selected[n] for n in names],engine=result["engine"],
                methodVersion=science_plot.METHOD,missing="reject",codeSha256=digest(Path(science_plot.__file__).read_bytes()),
                readerSha256=digest(Path(plot_data.__file__).read_bytes()),image=plot_data.IMAGE if sav_capacity.is_sav(path) else None)
    if "xlsxReader" in result:
        recipe.update(xlsxReader=result["xlsxReader"],readerSha256=figure_tables.reader_digest())
    if "rowRange" in result:
        recipe.update(readerProfile=sav_table.PROFILE,readerSha256=sav_capacity.reader_digest(),
                      totalRows=result["rows"],rowBlock=block,rowRange=result["rowRange"])
    return recipe,stats,svg


def compute(data,path,actual,spec,block=None,legacy=False):
    result=figure_tables.read(data,path,[spec["x"],spec["y"]],block,legacy)
    return computed(result,path,actual,spec,block)



def generate(project,lease,jobs,secret,chat,item,checksum,intent,spec):
    local_vectors.identifier(intent)
    spec, block = options(spec)
    access(project,lease,jobs,chat,"write")
    path,data,actual=member(project,lease,secret,item)
    if actual!=checksum:raise Busy("源文件在选择字段后已改变，请重新读取")
    table=figure_tables.read(data,path,[spec["x"],spec["y"]],block)
    recipe,stats,svg=computed(table,path,actual,spec,block)
    key=uuid5(UUID(project.id),lease.sid+"/"+str(lease.generation)+"/"+chat+"/"+intent).hex
    from local_figure_archive import save_program
    return write(project,lease,jobs,chat,key,recipe,stats,svg,data,
                 lambda db:save_program(db,key,recipe,table["pairs"]))


def replay(project,lease,jobs,chat,key):
    local_vectors.identifier(key)
    with project.transaction() as db:
        project.authorize(db,lease)
        jobs._chat(db,lease,chat)
        if not turns.exists(db,"data_figures"):raise KeyError(key)
        row=db.execute("""SELECT recipe,stats,initial_svg,content FROM data_figures f
            JOIN plot_sources s ON s.sha=f.source WHERE f.id=? AND f.chat=?""",(key,chat)).fetchone()
        if not row:raise KeyError(key)
    recipe=json.loads(row["recipe"])
    data=row["content"]
    updated,stats,svg=compute(data,recipe["path"],digest(data),recipe["settings"],recipe.get("rowBlock"),legacy="readerProfile" not in recipe)
    project.check(lease)
    if updated!=recipe or stats!=json.loads(row["stats"]) or svg!=row["initial_svg"]:
        raise DataError("复算所用的数据、代码、环境或结果与生成记录不同")
    return {"stats":stats,"sha256":recipe["sha256"],"svgSha256":digest(svg.encode())}
