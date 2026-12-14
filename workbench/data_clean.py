"""Versioned single-column cleaning over typed rows with stable source observation IDs."""
import math


def validate_reason(reason):
    if not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 500:
        raise ValueError("请填写 1 至 500 字的清洗理由")
    return reason.strip()


def declared(rules,value):
    return value is not None and any(low <= value <= high for low,high in rules)


def valid_type(field,value):
    if field["storage"]=="string":
        return isinstance(value,str)
    return type(value) in (int,float) and math.isfinite(value)


def field_spec(fields,rule):
    field=next(((i,f) for i,f in enumerate(fields,1) if f["name"]==rule["field"]),None)
    if not field:
        raise ValueError("清洗字段不在源数据中")
    return field


def replacement(field,value):
    if not valid_type(field,value) or declared(field["missing"],value):
        raise ValueError("插补值须与字段类型一致且为有效观测值")
    return value


def predicate(field,rule):
    if "code" not in rule:
        return lambda value:declared(field["missing"],value)
    code=rule["code"]
    if not valid_type(field,code):
        raise ValueError("指定缺失码与字段类型不符")
    return lambda value:value==code


def change_cells(rows,column,chosen,action,value):
    result,changed=[],[]
    for row in rows:
        original=row[column]
        if chosen(original):
            changed.append(row[0])
            if action=="exclude":
                continue
            row=[*row]
            row[column]=value
        result.append(row)
    return result,changed


def transform(fields,rows,rule):
    validate_reason(rule["reason"])
    index,field=field_spec(fields,rule)
    action=rule["action"]
    if action not in ("recode","exclude","impute"):
        raise ValueError("请选择有效的清洗操作")
    matches=predicate(field,rule)
    if action=="recode":
        return change_cells(rows,index,matches,action,None)
    value=replacement(field,rule["value"]) if action=="impute" else None
    if action=="impute" and matches(value):
        raise ValueError("插补值不能是指定缺失码")
    return change_cells(rows,index,lambda v:v is None or matches(v),action,value)


def differences(before,after):
    old={r[0]:r for r in before}
    new={r[0]:r for r in after}
    return sorted(i for i in old.keys()|new.keys() if old.get(i)!=new.get(i))
