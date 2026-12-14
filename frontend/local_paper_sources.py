"""Resolve a version from its registry or repository; retain its source observations."""
from html.parser import HTMLParser
from urllib.parse import quote,urlsplit
import json,re
import local_bibliography as catalog
from local_paper_ids import ARXIV, doi_key
from local_fulltext_rights import nature_url, registered_license

class CitationPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags={};self.links=set();self.versions=set()

    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=="meta":
            self.tags[a.get("name","")]=a.get("content","")
        if tag=="a":
            self.links.add(a.get("href",""))

    def handle_data(self,data):
        match=re.fullmatch(r"\[v([1-9]\d*)\]",data.strip())
        if match:self.versions.add(int(match[1]))

def checked(value,message):
    if not value:raise ValueError(message)
    return value

def parse_page(body):
    page=CitationPage();page.feed(body.decode("utf8"));return page

def publication(identifier,read):
    raw=json.loads(read("https://api.crossref.org/works/"+quote(identifier,safe="/")))["message"]
    checked(catalog.normalized_doi(raw["DOI"])==identifier,"Crossref 返回的 DOI 不符")
    title=checked(next(iter(raw.get("title",[])),""),"来源没有标题")
    key="doi:"+identifier
    url="https://doi.org/"+quote(identifier,safe="/")
    label={"journal-article":"期刊出版版","posted-content":"存档稿"}.get(raw.get("type"),"登记版本")
    pdf,url=publisher_routes(raw,identifier,url)
    relation=raw.get("relation",{})
    return dict(id=key,title=title,label=label,url=url,pdf=pdf,
                related=relation_ids(relation.get("is-preprint-of",[])),preprints=relation_ids(relation.get("has-preprint",[])))

def relation_ids(rows):
    dois=[catalog.normalized_doi(r.get("id")) for r in rows if r.get("id-type")=="doi"]
    return [relation_key(d) for d in dois if d]

def relation_key(doi):
    if doi.startswith("10.48550/arxiv."):
        return "arxiv-series:"+doi.removeprefix("10.48550/arxiv.")
    return "doi:"+doi

def publisher_routes(raw,doi,default):
    link=nature_url(raw,doi)
    if not link:return None,default
    return (link+".pdf" if registered_license(raw) else None),link

def preprint(identifier,read):
    base=re.sub(r"v[1-9]\d*$","",identifier)
    url="https://arxiv.org/abs/"+identifier
    page=parse_page(read(url))
    checked(page.tags.get("citation_arxiv_id","").lower()==base,"arXiv 返回的标识不符")
    pinned=pin_version(base,identifier,page)
    link="/pdf/"+pinned
    if base==identifier:
        checked("/pdf/"+base in page.links or link in page.links,"arXiv 原文入口缺失")
    else:
        checked(link in page.links,"arXiv 版本入口不匹配")
    journal=catalog.normalized_doi(page.tags.get("citation_doi"))
    related=["doi:"+journal] if journal and not journal.startswith("10.48550/") else []
    return dict(id="arxiv:"+pinned,title=checked(page.tags.get("citation_title"),"arXiv 标题缺失"),label="arXiv "+pinned[len(base):],
                url="https://arxiv.org/abs/"+pinned,pdf="https://arxiv.org"+link,related=related)

def pin_version(base,identifier,page):
    if identifier==base:
        return base+"v"+str(max(checked(page.versions,"arXiv 未报告版本")))
    version=int(identifier[len(base)+1:])
    checked(version in page.versions,"arXiv 未记录该版本")
    return identifier

def external_doi(kind,value,read):
    if kind=="pmcid":
        url="https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?format=json&ids="+value
        rows=json.loads(read(url))["records"]
        checked(len(rows)==1 and rows[0].get("pmcid")==value,"PMC 记录不匹配")
        return doi_key(rows[0].get("doi") or "")
    token=value if kind=="openalex" else "pmid:"+value
    work=json.loads(read("https://api.openalex.org/works/"+token))
    ids=work["ids"]
    expected="https://openalex.org/"+value if kind=="openalex" else "https://pubmed.ncbi.nlm.nih.gov/"+value
    checked((ids.get(kind) or "").rstrip("/")==expected,"外部书目记录不匹配")
    checked(work.get("id")==ids.get("openalex"),"OpenAlex 主记录标识不匹配")
    doi=doi_key(ids.get("doi") or "")
    checked(doi==doi_key(work.get("doi") or ""),"外部记录的 DOI 不一致")
    return doi

def resolve(kind,value,read):
    if kind in ("openalex","pmid","pmcid"):
        kind,value=external_doi(kind,value,read)
    if kind=="arxiv-doi":
        return registered_preprint(value,read)
    return preprint(value,read) if kind=="arxiv" else publication(value,read)

def registered_preprint(value,read):
    meta=json.loads(read("https://api.datacite.org/dois/"+quote(value,safe="/")))["data"]["attributes"]
    base=value.removeprefix("10.48550/arxiv.")
    checked(meta["doi"].lower()==value and meta["url"].lower()=="https://arxiv.org/abs/"+base,"DataCite 记录不匹配")
    record=preprint(base,read)
    targets=[catalog.normalized_doi(r["relatedIdentifier"]) for r in meta.get("relatedIdentifiers",[])
             if (r.get("relationType"),r.get("relatedIdentifierType"))==("IsVersionOf","DOI")]
    record["seriesRelated"]=["doi:"+target for target in targets if target]
    return record

def observe(url,observations):
    meta,body=catalog.fetch(url,2<<20)
    observations.append((meta,body))
    checked(meta["status"]==200,"书目来源 HTTP "+str(meta["status"]))
    return body

