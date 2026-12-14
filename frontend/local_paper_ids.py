"""Exact identifiers accepted by the paper shelf. Input URLs are never fetched."""
import re
from urllib.parse import parse_qs, unquote, urlsplit
from local_bibliography import normalized_doi

ARXIV = r"(?:[a-z][a-z0-9.-]+/\d{7}|\d{4}\.\d{4,5})(?:v[1-9]\d*)?"
ARXIV_DOI = "10.48550/arxiv."
KINDS = (("arxiv", re.compile("arxiv:("+ARXIV+")",re.I)),
         ("openalex", re.compile(r"(?:openalex:)?(W\d+)", re.I)),
         ("pmid", re.compile(r"pmid:\s*([1-9]\d*)", re.I)),
         ("pmcid", re.compile(r"(?:pmcid:\s*)?(PMC[1-9]\d*)", re.I)))
HOSTS = {"doi.org","dx.doi.org","arxiv.org","www.arxiv.org","openalex.org",
         "pubmed.ncbi.nlm.nih.gov","pmc.ncbi.nlm.nih.gov","journals.plos.org",
         "www.nature.com","nature.com","www.science.org","science.org"}

def doi_key(text):
    doi = normalized_doi(text)
    if not doi or any(c in doi for c in ('\\','"','\x00')) or any(ord(c)<32 for c in doi):
        raise ValueError("DOI 格式无效")
    if doi.startswith(ARXIV_DOI):
        _,identifier=typed("arxiv:"+doi[len(ARXIV_DOI):])
        if re.search(r"v[1-9]\d*$",identifier):raise ValueError("请用 arXiv 标识指定修订版本")
        return "arxiv-doi",doi
    return "doi",doi

def typed(value):
    for kind,pattern in KINDS:
        match=pattern.fullmatch(value)
        if match:
            text=match[1]
            return kind,text.lower() if kind=="arxiv" else text.upper()
    raise ValueError("无法识别文献标识")

def path_id(host,path,query):
    if host in ("doi.org","dx.doi.org"):
        return doi_key(path)
    if host in ("arxiv.org","www.arxiv.org") and path.startswith(("abs/","pdf/")):
        return typed("arxiv:"+path.split("/",1)[1].removesuffix(".pdf"))
    if host=="openalex.org":
        return typed(path) if re.fullmatch(r"W\d+",path,re.I) else invalid()
    if host=="pubmed.ncbi.nlm.nih.gov":
        return typed("PMID:"+path)
    if host=="pmc.ncbi.nlm.nih.gov" and path.startswith("articles/"):
        return typed("pmcid:"+path.removeprefix("articles/"))
    return publisher_id(host,path,query)

def invalid():
    raise ValueError("暂不支持这个论文网址，可粘贴其 DOI")

def publisher_id(host,path,query):
    if host in ("nature.com","www.nature.com") and re.fullmatch(r"articles/[A-Za-z0-9.-]+",path):
        return doi_key("10.1038/"+path.split("/")[1].removesuffix(".pdf"))
    if host in ("science.org","www.science.org") and path.startswith(("doi/","doi/full/","doi/pdf/","doi/abs/")):
        candidate=re.sub(r"^doi/(?:(?:full|pdf|abs)/)?","",path)
        if candidate.startswith(("10.1126/","10.34133/")):return doi_key(candidate)
        return invalid()
    if host=="journals.plos.org" and re.fullmatch(r"[a-z]+/article(?:/file)?",path):
        from local_public_sources import plos_journal
        doi=parse_qs(query).get("id",[""])[0].lower()
        if plos_journal(doi)==path.split("/")[0]:return doi_key(doi)
        return invalid()
    return invalid()

def identify(value):
    if value.lower().startswith(("https://","http://")):
        uri=urlsplit(value)
        if uri.netloc.lower() not in HOSTS:
            return invalid()
        return path_id(uri.netloc.lower(),unquote(uri.path.strip("/")),uri.query)
    stripped=re.sub(r"^doi:\s*","",value,flags=re.I)
    if stripped.startswith("10."):return doi_key(stripped)
    return typed(value)

