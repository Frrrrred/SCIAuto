"""Project-scoped library of indexed PDF editions, citations and manuscript revisions."""
import base64
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import json
import math
import os
import re
from concurrent.futures import Future
from threading import BoundedSemaphore,Lock
from time import time_ns
from pathlib import Path

import local_bibtex as bibtex
import local_round_log as round_log
import local_manuscript_package as packages
import local_members
import local_edit_conflict
import local_manuscript_workspace as workspace
import local_scan_index as scans
from workbench import literature_metadata
from workbench.plot_data import ContainerUnavailable, DataError
from workbench.project import Busy
from workbench.research_engine import DIARIZATION as _DEFAULT_DIARIZATION, role_image, run as engine

DIARIZATION = _DEFAULT_DIARIZATION

COMPILE_SLOTS=BoundedSemaphore(2)
COMPILE_LOCK=Lock()
ACTIVE_BUILDS={}

def shared_build(key,operation,exclusive=False):
    with COMPILE_LOCK:
        waiter=ACTIVE_BUILDS.get(key)
        if waiter is None:
            current=Future()
            ACTIVE_BUILDS[key]=current
    if waiter is not None:
        if exclusive:raise Busy("此版本正在编译，请在完成后从头重新编译")
        return waiter.result()
    try:
        value=operation()
        current.set_result(value)
        return value
    except BaseException as error:
        current.set_exception(error)
        raise
    finally:
        with COMPILE_LOCK:ACTIVE_BUILDS.pop(key)


DEFAULTS={"tex":"\\documentclass{article}\n\\usepackage{fontspec}\n\\setmainfont{WenQuanYi Micro Hei}\n\\begin{document}\n\n\\end{document}\n",
          "typ":'= Research notes\n\n'}
SCHEMA=[
    "CREATE TABLE IF NOT EXISTS research_pdfs(sha TEXT PRIMARY KEY,data BLOB NOT NULL,pages TEXT NOT NULL,title TEXT,author TEXT)",
    "CREATE TABLE IF NOT EXISTS research_library(chat TEXT REFERENCES chats(id),sha TEXT REFERENCES research_pdfs(sha),path TEXT,PRIMARY KEY(chat,sha))",
    "CREATE TABLE IF NOT EXISTS manuscripts(chat TEXT REFERENCES chats(id),kind TEXT,rev INTEGER,source TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))",
    "CREATE TABLE IF NOT EXISTS manuscript_builds(chat TEXT,kind TEXT,rev INTEGER,result TEXT NOT NULL,PRIMARY KEY(chat,kind,rev))",
    "CREATE TABLE IF NOT EXISTS speech_batches(chat TEXT REFERENCES chats(id),id TEXT,output TEXT,PRIMARY KEY(chat,id))"]


def b64(data):return base64.b64encode(data).decode("ascii")


def compile_snapshot(kind,source,package,clean=False):
    with COMPILE_SLOTS:
        started=time_ns()//1_000_000
        try:
            args=dict(kind=kind,source=source,package=package)
            if clean:args["clean"]=True
            result=engine("compile",args)
        except DataError as error:
            issue = {"line": None, "message": str(error)}
            if isinstance(error, ContainerUnavailable):
                issue["dependency"] = "docker"
            elif str(error) in ("缺少排版工具 typst", "缺少排版工具 xelatex"):
                issue["dependency"] = "tex_typst"
            result={"ok":False,"error":issue}
        return result|{"execution":{"startedMs":started,"finishedMs":time_ns()//1_000_000}}


def member(project,lease,secret,item,extensions,limit):
    with local_members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        if directory or not item["path"].lower().endswith(extensions):raise DataError("工程文件类型不匹配")
        if not 0<stat.st_size<=limit:raise DataError("文件为空或超过大小上限")
        data=os.read(fd,stat.st_size+1)
        after=os.fstat(fd)
        if after.st_mtime_ns!=stat.st_mtime_ns or len(data)!=stat.st_size:raise Busy("源文件已改变，请重新选择")
    project.check(lease)
    return data


def valid_kind(kind):
    if not isinstance(kind, str) or kind not in DEFAULTS:raise DataError("请选择 LaTeX 或 Typst 文稿")


def latest(db,chat,kind):
    row=db.execute("SELECT rev,source FROM manuscripts WHERE chat=? AND kind=? ORDER BY rev DESC LIMIT 1",(chat,kind)).fetchone()
    return dict(row) if row else {"rev":0,"source":DEFAULTS[kind]}


def paper(db,chat,sha):
    row=db.execute("""SELECT p.*,l.path FROM research_library l JOIN research_pdfs p USING(sha)
        WHERE l.chat=? AND sha=? AND NOT """+literature_metadata.LEGACY_METADATA,(chat,sha)).fetchone()
    if not row:raise KeyError(sha)
    return row


def locate(pages,query):
    for number,page in enumerate(pages,1):
        for match in re.finditer(re.escape(query), page, re.I):
            start = max(0, match.start() - 55)
            yield dict(page=number, start=start, offset=match.start(), quote=page[start:match.end()+90])


def tex_text(text):
    special={"\\":r"\textbackslash{}","{":r"\{","}":r"\}","~":r"\textasciitilde{}","^":r"\textasciicircum{}"}
    return "".join(special.get(c,("\\"+c if c in "#$%&_" else c)) for c in text)


def checked_quote(pages,page,start,quote):
    if type(page)!=int or not 1<=page<=len(pages):raise DataError("页码无效")
    if type(start)!=int or start<0 or not isinstance(quote,str) or not 1<=len(quote)<=400:
        raise DataError("引文位置无效")
    if pages[page-1][start:start+len(quote)]!=quote:raise DataError("引文与所选原页不一致")


def document(db,chat,kind,rev):
    row=db.execute("SELECT source FROM manuscripts WHERE chat=? AND kind=? AND rev=?",(chat,kind,rev)).fetchone()
    if not row:raise KeyError(rev)
    return row[0]


def record_clean(db,chat,rev,result):
    db.execute("CREATE TABLE IF NOT EXISTS manuscript_clean_runs "
               "(id INTEGER PRIMARY KEY,chat TEXT NOT NULL,rev INTEGER NOT NULL,result TEXT NOT NULL)")
    summary={key:result[key] for key in ("ok","execution","steps","workspace","sandbox","error") if key in result}
    db.execute("INSERT INTO manuscript_clean_runs(chat,rev,result) VALUES(?,?,?)",(chat,rev,json.dumps(summary)))


def clean_history(db,chat):
    from workbench import turns
    if not turns.exists(db,"manuscript_clean_runs"):
        return []
    rows=db.execute("SELECT id,rev,result FROM manuscript_clean_runs WHERE chat=? ORDER BY id DESC LIMIT 100",(chat,))
    return [json.loads(row[2])|{"id":row[0],"rev":row[1]} for row in rows]


class Desk:
    def __init__(self,scope,secret,chat):
        self.project,self.lease,self.jobs=scope;self.secret=secret;self.chat=chat


    @contextmanager
    def transaction(self,write=False):
        from workbench import turns
        with ExitStack() as handles, ExitStack() as rollback:
            self.file_handles,self.rollback_files=handles,rollback
            with self.project.transaction(write=write) as db:
                self.project.authorize(db,self.lease,"write" if write else "read")
                self.jobs._chat(db,self.lease,self.chat)
                turns.ensure_tables(db,write,[*SCHEMA,literature_metadata.SCHEMA])
                yield db
            rollback.pop_all()

    def index(self,item):
        self.project.check(self.lease,"write")
        data=member(self.project,self.lease,self.secret,item,(".pdf",),128<<20)
        checksum=sha256(data).hexdigest()
        with self.transaction() as db:
            row=db.execute("SELECT pages,title,author FROM research_pdfs WHERE sha=?",(checksum,)).fetchone()
            scan=scans.cached(db,checksum)
        base_at=scan["at"] if scan else None
        previous=dict(row) if row else None
        if previous:
            previous["pages"]=json.loads(previous["pages"])
        if scans.current(scan,engine=engine):
            book,ocr=previous,None
        else:
            book,ocr=scans.indexed(None if scan else previous,engine,b64(data))
        with self.transaction(True) as db:
            db.execute("INSERT OR IGNORE INTO research_pdfs VALUES(?,?,?,?,?)",
                       (checksum,data,json.dumps(book["pages"]),book["title"],book["author"]))
            if ocr:
                scans.persist(db,checksum,book["pages"],ocr,base_at=base_at,engine=engine)
            db.execute("INSERT OR IGNORE INTO research_library VALUES(?,?,?)",(self.chat,checksum,item["path"]))
            current=paper(db,self.chat,checksum)
            return dict(sha=checksum,title=current["title"] or Path(current["path"]).stem,pages=len(book["pages"]))

    def search(self,query):
        if not isinstance(query,str) or not 1<=len(query.strip())<=160:raise DataError("请输入 1 至 160 字的检索词")
        with self.transaction() as db:
            rows=db.execute("""SELECT sha,title,path,pages FROM research_library l JOIN research_pdfs p USING(sha)
                WHERE chat=? AND NOT """+literature_metadata.LEGACY_METADATA+" ORDER BY l.rowid",(self.chat,))
            hits=[]
            for row in rows:
                position=scans.positions(scans.cached(db,row["sha"]))
                for hit in locate(json.loads(row["pages"]),query.strip()):
                    hits.append(hit|position(hit["page"],hit["offset"],hit["offset"]+len(query.strip()))|dict(sha=row["sha"],title=row["title"] or Path(row["path"]).stem,path=row["path"]))
                    if len(hits)==101:return {"hits":hits[:100],"truncated":True}
            return {"hits":hits,"truncated":False}

    def citation(self,sha,page,start,quote,kind):
        valid_kind(kind)
        with self.transaction() as db:
            row=paper(db,self.chat,sha);pages=json.loads(row["pages"])
            checked_quote(pages,page,start,quote)
            reference=", ".join(x for x in (row["author"],row["title"] or Path(row["path"]).stem,f"p. {page}",row["path"],sha[:12]) if x)
            if kind=="tex":snippet=tex_text(quote)+r"\footnote{"+tex_text(reference)+"}"
            else:snippet="#text("+json.dumps(quote,ensure_ascii=False)+")#footnote[#text("+json.dumps(reference,ensure_ascii=False)+")]"
            return dict(snippet=snippet,reference=reference,sha=sha,page=page)

    def source_pdf(self,sha):
        with self.transaction() as db:return {"pdf":b64(paper(db,self.chat,sha)["data"])}

    def state(self,kind):
        valid_kind(kind)
        with self.transaction() as db:
            state=latest(db,self.chat,kind)
            state=workspace.observe(db,self,kind,state)
            papers=[dict(r) for r in db.execute("SELECT sha,path,title FROM research_library l JOIN research_pdfs p USING(sha) WHERE chat=? AND NOT "+literature_metadata.LEGACY_METADATA+" ORDER BY l.rowid",(self.chat,))]
            revs=[r[0] for r in db.execute("SELECT rev FROM manuscripts WHERE chat=? AND kind=? ORDER BY rev DESC LIMIT 100",(self.chat,kind))]
            builds=db.execute("SELECT rev,result FROM manuscript_builds WHERE chat=? AND kind=? ORDER BY rev DESC",(self.chat,kind))
            last_pdf=None
            error=None
            pending=None
            for built_rev,raw in builds:
                summary=json.loads(raw)
                if built_rev==state["rev"]:
                    error=summary.get("error")
                    if summary.get("pending"):pending=built_rev
                if summary["ok"]:
                    last_pdf=built_rev
                    break
            batches=[json.loads(r[0]) for r in db.execute("SELECT output FROM speech_batches WHERE chat=? ORDER BY rowid DESC LIMIT 10",(self.chat,))]
            from local_catalogue import latest_dataset
            if kind == "tex":
                bib_state = bibtex.latest(db)
                bib_state=workspace.observe(db,self,'bib',bib_state)
                catalog = {"bibtex": bib_state, "cleanRuns": clean_history(db, self.chat)}
            elif kind == "typ" and not state.get("workspace"):
                from local_data_figures import manuscript_figures
                catalog = {"dataFigures": manuscript_figures(db,self.chat)}
            else:
                catalog = {}
            return state|catalog|dict(package=packages.lookup(db,self.chat,kind,state["rev"]),papers=papers,metadata=literature_metadata.records(db,self.chat),scans=scans.receipts(db,self.chat,engine=engine),versions=revs,lastPdf=last_pdf,pendingBuild=pending,error=error,batches=batches,dataset=latest_dataset(db,self.chat))

    def bibliography_keys(self,files):
        with self.transaction():
            return bibtex.index_files(files)

    def save_bibliography(self,base,source):
        with self.transaction(True) as db:
            token=None
            if isinstance(source,dict):
                token,source=source.get("workspace"),source.get("source")
            res=bibtex.save(db,base,source)
            binding=workspace.sync(db,self,"bib",base,res["rev"],source,token)
            return dict(res,workspace=binding) if binding else res

    def save_for_compile(self,kind,base,payload):
        return self.save(kind,base,payload,queue=True)

    def save(self,kind,base,payload,queue=False):
        valid_kind(kind)
        if type(base)!=int or base<0:raise DataError("文稿版本无效")
        with self.transaction(True) as db:
            return self.save_in(db,kind,base,payload,queue)

    def save_in(self,db,kind,base,payload,queue,author=("owner",None,None)):
        from local_document_versions import record_author
        previous=latest(db,self.chat,kind)
        old=packages.lookup(db,self.chat,kind,previous["rev"])
        token = None
        if isinstance(payload, dict):
            token = payload.get("workspace")
            payload = {k: v for k, v in payload.items() if k not in ("workspace", "allowLarge")}
            if set(payload) == {"source"}:
                payload = payload["source"]
        source,package=packages.unpack(kind,payload,old)
        packages.check_source(source, max_bytes=packages.source_limit(kind))
        unchanged=old==package and previous["source"]==source and previous["rev"]>0
        if previous["rev"]!=base:
            if not unchanged or previous["rev"]!=base+1:
                raise Busy("文稿版本已改变，请重新加载")
            binding = workspace.verify_saved(db, self, kind, previous)
            if token is not None:
                path, filekey, _ = workspace.expected(db, self, kind, base, token)
                if not binding or (path, filekey) != (binding["path"], binding["filekey"]):
                    raise local_edit_conflict.ChangedFile()
            return {"rev":previous["rev"], **({"workspace":binding} if binding else {})}
        rev=base if unchanged else base+1
        binding=workspace.sync(db,self,kind,base,rev,source,token)
        result={"rev":rev}
        if binding:result["workspace"]=binding
        if unchanged:return result
        db.execute("INSERT INTO manuscripts VALUES(?,?,?,?)",(self.chat,kind,base+1,source))
        record_author(db,self.chat,kind,base+1,*author)
        packages.store(db,self.chat,kind,base+1,package)
        round_log.source_saved(db,self,kind,base+1,source,package)
        if queue:
            db.execute("INSERT INTO manuscript_builds VALUES(?,?,?,?)",(self.chat,kind,base+1,json.dumps(round_log.pending(db,self))))
        return result

    def diff(self,kind,old,new):
        valid_kind(kind)
        with self.transaction() as db:
            return {"original":document(db,self.chat,kind,old),"modified":document(db,self.chat,kind,new),
                    "beforePackage":packages.lookup(db,self.chat,kind,old),"afterPackage":packages.lookup(db,self.chat,kind,new)}

    def resume(self,kind,rev):
        return self.compile(kind,rev,resume=True)

    def clean(self,kind,rev):
        if kind!="tex":raise DataError("从头重新编译仅适用于 LaTeX")
        return self.compile(kind,rev,clean=True)

    def preview_manuscript(self, kind, source):
        """Compile explicit text without updating the chat, its package or linked files."""
        from local_proposal_text import validation

        self.project.check(self.lease, "write")
        valid_kind(kind)
        if not isinstance(self.chat, str):
            raise DataError("会话标识无效")
        packages.check_source(source, max_bytes=packages.source_limit(kind))
        with self.project.transaction() as db:
            self.project.authorize(db, self.lease, "write")
            if self.chat != "":
                self.jobs._chat(db, self.lease, self.chat)
            issue = validation(db, self.chat, kind, source, None)
        output = {"ok": False, "error": issue} if issue else compile_snapshot(kind, source, None)
        self.project.check(self.lease, "write")
        result = {k: v for k, v in output.items() if k != "sync"}
        return dict(result, kind=kind, sourceSha256=sha256(source.encode("utf8")).hexdigest())

    def compile(self,kind,rev,resume=False,clean=False):
        valid_kind(kind)
        self.project.check(self.lease,"write")
        key=(self.project.key,self.chat,kind,rev)
        result=shared_build(key,lambda:self._build(kind,rev,resume,clean),exclusive=clean)
        self.project.check(self.lease,"write")
        return result

    def _build(self,kind,rev,resume,clean):
        with self.transaction(True) as db:
            if resume:
                row=db.execute("SELECT result FROM manuscript_builds WHERE chat=? AND kind=? AND rev=?",(self.chat,kind,rev)).fetchone()
                if not row:raise DataError("此版本没有待编译任务")
                saved=json.loads(row[0])
                if not saved.get("pending"):return {k:v for k,v in saved.items() if k!="sync"}|{"rev":rev}
                if latest(db,self.chat,kind)["rev"]!=rev:raise Busy("已有更新文稿版本")
            source=document(db,self.chat,kind,rev)
            package=packages.lookup(db,self.chat,kind,rev)
            token=round_log.build_started(db,self,kind,rev,source,package,clean,saved if resume else None)
            from local_proposal_text import validation
            issue=validation(db,self.chat,kind,source,package)
        output={"ok":False,"error":issue} if issue else compile_snapshot(kind,source,package,clean)
        with self.transaction(True) as db:
            round_log.build_finished(db,token,output)
            packages.store_build(db,(self.chat,kind,rev),output)
            if clean:record_clean(db,self.chat,rev,output)
        return {k:v for k,v in output.items() if k!="sync"}|{"rev":rev}

    def built(self,kind,rev):
        with self.transaction() as db:
            row=db.execute("SELECT result FROM manuscript_builds WHERE chat=? AND kind=? AND rev=?",(self.chat,kind,rev)).fetchone()
            if not row:
                document(db,self.chat,kind,rev)
                raise DataError(f"v{rev} 尚未编译")
            result=json.loads(row[0])
            if result.get("pending"):raise DataError(f"v{rev} 尚未编译")
            return result

    def view(self,kind,rev):
        valid_kind(kind)
        return {k:v for k,v in self.built(kind,rev).items() if k!="sync"}|{"rev":rev}

    def resource_audio(self,resource,items):
        from local_catalogue import audio_resource
        return self.audio(items,audio_resource(resource))

    def dataset(self):
        with self.transaction():pass
        import local_catalogue
        result=engine("dataset",{})|{"resource":local_catalogue.DATASET}
        if self.lease.role=="reader":
            self.project.check(self.lease)
        else:
            with self.transaction(True) as db:
                local_catalogue.save_dataset(db,self.chat,result)
        return result

    def diarize_audio(self,resource,items):
        if resource!="software:faster-whisper":raise DataError("此资源不支持说话人分离")
        return self.audio(items,resource,"diarize")

    def audio(self,items,resource=None,method="audio"):
        self.project.check(self.lease,"write")
        if not isinstance(items,list) or not 1<=len(items)<=16:raise DataError("请选择一至十六个 WAV 文件")
        clips=[member(self.project,self.lease,self.secret,item,(".wav",),64<<20) for item in items]
        hashes=[sha256(clip).hexdigest() for clip in clips]
        names=[item["path"] for item in items]
        key=[names,hashes] if resource is None else [resource,names,hashes]
        if method=="diarize":
            diar_img = DIARIZATION if DIARIZATION != _DEFAULT_DIARIZATION else role_image("diarization")
            key=[diar_img,method,key]
        identity=sha256(json.dumps(key,ensure_ascii=True).encode()).hexdigest()
        with self.transaction() as db:
            cached=db.execute("SELECT output FROM speech_batches WHERE chat=? AND id=?",(self.chat,identity)).fetchone()
        if cached:return json.loads(cached[0])
        output=engine(method,{"clips":[b64(clip) for clip in clips]})
        output=output|dict(id=identity,paths=names,hashes=hashes)
        if resource is not None:output["resource"]=resource
        with self.transaction(True) as db:
            db.execute("INSERT OR IGNORE INTO speech_batches VALUES(?,?,?)",(self.chat,identity,json.dumps(output)))
        return output

    def sync(self,rev,point):
        file=None
        if isinstance(point,dict):
            file,point=point.get("file"),point.get("line")
            packages.path_parts(file)
        if not valid_point(point):raise DataError("SyncTeX 位置无效")
        result=self.built("tex",rev)
        if not result["ok"]:raise DataError("该版本尚无可定位的 PDF")
        with self.transaction() as db:
            source=document(db,self.chat,"tex",rev)
            package=packages.lookup(db,self.chat,"tex",rev)
        if file and file not in ({package["entry"],*package["files"]} if package else {"main.tex"}):
            raise DataError("没有该版本的源文件")
        position=engine("sync",dict(pdf=result["pdf"],sync=result["sync"],source=source,package=package,file=file,point=point))
        self.project.check(self.lease)
        return position

    def import_source(self,item,kind):
        if kind in ("bib","tex","typ"):
            data=member(self.project,self.lease,self.secret,item,("."+kind,),packages.MAX_TEXT_ELASTIC)
            with self.transaction() as db:
                old=bibtex.latest(db) if kind=="bib" else latest(db,self.chat,kind)
                value=workspace.observe(db,self,kind,old,selected=item["path"])
            if value["workspace"]["sha"]!=sha256(data).hexdigest(): raise local_edit_conflict.ChangedFile()
            return {"source":data.decode("utf-8-sig"),"workspace":value["workspace"],"rev":old["rev"]}
        if kind in ("tex-member","typ-member"):
            format_name=kind.removesuffix("-member")
            text_types=packages.TEXT[format_name]
            data=member(self.project,self.lease,self.secret,item,text_types+packages.ASSETS[format_name],packages.MAX_BYTES)
            path=item["path"]
            value=data.decode("utf-8-sig") if path.lower().endswith(text_types) else b64(data)
            packages.content_size(path,value,format_name,max_text_bytes=packages.MAX_TEXT_ELASTIC)
            return {"path":path,"value":value}
        valid_kind(kind)
        data=member(self.project,self.lease,self.secret,item,("."+kind,),packages.MAX_TEXT_ELASTIC)
        return {"source":data.decode("utf-8-sig")}


def valid_point(point):
    if type(point)==int:return 1<=point<=65536
    if not isinstance(point,list) or len(point)!=3:return False
    return type(point[0])==int and point[0]>=1 and all(type(n) in (int,float) and math.isfinite(n) and 0<=n<=20000 for n in point[1:])
