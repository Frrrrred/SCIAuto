import json
import unittest

import local_science_studio as studio
from local_fulltext_rights import Unavailable, publication_rights
from workbench.compaction import build_scientific_compaction_state


class DynamicScience(unittest.TestCase):
    def test_versioned_attachments(self):
        for name in ('table.csv', 'scan.dcm', 'crystal.cif', 'new.format'):
            def attachment(path, version, turn):
                return dict(role='user', sourceTurn=turn, files=[dict(path=path, sha256=version * 64)])
            measured = dict(role='assistant', turn='r1', content='signal=7',
                            tool=dict(callId='measure', value=json.dumps(dict(ok=True, stdout='signal=7'))))
            for later, version, stale in [(name, 'a', False), ('other.dcm', 'b', False), (name, 'b', True)]:
                data = build_scientific_compaction_state([attachment(name, 'a', 'r1'), measured, attachment(later, version, 'r2')])
                metric = data['state']['keyNumbers'][0]
                self.assertEqual(metric.get('needsSourceReview', False), stale, name)
                self.assertEqual(metric['datasets'], [dict(path=name, sha256='a' * 64)])

    def test_cif_block_selection(self):
        def block(name, size, frac):
            return (f'data_{name}\n_cell_length_a {size}\n_cell_length_b 10\n_cell_length_c 10\n'
                    '_cell_angle_alpha 90\n_cell_angle_beta 90\n_cell_angle_gamma 90\nloop_\n'
                    '_atom_site_type_symbol\n_atom_site_fract_x\n_atom_site_fract_y\n_atom_site_fract_z\n'
                    f'{name} {frac} 0 0\n')
        a, b = block('Si', 10, .5), block('O', 20, .25)
        for text in (a + b, b + a):
            for name in ('Si', 'O'):
                frame = studio._parse_molecule(text, '.cif', {'dataBlock': name})
                self.assertEqual(set(frame['availableBlocks']), {'Si', 'O'})
                self.assertEqual((frame['atomCount'], frame['atoms'][0]['element'], frame['atoms'][0]['x']), (1, name, 5))
            with self.assertRaises(ValueError):
                studio._parse_molecule(text, '.cif', {'dataBlock': 'removed'})
        cart = 'data_demo\nloop_\n_atom_site.TYPE_SYMBOL\n_atom_site.cartn_x\n_atom_site.CARTN_Y\n_atom_site.Cartn_z\nSi 1 2 3'
        self.assertEqual(studio._parse_molecule(cart, '.cif')['atoms'][0]['x'], 1)

    def test_same_resource_rights_completion(self):
        doi, pdf = '10.1234/test', 'https://journal.example/article.pdf'
        for linked, oa_doi, version, target, accepted in [
            (False, doi, 'publishedVersion', pdf, True), (True, doi, 'publishedVersion', pdf, True),
            (True, doi, 'acceptedVersion', pdf, False), (True, '10.1234/other', 'publishedVersion', pdf, False),
            (True, doi, 'publishedVersion', 'https://other.example/other.pdf', False)
        ]:
            cross = {'DOI': doi, 'link': [{'content-type': 'application/pdf', 'content-version': 'vor', 'URL': pdf}] if linked else []}
            oa = dict(doi=oa_doi, best_oa_location=dict(version=version, is_oa=True, license='cc-by', pdf_url=target))
            def read(url):
                return json.dumps(oa if 'openalex.org' in url else {'message': cross})
            if accepted:
                result, rights = publication_rights(doi, read)
                self.assertEqual((result, rights['label']), (pdf, 'CC BY'))
                self.assertIn('openalex', rights['source'])
            else:
                with self.assertRaises(Unavailable):
                    publication_rights(doi, read)
