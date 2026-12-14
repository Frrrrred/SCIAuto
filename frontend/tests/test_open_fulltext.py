from datetime import date
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import io
import json
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from local_backend import Library
import local_bibliography as catalog

NATURE = '10.1038/sky'
PLOS = '10.1371/journal.pone.1234567'
CC = 'http://creativecommons.org/licenses/by-nc-nd/3.0/'
NAME = 'Light near cities'

def entry(doi, licenses):
    return dict(DOI=doi, title=[NAME], type='journal-article', license=licenses,
                resource={'primary':{'URL':'https://www.nature.com/articles/sky'}})

def grant(url=CC, version='vor', year=2013):
    return {'URL':url, 'content-version':version, 'start':{'date-time':str(year)+'-04-24T00:00:00Z'}}

class FullText(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create('合成夜空')['id']
        self.scope=(self.project,self.lib.new_chat(self.project)['id'])

    def old(self,doi):
        record=dict(id='doi:'+doi,title=NAME,pdf=None,url='https://doi.org/'+doi,related=[])
        with patch('local_paper_shelf.resolve',return_value=record):
            self.lib.paper_import(*self.scope,doi,str(uuid4()))
        return record['id']

    def wire(self,documents):
        def get(url,limit):
            body=documents[url]
            return dict(status=200,url=url,final=url,date='test-date',sha256=sha256(body).hexdigest()),body
        return patch.object(catalog,'fetch',side_effect=get)

    def test_existing_row_can_acquire_exact_vor_then_reopen_offline(self):
        key=self.old(NATURE)
        url='https://www.nature.com/articles/sky.pdf'
        reg='https://api.crossref.org/works/'+NATURE
        doc=b'%PDF-reference'
        with self.wire({reg:json.dumps({'message':entry(NATURE,[grant()])}).encode(),url:doc}) as get,patch('local_paper_shelf.engine',return_value={'pages':[NAME+' doi:'+NATURE]}):
            saved=self.lib.paper_open(*self.scope,key)
            self.assertEqual(saved,self.lib.paper_open(*self.scope,key))
            self.assertEqual([reg,url],[c.args[0] for c in get.call_args_list])
        state=self.lib.paper_state(*self.scope)
        self.assertEqual(CC,state['acquisitions'][0]['rights']['url'])
        self.assertEqual(sha256(doc).hexdigest(),state['acquisitions'][0]['sha'])
        self.assertEqual('已保存',state['acquisitions'][0]['status'])

    def test_pdf_version_is_bound_to_the_license(self):
        doi = "10.1234/delta-rights"
        key = self.old(doi)
        reg = "https://api.crossref.org/works/" + doi
        def link(version):
            return {"content-type": "application/pdf", "content-version": version,
                    "URL": "https://example.org/" + version + ".pdf"}
        for versions in (["am"], ["unknown"], []):
            raw = entry(doi, [grant()]) | {"link": [link(v) for v in versions],
                                           "resource": {"primary": {"URL": link("am")["URL"]}}}
            with self.wire({reg: json.dumps({"message": raw}).encode()}) as fetch:
                with self.assertRaises(ValueError):
                    self.lib.paper_open(*self.scope, key)
                self.assertTrue(all("example.org" not in str(c) for c in fetch.call_args_list))
        for versions in (["am", "vor"], ["vor", "am"]):
            from local_fulltext_rights import publication_rights
            raw = entry(doi, [grant()]) | {"link": [link(v) for v in versions]}
            url, rights = publication_rights(doi, lambda _: json.dumps({"message": raw}))
            self.assertEqual(url, link("vor")["URL"])
            self.assertEqual(rights["pdfField"], f"message.link[{versions.index('vor')}].URL")
        with self.wire({reg: json.dumps({"message": raw}).encode(), url: b"%PDF-vor"}) as fetch, patch(
            "local_paper_shelf.engine", return_value={"pages": [NAME + " doi:" + doi]}
        ):
            saved = self.lib.paper_open(*self.scope, key)
            self.assertEqual(saved, self.lib.paper_open(*self.scope, key))
            self.assertEqual([reg, url], [c.args[0] for c in fetch.call_args_list])
        rights = self.lib.paper_state(*self.scope)["acquisitions"][-1]["rights"]
        self.assertEqual(rights["sourceSha"], rights["pdfSourceSha"])
        self.assertEqual("vor", rights["contentVersion"])

    def test_non_public_or_invalid_licenses_do_not_request_pdf(self):
        key=self.old(NATURE)
        reg='https://api.crossref.org/works/'+NATURE
        for wrong in (grant(version='am'),grant(year=2099),grant(url='https://creativecommons.org/licenses/draft/0.2/'),
                      grant(url='https://www.springernature.com/gp/researchers/text-and-data-mining')):
            with self.subTest(wrong=wrong),self.wire({reg:json.dumps({'message':entry(NATURE,[wrong])}).encode()}) as get:
                with self.assertRaisesRegex(ValueError,'开放许可'):self.lib.paper_open(*self.scope,key)
                self.assertEqual([reg],[c.args[0] for c in get.call_args_list])
        state=self.lib.paper_state(*self.scope)
        self.assertEqual(['未下载']*4,[event['status'] for event in state['acquisitions']])
        self.assertIsNone(state['works'][0]['file'])
        self.assertEqual([],self.lib.paper_state(self.project,self.lib.new_chat(self.project)['id'])['acquisitions'])

    def test_search_screen_can_retry_registry_after_failure_then_reopen(self):
        work=dict(doi=NATURE,title=NAME,source="Crossref",id=NATURE,authors=[],year=2013,license=CC)
        with patch.object(catalog,"lookup",return_value=({"status":200,"date":catalog.stamp(),"service":"Crossref"},[work])):
            found=self.lib.public_search(*self.scope,"夜空","Sky","all",str(uuid4()))
        args=(*self.scope,found["id"],NATURE,True,"与研究问题相关")
        with patch.object(catalog,"fetch",return_value=({"status":503},b"")),self.assertRaisesRegex(ValueError,"503"):
            self.lib.public_screen(*args)
        reg='https://api.crossref.org/works/'+NATURE
        urls={reg:json.dumps({'message':entry(NATURE,[grant()])}).encode(),'https://www.nature.com/articles/sky.pdf':b'%PDF-source'}
        with self.wire(urls),patch('local_paper_shelf.engine',return_value={'pages':[NAME+' doi:'+NATURE]}):
            self.assertEqual("纳入",self.lib.public_screen(*args)["status"])
        with patch.object(catalog,"fetch",side_effect=AssertionError("离线")):
            self.assertEqual("doi:"+NATURE,self.lib.public_screen(*args)["paperKey"])
        self.assertEqual(1,len(self.lib.paper_state(*self.scope)["acquisitions"]))

    def test_plos_redirect_preserves_doi_and_format(self):
        from local_public_sources import publisher_url
        url=publisher_url(PLOS,'printable')
        for other,ok in [(url,True),(url.replace(PLOS[-7:],'7654321'),False),(url.replace('printable','supplementary'),False)]:
            reply=io.BytesIO(b'%PDF-raw');reply.geturl=lambda:other;reply.status=200;reply.headers=Message()
            meta,_=catalog.packet(url,reply,4096)
            self.assertEqual(ok,meta['final']==url)

    def test_publisher_storage_object_is_pinned_to_doi_and_kind(self):
        from local_fulltext_rights import same_source
        from local_public_sources import publisher_url
        source=publisher_url(PLOS,'manuscript')
        base='https://corpus-prod.f505aadad1e46610c8f8563037eb3c4b.r2.cloudflarestorage.com/'
        final=base+PLOS+'/1/pone.1234567.xml'
        self.assertTrue(same_source(source,final,PLOS))
        for wrong in (final.replace('r2.cloudflare','other.cloudflare'),final.replace('654','000').replace('/1/','/0/'),
                      final.replace('1234567/','0000000/'),final.replace('xml','pdf')):
            self.assertFalse(same_source(source,wrong,PLOS))
        self.assertFalse(same_source(publisher_url(PLOS,'printable'),final,PLOS))
        self.assertFalse(same_source(source,final.replace('https:','http:'),PLOS))

    def test_vor_starts_at_inclusive_instant_and_xml_link_must_agree(self):
        from datetime import datetime,timezone
        from local_fulltext_rights import active_vor,plos_rights
        with patch.object(catalog,'utcnow',return_value=datetime(2013,4,24,tzinfo=timezone.utc)):
            self.assertTrue(active_vor(grant()))
            self.assertFalse(active_vor(dict(grant(),start={})))
        from local_public_sources import article_permission, XLINK
        from xml.etree.ElementTree import Element
        node=Element('license',{XLINK:'https://example.invalid/terms'})
        node.text='Creative Commons Attribution License'
        with self.assertRaisesRegex(ValueError,'开放许可'): article_permission(node)
        node.set(XLINK,'https://creativecommons.org/licenses/by/4.0/')
        self.assertEqual('CC BY 4.0',article_permission(node)['licenseLabel'])

    def test_open_plos_original_with_and_without_rights(self):
        from local_public_sources import publisher_url
        xml=publisher_url(PLOS,'manuscript');pdf=publisher_url(PLOS,'printable')
        key=self.old(PLOS)
        def article(license_text,doi=PLOS):
            return ('<article><front><article-meta><article-id pub-id-type="doi">'+doi+'</article-id><title-group><article-title>'+NAME+'</article-title></title-group><permissions><license>'+license_text+'</license></permissions></article-meta></front><body/></article>').encode()
        for raw in (article('All rights reserved'),article('Creative Commons Attribution License','10.1234/other'),
                    article('This article is not distributed under the Creative Commons Attribution License. All rights reserved.'),
                    article('Creative Commons Attribution License applies only to the dataset. All rights reserved.')):
            with self.wire({xml:raw}) as get,self.assertRaises(ValueError):
                self.lib.paper_open(*self.scope,key)
            self.assertEqual([xml],[c.args[0] for c in get.call_args_list])
        with self.wire({xml:article('This is an open-access article distributed under the terms of the Creative Commons Attribution License, which permits unrestricted use.'),pdf:b'%PDF-plos'}),patch('local_paper_shelf.engine',return_value={'pages':[NAME+' doi:'+PLOS]}):
            self.lib.paper_open(*self.scope,key)
        obs=self.lib.paper_state(*self.scope)['acquisitions']
        self.assertEqual('CC BY（原文未列版本）',obs[-1]['rights']['label'])
        self.assertEqual(xml,obs[-1]['rights']['source'])
        self.assertEqual(1,len([r for r in obs if r['status']=='已保存']))
