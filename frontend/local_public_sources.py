"""Anchor public evidence to a publisher's main-article XML and a fixed PDF edition."""
from hashlib import sha256
import re,unicodedata
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
import local_bibliography as catalog

XLINK="{http://www.w3.org/1999/xlink}href"

def digest(data):return sha256(data).hexdigest()

def clean(node):return " ".join("".join(node.itertext()).split()) if node is not None else ""

def plos_journal(doi):
    m=re.fullmatch(r"10\.1371/journal\.(pone|pbio|pmed|pcbi|pgen|ppat|pntd|pclm|pgph|pdig|pwat|psus)\.\d+",doi)
    journals=dict(pone="plosone",pbio="plosbiology",pmed="plosmedicine",pcbi="ploscompbiol",pgen="plosgenetics",ppat="plospathogens",pntd="plosntds",pclm="climate",pgph="globalpublichealth",pdig="digitalhealth",pwat="water",psus="sustainabilitytransformation")
    return journals.get(m[1]) if m else None

def publisher_url(doi,kind,item=None):
    journal=plos_journal(doi)
    if not journal:raise ValueError("此来源目前仅有书目信息")
    return "https://journals.plos.org/"+journal+"/article/file?"+urlencode({"id":item or doi,"type":kind})

def download(doi,kind,limit,item=None):
    meta,raw=catalog.fetch(publisher_url(doi,kind,item),limit)
    if meta["status"]!=200:raise ValueError(f"出版社读取失败（HTTP {meta['status']}）")
    return meta,raw

def paragraphs(parent,section="正文"):
    for child in parent:
        if child.tag=="sec":
            yield from paragraphs(child,clean(child.find("title")) or section)
        elif child.tag=="p" and clean(child):
            yield {"section":section,"text":clean(child)}

def supplements(article,doi):
    found=[]
    for node in article.findall("./body//supplementary-material")+article.findall("./back//supplementary-material"):
        link=node.find(".//media")
        href=node.get(XLINK) or (link.get(XLINK) if link is not None else "")
        if href and re.fullmatch(r"(?:info:doi/)?"+re.escape(doi)+r"\.s\d{3}",href):
            found.append({"id":href,"label":clean(node.find("label")),"caption":clean(node.find("caption"))})
    return found

PLOS_GRANT = re.compile(
    r"(?:creative commons (?:attribution(?:[- ](?:noncommercial|sharealike|noderivatives))*|cc0|public domain) license|"
    r"this (?:is an )?open[ -]access article (?:is )?distributed under the terms of the "
    r"creative commons [a-z -]+ license(?:, which permits [^.]+)?)\.?",
    re.IGNORECASE,
)
_CC_URL_RE = re.compile(
    r"https?://creativecommons\.org/(?:licenses/(by(?:-(?:sa|nc|nd|nc-sa|nc-nd))?)/(1\.0|2\.0|2\.5|3\.0|4\.0)|publicdomain/(zero)/(1\.0))/?",
    re.IGNORECASE,
)


def article_permission(node):
    text=clean(node)
    if not text or re.search(r"\b(?:not distributed|only to the dataset|all rights reserved)\b", text, re.I) or not PLOS_GRANT.fullmatch(text):
        raise ValueError("出版原文未给出适用于全文的明确开放许可")
    url=node.get(XLINK) if node is not None else None
    if not url:
        return dict(license=text,licenseUrl=None,licenseLabel="CC BY（原文未列版本）")
    match=_CC_URL_RE.fullmatch(url)
    if not match:
        raise ValueError("出版原文的开放许可地址与署名授权不符")
    if match.group(3):
        return dict(license=text,licenseUrl=url,licenseLabel="CC0 "+match.group(4))
    return dict(license=text,licenseUrl=url,licenseLabel=f"CC {match.group(1).upper()} {match.group(2)}")

def parse_article(raw,doi):
    if b"<!ENTITY" in raw.upper():raise ValueError("不支持含实体定义的 XML")
    root=ET.fromstring(raw)
    article=root if root.tag=="article" else root.find("article")
    if article is None:raise ValueError("未找到出版原文")
    front=article.find("front/article-meta")
    if front is None or clean(front.find("article-id[@pub-id-type='doi']")).lower()!=doi:raise ValueError("出版原文 DOI 不匹配")
    rights=article_permission(front.find("permissions/license"))
    body=article.find("body")
    if body is None:raise ValueError("缺少文章正文")
    return {**rights,"paragraphs":list(paragraphs(body)),
            "supplements":supplements(article,doi),"title":clean(front.find("title-group/article-title"))}

def compact(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC",text).casefold() if ch.isalnum())

def page_for(text,pages):
    return best_page(text,list(map(compact,pages)))

def best_page(text,normalized_pages):
    words=text.split()
    probes={compact(" ".join(words[i:i+8])) for i in range(0,len(words)-7,4)}
    probes={p for p in probes if len(p)>=32}
    scores=[sum(p in page for p in probes) for page in normalized_pages]
    best=max(scores,default=0)
    if best and scores.count(best)==1:return scores.index(best)+1
    return None

def bind_pages(rows,pages):
    normalized=list(map(compact,pages))
    for i,row in enumerate(rows,1):
        row.update(number=i,page=best_page(row["text"],normalized),hash=digest(row["text"].encode()))
    return rows
