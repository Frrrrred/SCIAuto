"""Resolve supplemental files only from an identified publisher article."""
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
import re
import local_bibliography as catalog
import local_public_sources as plos
from local_paper_sources import CitationPage
from local_fulltext_rights import PLOS_STORAGE, publication_rights, same_source
from workbench.plot_data import DataError

LIMIT = 20 << 20

class Manifest(CitationPage):
    def __init__(self):
        super().__init__()
        self.items={}
        self.active=None

    def handle_starttag(self,tag,attrs):
        super().handle_starttag(tag,attrs)
        fields=dict(attrs)
        if tag=="a" and fields.get("data-test")=="supp-info-link":
            self.active=fields.get("href")
            self.items[self.active]=[]

    def handle_data(self,data):
        if self.active:
            self.items[self.active].append(data)

    def handle_endtag(self,tag):
        if tag=="a":
            self.active=None

def nature_asset(url,doi):
    p=urlsplit(url)
    if (p.scheme,p.netloc)!=("https","static-content.springer.com") or p.query or p.fragment:
        return False
    pattern="/esm/art:"+re.escape(doi)+r"/MediaObjects/[A-Za-z0-9_.-]+\.[A-Za-z0-9]+"
    return bool(re.fullmatch(pattern,unquote(p.path)))

def nature_links(body,doi):
    page=Manifest()
    page.feed(body.decode("utf8"))
    if catalog.normalized_doi(page.tags.get("citation_doi"))!=doi:
        raise DataError("出版社页面 DOI 与所选论文不符")
    links=[]
    for url,parts in page.items.items():
        if url and nature_asset(url,doi):
            label=re.sub(r"\s*\(download\s+[^)]*\)\s*$",""," ".join("".join(parts).split()),flags=re.I)
            links.append(dict(url=url,label=label or PurePosixPath(url).name))
    return links

def plos_link(doi,item):
    identifier=item["id"].removeprefix("info:doi/")
    return dict(url=plos.publisher_url(doi,"supplementary",identifier),label=item["label"],identifier=identifier)

def require_ok(meta):
    code=meta["status"]
    if code in (404,410):
        raise DataError(f"出版社附件链接已失效（HTTP {code}）。已保存的版本仍可打开。")
    if code!=200:
        raise DataError(f"出版社请求未成功（HTTP {code}）")

def discover(doi,seen):
    def read(url):
        meta,body=catalog.fetch(url,5<<20)
        seen.append((meta,body))
        require_ok(meta)
        if not same_source(url,meta["final"],doi):
            raise DataError("出版来源最终地址不符")
        return body
    if plos.plos_journal(doi):
        source=plos.publisher_url(doi,"manuscript")
        article=plos.parse_article(read(source),doi)
        return [plos_link(doi,s) for s in article["supplements"]],source,article["licenseLabel"]
    url,rights=publication_rights(doi,read)
    source=url.removesuffix(".pdf")
    return nature_links(read(source),doi),source,rights["label"]

def plos_target(doi,item,final):
    p=urlsplit(final)
    if (p.scheme,p.netloc)!=("https",PLOS_STORAGE):
        return None
    name=item["identifier"].split("journal.",1)[-1]
    pattern="/"+re.escape(doi)+r"/([1-9]\d*)/"+re.escape(name)+r"\.[A-Za-z0-9]+"
    return re.fullmatch(pattern,unquote(p.path))

def file_kind(source,mime,raw):
    ext=PurePosixPath(urlsplit(source).path).suffix.lower()
    if ext==".pdf" or mime=="application/pdf":
        if not raw.startswith(b"%PDF-"):
            raise DataError("附件响应与 PDF 文件格式不符")
        return ".pdf"
    if not raw or mime in ("text/html","application/xhtml+xml") or raw.lstrip()[:30].lower().startswith((b"<html",b"<!doctype html")):
        raise DataError("出版社返回了空文件或网页，未保存为附件")
    return ext or {"text/plain":".txt","text/csv":".csv"}.get(mime,".bin")

def file_record(doi,item,meta,raw):
    require_ok(meta)
    final=meta["final"]
    revision=None
    if final!=item["url"]:
        match=plos_target(doi,item,final) if "identifier" in item else None
        if not match:
            raise DataError("附件最终地址与所属论文或附件标识不符")
        revision=match[1]
    ext=file_kind(final,meta.get("mime"),raw)
    name=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',item["label"]).strip(" .")[:120] or "附件"
    return dict(name=name if name.lower().endswith(ext) else name+ext,kind=ext,bytes=len(raw),
                sourceFile=unquote(urlsplit(final).path).split("/")[-1],storageRevision=revision)
