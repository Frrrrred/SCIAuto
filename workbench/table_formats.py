"""Format numeric previews without feeding display rounding back into the source value."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re

FIXED = re.compile(r'(?P<lead>[^0#?]*)(?P<integer>[#0,]+)(?:\.(?P<frac>[0#]+))?(?:[Ee](?P<sign>[+-])(?P<exponent>0+))?(?P<trail>[^0#?]*)$')


def date_format(code):
    stripped=re.sub(r'"[^"]*"|\\.', "", code)
    return bool(re.search(r"\[(?:h+|m+|s+)\]|am/pm|(?<![A-Za-z])[ymdhs]+(?![A-Za-z])", stripped, re.I))


def decimal_text(raw, code):
    """Return display text and the rounded value in source units for supported numeric codes."""
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted())>308:
        return None
    if code in ("General","@"):
        text=format(value,"f")
        return (text.rstrip("0").rstrip(".") if "." in text else text),value
    parts=re.split(r';(?=(?:[^"]*"[^"]*")*[^"]*$)',code)
    section=parts[1] if value<0 and len(parts)>1 else parts[2] if not value and len(parts)>2 else parts[0]
    if not section:return "",None
    # Colours affect styling only. Conditions, locale overrides and elapsed times are separate formats.
    section=re.sub(r'\[(?:Black|Blue|Cyan|Green|Magenta|Red|White|Yellow|Color\d+)\]',"",section,flags=re.I)
    controls=re.sub(r'"[^"]*"|\\.', "", section)
    if any(c in controls for c in "[]_*?/"):return None
    m=FIXED.fullmatch(section)
    if not m:return None
    def literal(s):
        stripped=re.sub(r'"[^"]*"|\\.',"",s)
        if re.search(r'[^ %$€£¥()+\-]',stripped):raise ValueError
        return re.sub(r'"([^"]*)"|\\(.)',lambda v:v[1] if v[1] is not None else v[2],s)
    try:
        prefix=literal(m["lead"]);suffix=literal(m["trail"])
    except ValueError:
        return None
    integer=m["integer"]
    if integer.endswith(",") or integer.count(",")>1:return None
    pct="%" in re.sub(r'"[^"]*"|\\.',"",section)
    frac=m["frac"] or ""
    if len(frac)>30:return None
    with localcontext() as ctx:
        ctx.prec=max(50,len(value.as_tuple().digits)+abs(value.adjusted())+len(frac)+8)
        x=abs(value)*(100 if pct else 1)
        integer_slots=len(integer.replace(",",""))
        if m["exponent"] and integer_slots>1 and "#" not in integer:return None
        step=integer_slots if m["exponent"] else 1
        exp=(x.adjusted()//step)*step if x and m["exponent"] else 0
        n=x.scaleb(-exp).quantize(Decimal(1).scaleb(-len(frac)),rounding=ROUND_HALF_UP)
        if m["exponent"] and n>=10**step:n=n.scaleb(-step);exp+=step
        whole,_,dec=f"{n:f}".partition(".")
        whole=whole.zfill(integer.count("0"))
        if "," in integer:whole=f"{int(whole):,}"
        optional=len(frac)-len(frac.rstrip("#"))
        for _ in range(optional):
            if dec.endswith("0"):dec=dec[:-1]
        if whole=="0" and "0" not in integer:whole=""
        out=whole+("."+dec if dec else "")
        if m["exponent"]:
            out+="E"+("-" if exp<0 else "+" if m["sign"]=="+" else "")+str(abs(exp)).zfill(len(m["exponent"]))
        rounded=n.scaleb(exp)/(100 if pct else 1)
        sign="-" if value<0 and len(parts)==1 else ""
        return sign+prefix+out+suffix, -rounded if value<0 else rounded


def display(raw, code):
    return display_result(decimal_text(raw, code), code)


def display_result(result, code):
    return {"displayedAs":result[0] if result is not None else None,
            "displayStatus":"unsupported-format" if result is None else "general-preview" if code=="General" else "formatted"}


def column_name(index):
    text=""
    while index:
        index,rem=divmod(index-1,26);text=chr(65+rem)+text
    return text
