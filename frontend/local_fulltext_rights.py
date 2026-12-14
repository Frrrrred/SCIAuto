"""Article-specific evidence for saving a publisher's version of record."""
from datetime import datetime
import json
import re
from urllib.parse import quote, urlsplit
import local_bibliography as catalog
import local_public_sources as plos

NO_LICENSE = "当前核对的出版来源未给出可保存此出版版的开放许可。可从来源页查看访问条件。"
CC_PATH = re.compile(r"/(?:licenses/(?:by|by-sa|by-nd|by-nc|by-nc-sa|by-nc-nd)/(?:1\.0|2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?")

class Unavailable(ValueError):
    """The registered source did not establish an open download route."""

def cc_name(url):
    parsed = urlsplit(url or "")
    if parsed.scheme not in ("http","https") or parsed.netloc != "creativecommons.org":
        return None
    if not CC_PATH.fullmatch(parsed.path):
        return None
    _,family,code,version = parsed.path.rstrip("/").split("/")
    name = "CC0" if family == "publicdomain" else "CC "+code.upper()
    return name+" "+version

def active_vor(item):
    if item.get("content-version") != "vor":
        return False
    try:
        start = datetime.fromisoformat(item["start"]["date-time"])
        return start <= catalog.utcnow()
    except (KeyError,TypeError,ValueError):
        return False

def nature_url(raw,doi):
    parsed = urlsplit(raw.get("resource",{}).get("primary",{}).get("URL",""))
    if not doi.startswith("10.1038/"):
        return None
    expected = "https://www.nature.com/articles/"+doi.split("/",1)[1]
    return expected if parsed.geturl() == expected else None

def registered_license(raw):
    for index, item in enumerate(raw.get("license") or []):
        label = cc_name(item.get("URL"))
        if label and active_vor(item):
            return dict(label=label,url=item["URL"],effective=item["start"]["date-time"],rawLicense=item["URL"],field=f"message.license[{index}].URL")
    return None

PLOS_STORAGE = "corpus-prod.f505aadad1e46610c8f8563037eb3c4b.r2.cloudflarestorage.com"

def same_source(requested,final,doi):
    if requested==final:
        return True
    target=urlsplit(final)
    if (target.scheme,target.netloc)!=("https",PLOS_STORAGE) or not plos.plos_journal(doi):
        return False
    for kind,ext in (("manuscript","xml"),("printable","pdf")):
        if requested==plos.publisher_url(doi,kind):
            name=doi.split("journal.",1)[1]+"."+ext
            path=r"/"+re.escape(doi)+r"/[1-9]\d*/"+re.escape(name)
            return bool(re.fullmatch(path,target.path))
    return False

def plos_rights(doi,read):
    source = plos.publisher_url(doi,"manuscript")
    article = plos.parse_article(read(source),doi)
    return plos.publisher_url(doi,"printable"),dict(label=article["licenseLabel"],url=article["licenseUrl"],
                                                   source=source,statement=article["license"],rawLicense=article["license"],doi=doi,field="article.permissions.license")

def publisher_pdf_url(raw, doi):
    if doi.startswith("10.1038/"):
        nat = nature_url(raw, doi)
        return (nat + ".pdf", "message.resource.primary.URL") if nat else (None, None)
    links = [item if isinstance(item, dict) else {} for item in raw.get("link") or []]
    conflicting = {item.get("URL") for item in links if item.get("content-version") not in ("vor", None)}
    for index, link in enumerate(links):
        url = link.get("URL")
        if (link.get("content-type") == "application/pdf" and link.get("content-version") == "vor"
                and isinstance(url, str) and url not in conflicting):
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname:
                return url, f"message.link[{index}].URL"
    return None, None


def _openalex_oa_pdf(doi, read):
    oa_url = "https://api.openalex.org/works/https://doi.org/" + quote(doi, safe="/")
    try:
        oa_doc = json.loads(read(oa_url))
    except Exception:
        return None, None
    if not isinstance(oa_doc, dict) or catalog.normalized_doi(oa_doc.get("doi")) != doi:
        return None, None
    best = oa_doc.get("best_oa_location") or {}
    if best.get("version") != "publishedVersion" or best.get("is_oa") is not True:
        return None, None
    pdf = str(best.get("pdf_url") or "").strip()
    if urlsplit(pdf).scheme != "https" or not urlsplit(pdf).hostname:
        return None, None
    raw = str(best.get("license") or "").strip()
    match = re.fullmatch(r"cc-(by(?:-nc-sa|-nc-nd|-sa|-nc|-nd)?)(?:-(1\.0|2\.0|2\.5|3\.0|4\.0))?", raw.lower())
    if not match:
        return pdf, None
    code, version = match.groups()
    return pdf, dict(label="CC "+code.upper()+(" "+version if version else ""),
                     url=f"https://creativecommons.org/licenses/{code}/{version}/" if version else None,
                     rawLicense=raw,source=oa_url,field="best_oa_location.license",doi=doi)


def publication_rights(doi,read):
    norm_d = catalog.normalized_doi(doi) or str(doi or "").strip().lower()
    if plos.plos_journal(norm_d):
        return plos_rights(norm_d,read)
    m_arxiv = re.fullmatch(r"10\.48550/arxiv\.([0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?|[a-z-]+/[0-9]{7})", norm_d, re.I)
    if m_arxiv:
        aid = m_arxiv.group(1)
        source = "https://api.datacite.org/dois/" + norm_d
        attrs = json.loads(read(source)).get("data", {}).get("attributes", {})
        if catalog.normalized_doi(attrs.get("doi")) == norm_d:
            for index, item in enumerate(attrs.get("rightsList") or []):
                uri = item.get("rightsUri", "")
                label = cc_name(uri)
                if label:
                    return f"https://arxiv.org/pdf/{aid}.pdf", dict(label=label,url=uri,source=source,
                        rawLicense=uri,field=f"data.attributes.rightsList[{index}].rightsUri",doi=norm_d)
        raise Unavailable(NO_LICENSE)
    source = "https://api.crossref.org/works/"+quote(norm_d,safe="/")
    raw = json.loads(read(source))["message"]
    if catalog.normalized_doi(raw["DOI"]) != norm_d:
        raise ValueError("许可记录与所选 DOI 不符")
    rights = registered_license(raw)
    if rights:
        rights.update(source=source,doi=norm_d)
    pdf_source=source
    pdf_target, pdf_field = publisher_pdf_url(raw, norm_d)
    if not pdf_target or (not rights and not raw.get("license")):
        oa_pdf, oa_rights = _openalex_oa_pdf(norm_d, read)
        if oa_pdf and not pdf_target:
            pdf_source="https://api.openalex.org/works/https://doi.org/"+quote(norm_d,safe="/")
            pdf_target = oa_pdf
            pdf_field = "best_oa_location.pdf_url"
        if oa_pdf == pdf_target and not rights:
            rights = oa_rights
    if not pdf_target:
        raise Unavailable("当前来源尚无经核实的出版 PDF 获取入口。可从来源页查看。")
    if not rights:
        raise Unavailable(NO_LICENSE)
    return pdf_target,rights|dict(pdfSource=pdf_source, pdfField=pdf_field, contentVersion="vor")
