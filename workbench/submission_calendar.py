"""Submission scheduling on a single project calendar with explicit capacity and source records."""
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlsplit
from html.parser import HTMLParser
import hashlib
import re
from graphlib import TopologicalSorter
import math
from zoneinfo import ZoneInfo

from .study_records import located_source


class CanonicalLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls=set()
    def handle_starttag(self, tag, attrs):
        fields=dict(attrs)
        if tag=="link" and "canonical" in (fields.get("rel") or "").lower().split():
            self.urls.add(fields.get("href"))


def archived_origin(root, located):
    from . import manuscript_io
    raw=manuscript_io.preview(root,located["path"],"deadline-archive")[2]
    if hashlib.sha256(raw).hexdigest()!=located["sha256"]:return False
    text=raw.decode("utf-8-sig")
    parser=CanonicalLinks()
    parser.feed(text)
    # WARC and browser single-file snapshots carry their original URL in the archive headers.
    headers=text.split("\n\n",1)[0][:16384]
    urls=set(re.findall(r"(?im)^(?:WARC-Target-URI|Snapshot-Content-Location):[ \t]*(https://[^\s<>]+)[ \t]*\r?$",headers))
    return located["url"] in (urls|parser.urls)


def calendar_zone(name):
    if name in ("AoE","UTC-12"):
        return timezone(timedelta(hours=-12))
    return ZoneInfo(name)


def instant(value,zone):
    raw=str(value)
    if len(raw)==10:
        return datetime.combine(date.fromisoformat(raw),time(23,59,59),zone)
    parsed=datetime.fromisoformat(raw)
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def number(raw,label):
    if isinstance(raw,bool):
        raise ValueError(label)
    val=float(raw)
    if not math.isfinite(val) or val<0:
        raise ValueError(label)
    return val


def plan(*,deadline,gpu_hours=24,team_size=1,current_stage="experiments",tasks=(),timezone_name="AoE",
         capacity=None,feedback_days=None,buffer_days=None,alternatives=(),deadline_source=None,as_of=None,root=None):
    zone=calendar_zone(timezone_name)
    utc=timezone.utc
    due=instant(deadline,zone)
    start=(instant(as_of,zone) if as_of else datetime.now(zone)).astimezone(utc)
    available=(due.astimezone(utc)-start).total_seconds()/86400
    assumptions=[]
    caps=dict(capacity or {})
    if "default" not in caps:
        caps["default"]=16
        assumptions.append("未指定的日容量按旧案例的 16 小时估算")
    caps={k:number(v,"容量无效") for k,v in caps.items()}
    if any(not 0<c<=24 for c in caps.values()) or int(team_size)<1: raise ValueError("无效的日容量或人数")
    gpu=number(gpu_hours,"GPU 时数无效")
    phases=["experiments","analysis","writing","review","submission"]
    if current_stage not in phases:raise ValueError("未知投稿阶段")
    if not tasks:
        assumptions.append("缺少自定义任务，按现阶段与团队人数估算默认工作量")
        factor=math.sqrt(team_size)
        days=[gpu/caps["default"],3/factor,5/factor,2/factor,0]
        tasks=[dict(id=k,hours=days[i]*caps["default"],depends_on=[phases[i-1]] if i>phases.index(current_stage) else [])
               for i,k in enumerate(phases) if i>=phases.index(current_stage)]
    nodes={t["id"]:t for t in tasks}
    if len(nodes)!=len(tasks) or not all(isinstance(k,str) and k.strip() for k in nodes):raise ValueError("重复或空的排期任务 ID")
    edges={k:list(v.get("depends_on",v.get("after",[]))) for k,v in nodes.items()}
    if any(p not in nodes for row in edges.values() for p in row):raise ValueError("排期存在未知前置任务")
    try: order=list(TopologicalSorter(edges).static_order())
    except ValueError as e:raise ValueError("投稿任务依赖图存在环") from e
    ends,chain,last,duration={},{},{},{}
    for k in order:
        task=nodes[k];res=task.get("resource") or "default"
        if res not in caps:raise ValueError("资源缺少容量 "+res)
        if res in last and last[res] not in edges[k]:edges[k].append(last[res])
        parent=max(edges[k],key=ends.get,default=None)
        duration[k]=number(task["hours"],"任务工时无效")/caps[res]
        ends[k]=ends.get(parent,0)+duration[k]
        chain[k]=chain.get(parent,[])+[k]
        last[res]=k
    final=max(order,key=ends.get)
    wait=number(feedback_days or 0,"反馈时间无效")
    if feedback_days is None:assumptions.append("未提供额外反馈等待时间")
    if buffer_days is None:assumptions.append("缓冲按旧案例的 15% 估算，至少三天")
    buffer=number(buffer_days,"缓冲无效") if buffer_days is not None else max(3,math.ceil(max(0,available)*0.15))
    needed=ends[final]+wait+buffer
    def date_at(day):return (start+timedelta(days=day)).astimezone(zone).isoformat(timespec="seconds")
    latest=dict.fromkeys(order,available-wait-buffer)
    for k in reversed(order):
        for p in edges[k]:latest[p]=min(latest[p],latest[k]-duration[k])
    milestones=[dict(phase=k,targetDate=date_at(ends[k]),latestStart=date_at(latest[k]-duration[k])) for k in order]
    earliest=date_at(needed)
    def venue(tier,label,when,source):
        occ=instant(when,zone) if when else None
        located=located_source(root,source) if root else None
        proven=False
        if occ and located:
            try:
                url=urlsplit(str(located.get("url","")))
                checked=datetime.fromisoformat(str(located["checkedAt"]))
                named=located.get("venue")
                quote=located["quote"]
                proven=bool(url.scheme=="https" and url.hostname and checked.tzinfo and checked<=datetime.now(utc)
                            and named and named==label and named in quote and timezone_name==located.get("timezone")
                            and timezone_name in quote and str(when) in quote and archived_origin(root,located))
            except (ValueError,KeyError,OSError):pass
        return dict(tier=tier,label=label,source=source,officialDeadline=occ.isoformat() if proven else None,
                    targetDeadline=occ.isoformat() if occ else None,status="sourced" if proven else "hypothetical",
                    feasible=(occ.astimezone(utc)-start).total_seconds()/86400>=needed if occ else None)
    portfolio=[venue("reach",(deadline_source or {}).get("venue") or "目标窗口",deadline,deadline_source)]
    for v in alternatives:portfolio.append(venue(v["tier"],v.get("venue",v["tier"]),v.get("date"),v.get("source")))
    if not alternatives:portfolio.extend(venue(t,"待补充备选",None,None) for t in ("match","safety"))
    return dict(ok=True,deadline=due.date().isoformat(),deadlineUtc=due.astimezone(utc).isoformat(),currentStage=current_stage,
        feasible=available>=needed,estimatedComputeDays=math.ceil(gpu/caps["default"]),availableDays=math.floor(available),
        requiredDays=math.ceil(needed),bufferDays=buffer,earliestSubmission=earliest,milestones=milestones,
        threeClocks=dict(timezoneStandard=timezone_name,experimentClockDays=math.ceil(gpu/caps["default"]),
            writingClockDays=sum(duration[k] for k in order if k in ("analysis","writing")),reviewBufferDays=wait+buffer),
        criticalPath=dict(criticalPath=chain[final],criticalPathHours=sum(float(nodes[k]["hours"]) for k in chain[final]),
                          criticalPathDays=math.ceil(ends[final]),taskCount=len(order)),
        dependencyGraph=[dict(id=k,after=v) for k,v in edges.items()],tierPortfolio=portfolio,assumptions=assumptions,
        writingOrder=["Method","Experiments","Related Work","Introduction","Abstract"],contingencyAdvice="按关键路径重新分配容量并核实备选窗口。")
