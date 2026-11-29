import copy
import hashlib
import json
from pathlib import Path
import random
import runpy
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from server.cache import connect
from server.library import Library
from server.semantic import Encoder
from tools.recognition.audit import audit, local_client, pages, snapshot
from tools.recognition.runner import run
from tools.recognition.scorecard import match_faces, score

BOX = [.1, .1, .4, .5]
OTHER = [.6, .1, .9, .5]
ROOT = Path(__file__).resolve().parents[1]


def truth():
    return {'version': 1, 'enrolled': ['a'], 'images': [
        {'id': 'enroll', 'split': 'enrollment', 'faces': [{'identity': 'a', 'box': BOX}]},
        {'id': 'one', 'split': 'evaluation', 'faces': [{'identity': 'a', 'box': BOX, 'size': 'small'}]},
        {'id': 'two', 'split': 'evaluation', 'faces': [{'identity': 'a', 'box': BOX}, {'identity': 'b', 'box': OTHER}]},
        {'id': 'zero', 'split': 'evaluation', 'faces': []},
    ]}


def predictions():
    return {'version': 1, 'images': [
        {'id': 'one', 'faces': [{'identity': 'a', 'group': 'a', 'box': BOX}]},
        {'id': 'two', 'faces': [{'identity': 'a', 'group': 'a', 'box': BOX}, {'identity': None, 'group': 'b', 'box': OTHER}]},
        {'id': 'zero', 'faces': []},
    ]}


class ScorecardTests(unittest.TestCase):
    def test_perfect_detection_and_known_assignment_with_unknown_rejection(self):
        result = score(truth(), predictions())
        self.assertEqual(result['detection']['recall'], 1)
        self.assertEqual(result['identity']['assignmentPrecision'], 1)
        self.assertEqual(result['identity']['unknownRejected'], 1)
        self.assertEqual(result['groupingDetectedFacesOnly']['recall'], 1)
        self.assertNotIn('identity": "a', json.dumps(result))

    def test_separates_missed_detection_from_wrong_identity_and_false_detection(self):
        actual = predictions()
        actual['images'][0]['faces'] = []
        actual['images'][1]['faces'][0]['identity'] = 'wrong'
        actual['images'][2]['faces'] = [{'identity': 'a', 'box': BOX}]
        result = score(truth(), actual)
        self.assertEqual(result['detection']['missed'], 1)
        self.assertEqual(result['detection']['falseDetections'], 1)
        self.assertEqual(result['detection']['bySize']['small']['recall'], 0)
        self.assertEqual(result['identity']['wrongKnown'], 1)
        self.assertEqual(result['identity']['spuriousNamedFaces'], 1)
        self.assertEqual(result['identity']['knownRecallEndToEnd'], 0)

    def test_false_merge_and_fragmentation_are_distinct(self):
        actual = predictions()
        actual['images'][0]['faces'][0]['group'] = 'split'
        actual['images'][1]['faces'][1]['group'] = 'a'
        result = score(truth(), actual)['groupingDetectedFacesOnly']
        self.assertEqual(result['fragmentedIdentities'], 1)
        self.assertEqual(result['mixedGroups'], 1)
        self.assertEqual(result['precision'], 0)
        self.assertEqual(result['recall'], 0)

    def test_ungrouped_faces_are_singletons_and_empty_denominators_are_null(self):
        actual = predictions()
        for item in actual['images']:
            for face in item['faces']:
                face.pop('group')
                face['identity'] = None
        result = score(truth(), actual)
        self.assertIsNone(result['groupingDetectedFacesOnly']['precision'])
        self.assertIsNone(result['identity']['assignmentPrecision'])
        self.assertEqual(result['identity']['knownRecallEndToEnd'], 0)

    def test_missing_duplicate_and_extra_images_are_not_silent_empty_results(self):
        for alter in (lambda x: x['images'].pop(), lambda x: x['images'].append(copy.deepcopy(x['images'][0])),
                      lambda x: x['images'].append({'id': 'extra', 'faces': []})):
            actual = predictions()
            alter(actual)
            with self.assertRaises(ValueError):
                score(truth(), actual)

    def test_invalid_boxes_splits_and_thresholds_rejected(self):
        for rect in ([0, 0, 0, 1], [0, 0, float('nan'), 1], [0, 0, 2, 1], [True, 0, 1, 1]):
            actual = predictions()
            actual['images'][0]['faces'][0]['box'] = rect
            with self.assertRaises(ValueError):
                score(truth(), actual)
        for threshold in (0, -1, 2, float('nan')):
            with self.assertRaises(ValueError):
                score(truth(), predictions(), threshold)
        data = truth()
        data['images'][0]['split'] = 'test'
        with self.assertRaises(ValueError):
            score(data, predictions())

    def test_assignment_maximizes_count_before_overlap(self):
        expected = [{'box': [0, 0, .6, 1]}, {'box': [.4, 0, 1, 1]}]
        actual = [{'box': [.2, 0, .8, 1]}, {'box': [0, 0, .4, 1]}]
        self.assertEqual(set(match_faces(expected, actual, .3)), {(0, 1), (1, 0)})

    def test_assignment_matches_exhaustive_small_cases(self):
        from itertools import permutations

        from tools.recognition.scorecard import iou
        rng = random.Random(42)
        for _ in range(30):
            expected, actual = [], []
            for target in (expected, actual):
                for _ in range(3):
                    left = rng.random() * .6
                    target.append({'box': [left, 0, left + .4, 1]})
            match = match_faces(expected, actual, .25)
            def quality(pairs, expected=expected, actual=actual):
                return len(pairs), sum(iou(expected[a]['box'], actual[b]['box']) for a, b in pairs)
            options = []
            for order in permutations(range(3)):
                options.append([(a, b) for a, b in enumerate(order) if iou(expected[a]['box'], actual[b]['box']) >= .25])
            best = max(map(quality, options))
            self.assertEqual(quality(match)[0], best[0])
            self.assertAlmostEqual(quality(match)[1], best[1])


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        photos = self.root / 'photos'
        photos.mkdir()
        for index in range(6):
            Image.new('RGB', (32, 32), (index * 30, 0, 0)).save(photos / f'{index}.png')
        self.library = Library(photos, self.root / 'catalog', Encoder(self.root / 'models'))
        self.library.scan()
        self.addCleanup(self.library.close)
        self.database = self.library.directory / 'library.sqlite'
        self.ids = [i['id'] for i in self.library.pictures({})['items']]
        with connect(self.library.directory) as db:
            db.executemany('INSERT INTO people VALUES (?,?)', [('a', ' Ｆamily '), ('b', 'family'), ('c', '')])
            for index, image in enumerate(self.ids):
                person = 'a' if index < 4 else 'b'
                db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', (str(index), image, person, '[]', b'', b''))
            db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,1)', ('ignored', self.ids[0], 'b', '[]', b'', b''))
            # Exact copies remain distinct occurrences but one content image in People.
            db.execute('INSERT INTO files SELECT "copy.png",folder,image_id,size,mtime_ns,modified,error FROM files LIMIT 1')
        self.calls = []

    def get(self, path, params=None):
        self.calls.append((path, params))
        if path == '/api/status':
            return {'app': 'Orchard', 'folder': {'id': 'catalog'}, 'library': {'revision': self.library.revision, 'counts': {'images': 6}}}
        self.assertEqual(path, '/api/images')
        return self.library.pictures(params)

    def test_all_pages_unicode_shared_names_ignored_faces_and_copies(self):
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        report = audit(self.database, self.get, page_size=2)
        self.assertEqual(report['state'], 'pass')
        self.assertEqual(report['checks'], 3)
        self.assertTrue(any(params and params.get('offset') == 4 for _, params in self.calls))
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).hexdigest(), before)
        self.assertTrue(all(path in {'/api/status', '/api/images'} for path, _ in self.calls))
        self.assertNotIn('Family', json.dumps(report))

    def test_injected_missing_and_foreign_results_detected(self):
        def get(path, params=None):
            result = self.get(path, params)
            if path == '/api/images' and params.get('offset') == 0:
                result['items'][0]['id'] = 'foreign'
            return result
        report = audit(self.database, get, page_size=2)
        self.assertEqual(report['state'], 'fail')
        self.assertTrue(any(i.get('unexpected') for i in report['issues']))

    def test_truncated_and_duplicate_pagination_detected(self):
        for defect in ('truncate', 'duplicate'):
            def get(path, params=None, defect=defect):
                result = self.get(path, params)
                if path == '/api/images' and params.get('offset') == 2:
                    if defect == 'truncate':
                        result['hasMore'] = False
                    else:
                        result['items'][0]['id'] = self.library.pictures({**params, 'offset': 0})['items'][0]['id']
                return result
            report = audit(self.database, get, page_size=2)
            self.assertEqual(report['state'], 'fail')
            self.assertIn({'kind': 'collection_read', 'errorType': 'ValueError'}, report['issues'])

    def test_revision_change_is_inconclusive_not_corruption(self):
        def get(path, params=None):
            result = self.get(path, params)
            if path == '/api/images':
                self.library.revision += 1
            return result
        self.assertEqual(audit(self.database, get)['state'], 'inconclusive')

    def test_catalog_edit_without_api_revision_is_still_detected(self):
        changed = False
        def get(path, params=None):
            nonlocal changed
            result = self.get(path, params)
            if path == '/api/images' and not changed:
                changed = True
                with connect(self.library.directory) as db:
                    db.execute('UPDATE people SET name="Different" WHERE id="a"')
            return result
        self.assertEqual(audit(self.database, get)['state'], 'inconclusive')

    def test_catalog_only_does_not_claim_api_coverage_and_does_not_create_missing_file(self):
        report = audit(self.database)
        self.assertEqual(report['mode'], 'catalog-only')
        self.assertEqual(report['checks'], 0)
        missing = self.root / 'missing.sqlite'
        with self.assertRaises(FileNotFoundError):
            snapshot(missing)
        self.assertFalse(missing.exists())

    def test_wrong_library_and_nonlocal_urls_rejected(self):
        with self.assertRaises(ValueError):
            audit(self.database, self.get, library_id='other')
        for url in ('https://localhost:4400', 'http://example.com', 'http://user:secret@localhost:4400',
                    'http://127.0.0.1:4400/api', 'http://localhost:4400?token=x'):
            with self.assertRaises(ValueError):
                local_client(url)

    def test_real_read_only_http_client_matches_catalog_without_people_status(self):
        from server.api import App, Handler, Server
        app = App(self.root / 'isolated-app')
        app.library = self.library
        server = Server(('127.0.0.1', 0), Handler)
        server.app = app
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch('server.faces.People.status', side_effect=AssertionError('Mutating status must not be called')):
                result = audit(self.database, local_client(f'http://127.0.0.1:{server.server_port}'), page_size=2)
            self.assertEqual(result['state'], 'pass')
        finally:
            server.shutdown()
            worker.join(timeout=3)
            server.server_close()
            app.close()

    def test_generated_operation_replay_remains_consistent_after_reopen(self):
        rng = random.Random(2026)
        for _ in range(24):
            people = snapshot(self.database)[0]
            named = [person for person, group in people.items() if group['name'].strip()]
            with connect(self.library.directory) as db:
                faces = [row[0] for row in db.execute('SELECT id FROM faces WHERE ignored=0 ORDER BY id')]
            action = rng.choice(('assign', 'separate', 'name'))
            if action == 'assign':
                self.library.people.update({'action': 'assign', 'face': rng.choice(faces), 'person': rng.choice(named), 'scope': 'face'})
            elif action == 'separate':
                self.library.people.update({'action': 'separate', 'face': rng.choice(faces)})
            else:
                self.library.people.update({'action': 'name', 'person': rng.choice(list(people)), 'name': rng.choice(('Family', 'Other', 'Third'))})
            self.assertEqual(audit(self.database, self.get, page_size=2)['state'], 'pass')
        folder, directory, encoder = self.library.folder, self.library.directory, self.library.semantic.encoder
        before = snapshot(self.database)[2]
        self.library.close()
        self.library = Library(folder, directory, encoder)
        self.addCleanup(self.library.close)
        self.assertEqual(snapshot(self.database)[2], before)
        self.assertEqual(audit(self.database, self.get, page_size=2)['state'], 'pass')

    def test_orphaned_faces_are_reported_without_cleanup(self):
        with connect(self.library.directory) as db:
            db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', ('orphan', 'missing', 'a', '[]', b'', b''))
        before = self.database.read_bytes()
        result = audit(self.database)
        self.assertEqual(result['issues'], [{'kind': 'orphaned_active_faces', 'count': 1}])
        self.assertEqual(self.database.read_bytes(), before)

    def test_redirects_are_refused_before_any_new_request(self):
        from tools.recognition.audit import NoRedirect
        with self.assertRaisesRegex(ValueError, 'Redirects'):
            NoRedirect().redirect_request(None, None, 302, '', {}, 'http://example.com')

    def test_empty_stuck_page_rejected(self):
        with self.assertRaisesRegex(ValueError, 'progress'):
            pages(lambda *args: {'items': [], 'total': 4, 'offset': 0, 'hasMore': True}, {})


class RunnerTests(unittest.TestCase):
    def test_existing_production_grouping_runs_in_disposable_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            models = root / 'models'
            models.mkdir()
            model = models / 'test.onnx'
            model.write_bytes(b'model')
            metadata = [('test', 'test.onnx', hashlib.sha256(b'model').hexdigest(), 5)]
            data = truth()
            data['images'].pop()  # Remove zero-face image for this small model stub.
            for index, item in enumerate(data['images']):
                item['path'] = f'{index}.png'
                Image.new('RGB', (32, 32), (index * 50, 0, 0)).save(root / item['path'])
            vector = np.eye(1, 128, dtype='<f4').reshape(-1)
            other = np.roll(vector, 1)
            outputs = [[(vector, BOX, b'')], [(vector, BOX, b'')], [(vector, BOX, b''), (other, OTHER, b'')]]
            with patch('server.faces.MODELS', metadata), patch('server.faces.FaceEncoder.load', return_value=True), patch('server.faces.FaceEncoder.encode', side_effect=outputs):
                actual, report = run(data, root / 'truth.json', models)
            self.assertEqual(score(data, actual)['identity']['assignmentPrecision'], 1)
            self.assertEqual(report['undetectedEnrollmentFaces'], 0)
            self.assertEqual(list(models.iterdir()), [model])
            # Identical bytes across enrollment/held-out splits cannot inflate accuracy.
            (root / data['images'][1]['path']).write_bytes((root / data['images'][0]['path']).read_bytes())
            with patch('server.faces.MODELS', metadata), patch('server.faces.FaceEncoder.load') as load:
                with self.assertRaisesRegex(ValueError, 'identical'):
                    run(data, root / 'truth.json', models)
                load.assert_not_called()

    def test_cli_fixture_errors_are_redacted(self):
        main = runpy.run_path(str(ROOT / 'scripts/recognition-scorecard'))['main']
        with patch('sys.argv', ['recognition-scorecard', '--truth', '/private-missing-name', '--predictions', '/secret']), patch('builtins.print') as output:
            self.assertEqual(main(), 2)
        self.assertNotIn('private-missing-name', str(output.call_args))

    def test_missing_models_fail_without_a_download_or_catalog_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch('urllib.request.urlopen', side_effect=AssertionError('No network')):
                with self.assertRaises(FileNotFoundError):
                    run(truth(), root / 'truth.json', root / 'missing-models')
            self.assertEqual(list(root.iterdir()), [])

    def test_audit_cli_bad_schema_is_redacted(self):
        import sqlite3
        main = runpy.run_path(str(ROOT / 'scripts/people-audit'))['main']
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'private-name.sqlite'
            connection = sqlite3.connect(database)
            connection.close()
            with patch('sys.argv', ['people-audit', '--database', str(database)]), patch('builtins.print') as output:
                self.assertEqual(main(), 2)
            self.assertNotIn('private-name', str(output.call_args))
