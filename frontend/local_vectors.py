"""Editable, passive SVG documents stored inside an authorized project."""

import os
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET
from html import escape
from uuid import uuid4
from workbench.project import Busy
from workbench import figure_store

ET.register_namespace("", "http://www.w3.org/2000/svg")

SVG="http://www.w3.org/2000/svg"
TAGS=set("svg g rect circle ellipse line polyline polygon path text tspan title desc defs linearGradient radialGradient stop".split())
ATTRS=set("""id x y x1 y1 x2 y2 cx cy r rx ry width height viewBox preserveAspectRatio version
d points transform fill stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray stroke-opacity fill-opacity
opacity font-family font-size font-style font-weight text-anchor dominant-baseline dx dy offset stop-color stop-opacity
gradientUnits gradientTransform spreadMethod fx fy fill-rule clip-rule vector-effect letter-spacing""".split())


LOCAL_MARKER=re.compile(r"url\(#[A-Za-z_][\w.-]*\)")
LOCAL_FRAGMENT=re.compile(r"#[A-Za-z_][\w.-]*")
XLINK_HREF="{http://www.w3.org/1999/xlink}href"
TEXT_SPACE="{http://www.w3.org/XML/1998/namespace}space"
ATTRS.update("markerWidth markerHeight refX refY orient markerUnits text-decoration data-sciauto-arrow stroke-miterlimit".split())
TAGS.add("marker")
STORED_PASSIVE_TAGS=TAGS|{"clipPath","use","symbol"}


def valid_marker(value):
    if value!="none" and not LOCAL_MARKER.fullmatch(value):
        raise ValueError("箭头必须引用文档内的标记")


def valid_attr(name,value):
    if name in ("marker-start","marker-mid","marker-end"):
        valid_marker(value)
        return
    if name==TEXT_SPACE and value in ("preserve","default"):
        return
    if name not in ATTRS or len(value)>1048576:
        raise ValueError("不支持此 SVG 属性")
    if name in ("fill","stroke","stop-color") and not re.fullmatch(
            r"(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]+|rgba?\([0-9., %]+\)|url\(#[A-Za-z_][\w.-]*\))",value):
        raise ValueError("颜色或局部引用无效")


def valid_svg(svg):
    if not isinstance(svg,str) or len(svg.encode("utf8"))>16*1024*1024 or re.search(r"<!|<\?",svg):
        raise ValueError("无效或过大的 SVG 文档")
    try:
        root=ET.fromstring(svg)
    except ET.ParseError as error:
        raise ValueError("SVG 语法错误") from error
    if root.tag!="{"+SVG+"}svg":
        raise ValueError("缺少 SVG 根元素")
    for count,node in enumerate(root.iter(),1):
        if count>200000:
            raise ValueError("仅支持静态 SVG 图形")
        valid_node(node)
    return svg


def valid_node(node):
    namespace,separator,name=node.tag.partition("}")
    if namespace!="{"+SVG or not separator or name not in TAGS:
        raise ValueError("仅支持静态 SVG 图形")
    for key,value in node.attrib.items():
        valid_attr(key,value)


def diagram(prompt):
    if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=2048:
        raise ValueError("请输入 1 至 2048 字的绘图内容")
    labels=[part.strip() for part in re.split(r"\s*(?:→|->|\n)\s*",prompt.strip()) if part.strip()]
    if not 1<=len(labels)<=24 or max(map(len,labels))>160:
        raise ValueError("最多支持 24 个节点，每个节点最多 160 字")
    height=90*len(labels)+24
    parts=[f'<svg xmlns="{SVG}" width="600" height="{height}" viewBox="0 0 600 {height}">']
    for i,label in enumerate(labels):
        y=20+90*i
        if i:
            parts.append(f'<path d="M300 {y-32} V{y-2} m-6 -7 6 7 6 -7" fill="none" stroke="#61748b" stroke-width="2"/>')
        parts.extend([f'<rect x="20" y="{y}" width="560" height="58" rx="12" fill="#e8f1fa" stroke="#527292"/>',
                      f'<text x="300" y="{y+35}" text-anchor="middle" font-family="sans-serif" font-size="18" fill="#18344d">{escape(label)}</text>'])
    return valid_svg("".join(parts)+"</svg>")


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch("[a-f0-9]{32}",value):
        raise ValueError("图形标识无效")


def exists(db):
    from workbench import turns
    return turns.exists(db, "vector_images")


def row(db,key):
    found=db.execute("SELECT * FROM vector_images WHERE id=?",(key,)).fetchone() if exists(db) else None
    if found is None:raise KeyError(key)
    return dict(found)


def listing(project,lease):
    with project.transaction() as db:
        project.authorize(db,lease)
        items=[dict(item) for item in db.execute("SELECT id,prompt,version FROM vector_images ORDER BY rowid DESC")] if exists(db) else []
        return {"items":items,"canWrite":lease.role!="reader"}


def figure_metadata(db,key,project_id):
    from workbench.turns import exists as has_table
    if not has_table(db,"data_figures"):return {}
    found=db.execute("SELECT chat,recipe FROM data_figures WHERE id=?",(key,)).fetchone()
    if not found:return {}
    import json
    field="codeChat" if json.loads(found["recipe"]).get("layout") else "scienceChat"
    return {field:found["chat"],"codeProject":project_id}


def read(project,lease,key):
    identifier(key)
    with project.transaction() as db:
        project.authorize(db,lease)
        item=row(db,key)
        item["svg"]=normalize_stored_svg(item["svg"])
        return item|figure_metadata(db,key,project.id)


_STYLE_PROP_MAP = {
    "fill": "fill",
    "stroke": "stroke",
    "stroke-width": "stroke-width",
    "stroke-dasharray": "stroke-dasharray",
    "stroke-linecap": "stroke-linecap",
    "stroke-linejoin": "stroke-linejoin",
    "stroke-miterlimit": "stroke-miterlimit",
    "opacity": "opacity",
    "fill-opacity": "fill-opacity",
    "stroke-opacity": "stroke-opacity",
    "font-size": "font-size",
    "font-family": "font-family",
    "font-weight": "font-weight",
    "font-style": "font-style",
    "text-anchor": "text-anchor",
    "dominant-baseline": "dominant-baseline",
    "clip-path": "clip-path",
}


def _sanitize_svg_node(node, *, permissive=False):
    namespace, separator, raw_tag = node.tag.partition("}")
    if not permissive:
        if namespace != "{" + SVG or not separator:
            raise ValueError("仅支持静态 SVG 图形")
        if raw_tag in ("metadata", "style"):
            return None
        if raw_tag not in STORED_PASSIVE_TAGS:
            raise ValueError("仅支持静态 SVG 图形")
    else:
        raw_tag = node.tag.split("}", 1)[-1]
        if raw_tag not in TAGS:
            return None
    clean_el = ET.Element(f"{{{SVG}}}{raw_tag}")
    if node.text:
        clean_el.text = node.text
    if node.tail:
        clean_el.tail = node.tail
    merged_attrs = {}
    for k, v in node.attrib.items():
        local_k = k.split("}", 1)[-1]
        if local_k.lower().startswith("on"):
            if permissive:
                continue
            raise ValueError("禁止事件属性")
        if not permissive and k in ("href", XLINK_HREF):
            if not LOCAL_FRAGMENT.fullmatch(v.strip()):
                raise ValueError("仅支持文档内局部引用")
            merged_attrs["href"] = v.strip()
        elif k in ("xml:space", TEXT_SPACE):
            merged_attrs[TEXT_SPACE] = v
        elif not permissive and "{" in k:
            continue
        else:
            merged_attrs[local_k if permissive else k] = v
    inline_style = merged_attrs.pop("style", "")
    if inline_style:
        if not permissive:
            if re.search(r"javascript:|expression\s*\(", inline_style, flags=re.I):
                raise ValueError("不安全的内联样式")
            for url_match in re.finditer(r"url\([^)]*\)", inline_style, flags=re.I):
                if not LOCAL_MARKER.fullmatch(url_match.group(0).strip()):
                    raise ValueError("颜色或局部引用无效")
        for decl in inline_style.split(";"):
            sk, sep, sv = decl.partition(":")
            prop = _STYLE_PROP_MAP.get(sk.strip().lower())
            if sep and prop and prop not in merged_attrs:
                merged_attrs[prop] = sv.strip()
    for k, v in merged_attrs.items():
        if not permissive and k == "href":
            clean_el.set("href", v)
        elif not permissive and k == "clip-path":
            valid_marker(v)
            clean_el.set("clip-path", v)
        else:
            try:
                valid_attr(k, v)
                clean_el.set(k, v)
            except ValueError:
                if not permissive:
                    raise
    for child in list(node):
        cleaned_child = _sanitize_svg_node(child, permissive=permissive)
        if cleaned_child is not None:
            clean_el.append(cleaned_child)
    return clean_el


def _normalize_stored_node(node):
    return _sanitize_svg_node(node, permissive=False)


def _clean_svg_tree(node):
    return _sanitize_svg_node(node, permissive=True)


def normalize_stored_svg(svg):
    try:
        return valid_svg(svg)
    except ValueError:
        pass
    if not isinstance(svg, str) or len(svg.encode("utf-8")) > 16 * 1024 * 1024:
        raise ValueError("无效或过大的 SVG 文档")
    if "<!ENTITY" in svg.upper():
        raise ValueError("包含不安全的 XML 实体声明")
    cleaned = re.sub(r"<\?xml[^>]*\?>|<!DOCTYPE\s+svg[^>]*>|<!--[\s\S]*?-->", "", svg, flags=re.I).strip()
    if "<!" in cleaned or "<?" in cleaned:
        raise ValueError("包含不安全的 XML 指令")
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as error:
        raise ValueError("SVG 语法错误") from error
    if root.tag != "{" + SVG + "}svg":
        raise ValueError("缺少 SVG 根元素")
    if sum(1 for _ in root.iter()) > 200000:
        raise ValueError("SVG 节点数量超出上限")
    norm_root = _normalize_stored_node(root)
    if norm_root is None:
        raise ValueError("缺少有效 SVG 根元素")
    return ET.tostring(norm_root, encoding="unicode")

_SVG_SYSTEM_PROMPT = """You are a scientific illustration designer for SCIAuto.
Output ONLY one self-contained static <svg xmlns="http://www.w3.org/2000/svg" width="760" height="480" viewBox="0 0 760 480">...</svg> document, with no markdown prose.
Requirements:
- Use ONLY passive elements: svg, g, rect, circle, ellipse, line, polyline, polygon, path, text, tspan, defs, marker, linearGradient, radialGradient, stop, title, desc.
- Use inline attributes (fill, stroke, stroke-width, rx, font-size, font-family="sans-serif", text-anchor, marker-end="url(#arrow)") and NEVER <style>, <script>, <foreignObject>, or <image>.
- Design a crisp, publication-grade scientific diagram with harmonious colors, clear Chinese/English typography, well-spaced boxes, and directional connectors."""


def sanitize_llm_svg(raw_text):
    if not isinstance(raw_text, str):
        raise ValueError("模型未返回 SVG 文本")
    match = re.search(r"<svg\b[\s\S]*?</svg>", raw_text, flags=re.I)
    if not match:
        raise ValueError("模型输出中未找到完整的 <svg> 标签")
    snippet = match.group(0)
    snippet = re.sub(r"<!DOCTYPE[^>]*>|<\?xml[^>]*\?>", "", snippet, flags=re.I).strip()
    if "<!" in snippet or "<?" in snippet:
        raise ValueError("包含不安全的 XML 指令")
    root = ET.fromstring(snippet)
    cleaned_root = _clean_svg_tree(root)
    if cleaned_root is None or cleaned_root.tag != f"{{{SVG}}}svg":
        raise ValueError("净化后缺少有效 SVG 根节点")
    if "viewBox" not in cleaned_root.attrib:
        w = cleaned_root.attrib.get("width", "760")
        h = cleaned_root.attrib.get("height", "480")
        cleaned_root.set("viewBox", f"0 0 {re.sub(r'[^0-9.]', '', w) or '760'} {re.sub(r'[^0-9.]', '', h) or '480'}")
    cleaned_root.attrib.setdefault("width", "760")
    cleaned_root.attrib.setdefault("height", "480")
    serialized = ET.tostring(cleaned_root, encoding="unicode")
    return valid_svg(serialized)


def request_llm_svg(prompt, manager, endpoint=None):
    from sciauto.messages import Round
    from workbench import wire
    from workbench.models import is_paid_relay_model, message_body, process_key, recommend_model
    catalogue = manager.catalogue(endpoint)
    safe_items = tuple(m for m in catalogue.items if not is_paid_relay_model(m.id, m.display_name))
    if not safe_items:
        raise ValueError("当前仅存在第三方计费中转模型，后台矢量图生成已禁止自动调用")
    rec_id = recommend_model(catalogue)
    model = next((m for m in safe_items if m.id == rec_id), safe_items[0])
    body = message_body(model, [{"role": "user", "content": f"请为以下科研主题绘制结构清晰的 SVG 矢量示意图：\n{prompt}"}], _SVG_SYSTEM_PROMPT)
    body.pop("thinking", None)
    body.pop("output_config", None)
    body["max_tokens"] = 4096
    with manager.connect(catalogue.endpoint) as owner:
        if process_key(owner) != catalogue.process:
            raise ValueError("模型服务进程已变更")
        reason, blocks = wire.streaming(owner, body, model, lambda send: send(), Round(), lambda i, p: None, lambda: None)
    if reason != "end_turn":
        raise ValueError("矢量图模型生成未完成")
    return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def _should_use_llm(project, manager, endpoint):
    if manager is None or os.environ.get("SCIAUTO_DISABLE_LLM_VECTORS") == "1":
        return False
    if os.environ.get("SCIAUTO_LLM_VECTORS_IN_TEMP") == "1" or endpoint is not None:
        return True
    try:
        temp_root = Path(tempfile.gettempdir()).resolve()
        proj_path = Path(project.path).resolve()
        if proj_path == temp_root or temp_root in proj_path.parents:
            return False
    except Exception:
        return False
    return True


def create(project,lease,key,prompt,*,manager=None,endpoint=None):
    identifier(key)
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 2048:
        raise ValueError("请输入 1 至 2048 字的绘图内容")
    with project.transaction() as db:
        project.authorize(db, lease, "write")
        if exists(db):
            prior = db.execute("SELECT * FROM vector_images WHERE id=?", (key,)).fetchone()
            if prior is not None:
                if prior["prompt"] != prompt:
                    raise ValueError("绘图意图已用于其他内容")
                valid_svg(prior["svg"])
                return dict(prior)
    svg = None
    if _should_use_llm(project, manager, endpoint):
        try:
            svg = sanitize_llm_svg(request_llm_svg(prompt, manager, endpoint))
        except Exception:
            svg = None
    if svg is None:
        try:
            svg = diagram(prompt)
        except ValueError:
            # Long natural-language prompt fallback: split into clean structured cards
            clauses = [c.strip() for c in re.split(r"[；;。！!\n→]+", prompt.strip()) if c.strip()][:12]
            short_prompt = " -> ".join(c[:80] for c in (clauses or [prompt.strip()[:80]]))
            svg = diagram(short_prompt)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        figure_store.insert(db,key,prompt,svg,reuse=True)
        item=row(db,key)
        if item["prompt"]!=prompt:raise ValueError("绘图意图已用于其他内容")
        valid_svg(item["svg"])
        return item


def save(project,lease,key,version,svg):
    identifier(key)
    identifier(version)
    valid_svg(svg)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        prior=row(db,key)
        if prior["version"]!=version:raise Busy("图形已更改，请重新打开")
        from workbench.turns import exists as has_table
        if has_table(db,"panel_programs") and db.execute("SELECT 1 FROM panel_programs WHERE image=?",(key,)).fetchone():
            raise Busy("请在图件编辑器通过批注重绘并保存代码版本")
        from local_data_figures import remember_edit
        version=uuid4().hex
        remember_edit(db,key,version,svg)
        db.execute("UPDATE vector_images SET svg=?,version=? WHERE id=?",(svg,version,key))
        return row(db,key)
