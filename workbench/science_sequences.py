"""Read FASTA/CLUSTAL alignments and one Newick tree (iteratively, supporting deep phylogenies) without altering label identity."""
import math
import re

from .plot_data import DataError


def alignment(text):
    text=text.lstrip("\ufeff").strip()
    if len(text)>32_000_000:
        raise DataError("比对文件超过 3200 万字符预览上限")
    rows=[]
    if text.startswith(">"):
        for entry in text[1:].split("\n>"):
            header,*parts=entry.splitlines()
            if not header.strip():raise DataError("FASTA 缺少序列名")
            rows.append((header.split()[0],"".join("".join(parts).split())))
    elif text.upper().startswith(("CLUSTAL","MUSCLE")):
        blocks={}
        for line in text.splitlines()[1:]:
            s=line.split()
            if not s or set(line.strip())<=set("*:. "):continue
            if len(s) not in (2,3) or (len(s)==3 and not s[2].isdigit()):
                raise DataError("CLUSTAL 序列行无效")
            blocks.setdefault(s[0],[]).append(s[1])
        rows=[(name,"".join(parts)) for name,parts in blocks.items()]
    else:
        raise DataError("需要 FASTA 或 CLUSTAL 文件头")
    if not rows or any(not re.fullmatch(r"[A-Za-z.*?\-]+",v) for _,v in rows):
        raise DataError("序列为空或含有无效字符")
    width=max(len(v) for _,v in rows)
    conservation=[]
    for col in range(min(width,240)):
        counts={}
        for _,seq in rows:
            if col<len(seq) and seq[col] not in "-.":
                c=seq[col].upper();counts[c]=counts.get(c,0)+1
        conservation.append(round(max(counts.values())/sum(counts.values()),3) if counts else 0.0)
    return {"category":"alignment","sequenceCount":len(rows),"alignmentLength":width,
            "aligned":all(len(v)==width for _,v in rows),"sourceText":text,
            "sequences":[{"id":n,"sequence":v,"length":len(v)} for n,v in rows],"conservation":conservation}


_TOKEN=re.compile(r"\s+|\[[^\]]*\]|'(?:[^']|'')*'|[(),:;]|[^\s(),:;'\[\]]+")
_MAX_NEWICK_DEPTH = 10000


def newick(text):
    tokens=[]
    end=0
    for match in _TOKEN.finditer(text):
        if match.start()!=end:raise DataError("Newick 标签、引号或注释无效")
        end=match.end()
        v=match.group()
        if not v.isspace() and not v.startswith("["):tokens.append(v)
    if end!=len(text) or len(tokens)>500000:raise DataError("Newick 结尾无效或节点超限")
    pos=0

    def peek():
        return tokens[pos] if pos<len(tokens) else None

    def _read_label_and_length(kids):
        nonlocal pos
        name = support = ""
        if peek() is not None and peek() not in ("(", ")", ",", ":", ";"):
            v = peek()
            pos += 1
            name = v[1:-1].replace("''", "'") if v.startswith("'") else v
            if kids and not v.startswith("'") and re.fullmatch(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?", v):
                support, name = v, ""
        if not kids and not name:
            raise DataError("叶节点缺少名称")
        length = None
        if peek() == ":":
            pos += 1
            try:
                length = float(peek())
            except (TypeError, ValueError) as e:
                raise DataError("Newick 枝长无效") from e
            if not math.isfinite(length):
                raise DataError("Newick 枝长不是有限数")
            pos += 1
        return {"name": name, "support": support, "length": length, "children": kids}

    stack = []
    depth=0
    current_result = None
    while True:
        if peek() == "(":
            if len(stack) >= _MAX_NEWICK_DEPTH:
                raise DataError("树深超过预览上限")
            pos += 1
            stack.append({"kids": [], "leaves": 0})
            depth=max(depth,len(stack))
            continue
        node = _read_label_and_length([])
        current_result = (node, 1)
        while stack:
            top = stack[-1]
            top["kids"].append(current_result[0])
            top["leaves"] += current_result[1]
            if peek() == ",":
                pos += 1
                current_result = None
                break
            if peek() != ")":
                raise DataError("Newick 分支缺少右括号")
            pos += 1
            stack.pop()
            parent = _read_label_and_length(top["kids"])
            current_result = (parent, top["leaves"] or 1)
        if current_result is not None and not stack:
            break

    root, leaves = current_result
    if peek()==";":pos+=1
    if pos!=len(tokens):raise DataError("仅支持单棵完整的 Newick 树")
    result={"category":"tree","format":"newick","leafCount":leaves}
    if depth<100:return dict(result,root=root)
    pending=[(root,None)]
    nodes=[]
    while pending:
        node,parent=pending.pop()
        index=len(nodes)
        nodes.append(dict(node,children=[]))
        if parent is not None:nodes[parent]["children"].append(index)
        pending.extend((child,index) for child in reversed(node["children"]))
    return dict(result,nodes=nodes,rootIndex=0)
