"""Paired observations, descriptive sample SD and unweighted ordinary least squares."""
from collections import defaultdict
from decimal import Decimal,InvalidOperation,localcontext
from html import escape
from .plot_data import DataError,MAX_ROWS

METHOD="sciauto-paired-v2"


def number(raw):
    try:value=Decimal(str(raw))
    except InvalidOperation:raise DataError("所选字段含缺失或非数值")
    if not value.is_finite() or value and abs(value.adjusted())>60:raise DataError("所选值缺失、非有限或超出数值范围")
    return value


def show(n):
    if not n: return "0"
    text = format(n, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def valid_label(value):
    return isinstance(value,str) and len(value)<=120 and (not value or value.isprintable())


def options(spec):
    keys={"x","y","xUnit","yUnit","method"}
    if not isinstance(spec,dict) or set(spec)!=keys:raise DataError("绘图设置无效")
    if not all(map(valid_label,spec.values())):
        raise DataError("字段名或单位无效")
    if spec["method"] not in ("ols","mean-sd") or not spec["x"] or not spec["y"] or spec["x"]==spec["y"]:
        raise DataError("请选择两个不同的数值字段和绘图方法")
    return spec


def pairs(rows):
    if not 2<=len(rows)<=MAX_ROWS:raise DataError("绘图需要 2 至 256 行观测")
    for i,(x,y) in enumerate(rows,1):
        try:yield number(x),number(y)
        except DataError as error:raise DataError(f"第 {i} 行：{error}。请核对数据，未删除任何行。") from error


def regression(data):
    if len(data)<3:raise DataError("线性回归至少需要 3 行观测")
    xs,ys=zip(*data)
    mx,my=sum(xs)/len(xs),sum(ys)/len(ys)
    sxx=sum((x-mx)**2 for x in xs)
    if not sxx:raise DataError("X 字段须有至少两个不同值")
    slope=sum((x-mx)*(y-my) for x,y in data)/sxx
    offset=my-slope*mx
    sse=sum((y-(offset+slope*x))**2 for x,y in data)
    syy=sum((y-my)**2 for y in ys)
    stats=dict(n=len(data),slope=show(slope),intercept=show(offset),sse=show(sse),
               r2=show(1-sse/syy) if syy else None)
    line=[(x,offset+slope*x) for x in (min(xs),max(xs))]
    return stats,data,line,[]


def means(data):
    groups=defaultdict(list)
    for x,y in data:groups[x].append(y)
    stats=[];dots=[];bars=[]
    for x,ys in sorted(groups.items()):
        if len(ys)<2:raise DataError("每组至少需要 2 个观测值才能计算样本标准差")
        mean=sum(ys)/len(ys)
        sd=(sum((y-mean)**2 for y in ys)/(len(ys)-1)).sqrt()
        stats.append(dict(x=show(x),mean=show(mean),sd=show(sd),n=len(ys)))
        dots.append((x,mean))
        bars.append(((x,mean-sd),(x,mean+sd)))
    return dict(n=len(data),groups=stats),dots,[],bars


def scale(values,first,last):
    low,high=min(values),max(values)
    if high==low:return lambda n:(first+last)/2
    return lambda n:first+(last-first)*float((n-low)/(high-low))


def render(spec,dots,line,bars):
    all_points=dots+line+[p for bar in bars for p in bar]
    xs,ys=zip(*all_points)
    px,py=scale(xs,78,560),scale(ys,210,48)
    def label(axis):
        unit=spec[axis+"Unit"]
        return escape(spec[axis]+(f" ({unit})" if unit else ""))
    def segment(a,b,color):
        return f'<line x1="{px(a[0]):.3f}" y1="{py(a[1]):.3f}" x2="{px(b[0]):.3f}" y2="{py(b[1]):.3f}" stroke="{color}" stroke-width="2"/>'
    parts=['<svg xmlns="http://www.w3.org/2000/svg" width="640" height="280" viewBox="0 0 640 280">',
           f'<text id="y-axis-label" x="76" y="25">{label("y")}</text><text id="x-axis-label" x="300" y="264">{label("x")}</text>',
           '<path d="M68 40V222H575" fill="none" stroke="#64748b"/>']
    for x in sorted({min(xs),max(xs)}):
        parts.append(f'<text x="{px(x):.3f}" y="243" text-anchor="middle" font-size="12">{show(x)}</text>')
    for y in sorted({min(ys),max(ys)}):
        parts.append(f'<text x="62" y="{py(y):.3f}" text-anchor="end" font-size="12">{show(y)}</text>')
    for start,end in bars:parts.append(segment(start,end,"#596b80"))
    if line:parts.append(segment(*line,"#b75937"))
    for x,y in dots:
        parts.append(f'<circle cx="{px(x):.3f}" cy="{py(y):.3f}" r="4" fill="#2563a5"><title>{show(x)}, {show(y)}</title></circle>')
    return "".join(parts)+"</svg>"


def calculate(rows,spec):
    with localcontext() as ctx:
        ctx.prec=64
        data=list(pairs(rows))
        stats,dots,line,bars=(regression if spec["method"]=="ols" else means)(data)
        return stats,render(spec,dots,line,bars)
