import base64,json,hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from local_backend import Library
import local_bibliography as catalog

def digest(raw):return hashlib.sha256(raw).hexdigest()
def pdf(doi):return 'https://static-content.springer.com/esm/art%3A'+doi.replace('/','%2F')+'/MediaObjects/one_MOESM1_ESM.pdf'
def catalog_page(doi,url):
    return ('<meta name="citation_doi" content="'+doi+'"><a data-test="supp-info-link" href="'+url+'">Supplementary Information (download PDF )</a>').encode()
def packet(url,data,status=200):
    return dict(url=url,final=url,date='2026-11-23',status=status,sha256=digest(data),mime='application/pdf'),data

class Versions(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create('夜空')['id'];self.chat=self.lib.new_chat(self.project)['id']
        self.dois=['10.1038/sky-a','10.1038/sky-b']
        works=[dict(doi=d,title='Night sky',source='Crossref',id=d,authors=[],year=2013,license='CC BY') for d in self.dois]
        with patch.object(catalog,'lookup',return_value=({'status':200,'service':'Crossref','date':catalog.stamp()},works)):
            self.query=self.lib.public_search(self.project,self.chat,'light','sky','all',str(uuid4()))['id']
        self.sc=(self.project,self.chat,self.query)
    def discover(self,doi):
        page='https://www.nature.com/articles/'+doi.split('/')[1]
        body=catalog_page(doi,pdf(doi))
        with patch('local_supplement_sources.publication_rights',return_value=(page+'.pdf',{'label':'CC BY 4.0'})),patch.object(catalog,'fetch',return_value=packet(page,body)):
            result=self.lib.attachment_discover(*self.sc,doi)
        self.assertEqual([pdf(doi)],[r['url'] for r in result['links']])
    def save(self,doi,body,status=200):
        url=pdf(doi)
        with patch.object(catalog,'fetch',return_value=packet(url,body,status)):
            return self.lib.attachment_save(*self.sc,doi,url)
    def test_same_name_versions_and_persisted_failures(self):
        a,b=self.dois
        for doi in self.dois:self.discover(doi)
        with self.assertRaisesRegex(ValueError,'410'):self.save(a,b'gone',410)
        self.assertEqual([],self.lib.attachment_state(*self.sc,a)['versions'])
        with self.assertRaisesRegex(ValueError,'PDF'):self.save(a,b'<html>not PDF</html>')
        for doi,data in ((a,b'%PDF-1 a'),(b,b'%PDF-1 b'),(a,b'%PDF-1 a'),(a,b'%PDF-2 a')):
            self.save(doi,data)
        x=self.lib.attachment_state(*self.sc,a)
        y=self.lib.attachment_state(*self.sc,b)
        self.assertEqual([1,2],[r['rev'] for r in x['versions']])
        self.assertEqual([1],[r['rev'] for r in y['versions']])
        self.assertEqual(x['versions'][0]['name'],y['versions'][0]['name'])
        self.assertEqual(['已发现','获取失败','获取失败','已保存','内容相同','已保存'],[r['status'] for r in x['events']])
        with patch.object(catalog,'fetch',side_effect=AssertionError('离线')):
            for doi,data in ((a,b'%PDF-1 a'),(a,b'%PDF-2 a'),(b,b'%PDF-1 b')):
                out=self.lib.attachment_open(*self.sc,doi,pdf(doi),digest(data))
                self.assertEqual(data,base64.b64decode(out['data']))
            with self.assertRaises((KeyError,ValueError)):self.lib.attachment_open(*self.sc,b,pdf(b),digest(b'%PDF-1 a'))
            with self.assertRaises((KeyError,ValueError)):self.lib.attachment_save(*self.sc,b,pdf(a))
            other=self.lib.new_chat(self.project)['id']
            with self.assertRaises((KeyError,ValueError)):self.lib.attachment_open(self.project,other,self.query,a,pdf(a),digest(b'%PDF-1 a'))
    def test_legacy_archive_is_readable_before_discovery_without_a_network_request(self):
        from local_public_sources import publisher_url
        doi='10.1371/journal.pone.1234567'
        item=doi+'.s001'
        url=publisher_url(doi,'supplementary',item)
        blob=b'column,value\na,3';sha=digest(blob)
        meta=dict(article=dict(supplements=[dict(id='info:doi/'+item,label='File S1')],license='CC BY'),
                  xml=dict(url=publisher_url(doi,'manuscript')))
        edition='frozen-edition'
        with self.lib.selected(self.project) as (project,lease,jobs),project.transaction(write=True) as db:
            db.execute("UPDATE lit_queries SET works=? WHERE id=?",(json.dumps([dict(doi=doi,title='legacy')]),self.query))
            db.execute("INSERT INTO lit_editions VALUES(?,?,?,?,?,?,?)",(edition,doi,'pdf','xml',b'x',json.dumps(meta),'[]'))
            db.execute("INSERT INTO lit_screen VALUES(?,?,?,?,?)",(self.query,doi,'纳入','old',edition))
            resp=dict(url=url,final='https://example.invalid/source.txt',sha256=sha)
            db.execute("INSERT INTO lit_supplements VALUES(?,?,?,?)",(edition,'info:doi/'+item,json.dumps(resp),blob))
        with patch.object(catalog,'fetch',side_effect=AssertionError('unexpected external call')):
            result=self.lib.attachment_state(*self.sc,doi)
            self.assertEqual([url],[x['url'] for x in result['links']])
            self.assertEqual([0],[x['rev'] for x in result['versions']])
            self.assertEqual(blob,base64.b64decode(self.lib.attachment_open(*self.sc,doi,url,sha)['data']))
            with self.assertRaises(ValueError):self.lib.attachment_open(*self.sc,doi,url,'another hash')
        with patch.object(catalog,'fetch',return_value=(packet(url,blob)[0]|dict(mime='text/plain'),blob)):
            self.lib.attachment_save(*self.sc,doi,url)
        self.assertEqual([0,1],[x['rev'] for x in self.lib.attachment_state(*self.sc,doi)['versions']])
        old=self.lib.attachment_open(*self.sc,doi,url,sha,edition)
        new=self.lib.attachment_open(*self.sc,doi,url,sha)
        self.assertEqual(old['data'],new['data']);self.assertEqual('source.txt',old['name'])
        self.assertEqual(edition,old['legacy']);self.assertEqual(1,new['rev'])
        with self.assertRaises(ValueError):self.lib.attachment_open(*self.sc,doi,url,sha,'another edition')
        with self.lib.selected(self.project) as (project,lease,jobs),project.transaction(write=True) as db:
            db.execute("UPDATE lit_supplements SET data=?",(b'changed',))
        with self.assertRaisesRegex(ValueError,'摘要'):self.lib.attachment_open(*self.sc,doi,url,sha,edition)

    def test_text_link_and_kind_checks(self):
        from local_public_sources import publisher_url
        from local_supplement_sources import file_record,PLOS_STORAGE
        doi='10.1371/journal.pone.1234567';sid=doi+'.s001';url=publisher_url(doi,'supplementary',sid)
        final='https://'+PLOS_STORAGE+'/'+doi+'/1/pone.1234567.s001.txt'
        item=dict(identifier=sid,label='File S1',url=url)
        def identify(destination,content,kind):
            meta=packet(url,content)[0]|dict(final=destination,mime=kind)
            return file_record(doi,item,meta,content)
        info=identify(final,b'data','text/plain')
        self.assertEqual(('File S1.txt','1'),(info['name'],info['storageRevision']))
        self.assertEqual('.txt',identify(url,b'data','text/plain')['kind'])
        for dest,body,kind in [(final,b'','text/plain'),(final,b'<html>gone','text/plain'),(final.replace('/1/','/../'),b'txt','text/plain')]:
            with self.assertRaises(ValueError):identify(dest,body,kind)

    def test_article_and_asset_identity(self):
        from local_supplement_sources import nature_links
        a,b=self.dois
        with self.assertRaisesRegex(ValueError,'DOI'):nature_links(catalog_page(b,pdf(a)),a)
        self.assertEqual([],nature_links(catalog_page(a,pdf(a)).replace(b'supp-info-link',b'unrelated-link'),a))
        for bad in [pdf(b),pdf(a).replace('https:','http:'),pdf(a).replace('static-content.springer.com','other.example'),pdf(a).replace('/MediaObjects/','/MediaObjects/../')]:
            self.assertEqual([],nature_links(catalog_page(a,bad),a))
