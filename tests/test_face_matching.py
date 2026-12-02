import math
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from server import face_matching
from server.cache import connect
from server.faces import People
from server.library import Library
from server.semantic import Encoder


def appearance(degrees):
    feature = np.zeros(128, dtype='<f4')
    feature[:2] = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return feature


class BackgroundMatchingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        photos = root / 'photos'
        photos.mkdir()
        for index in range(6):
            Image.new('RGB', (24, 24), (index * 20, 80, 100)).save(photos / f'{index}.png')
        self.library = Library(photos, root / 'data', Encoder(root / 'models'))
        self.library.scan()
        self.addCleanup(self.library.close)
        self.people = self.library.people
        self.ids = [row['id'] for row in self.library.pictures({})['items']]

    def group(self, identity, angles, name='', confirmed=False, image_offset=0):
        with connect(self.library.directory) as db:
            db.execute('INSERT INTO people VALUES (?,?)', (identity, name))
            for index, angle in enumerate(angles):
                face = f'{identity}-{index:05}'
                db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)',
                           (face, self.ids[(image_offset + index) % len(self.ids)], identity, '[0,0,1,1]', appearance(angle).tobytes(), b'crop'))
                if confirmed:
                    db.execute('INSERT INTO face_decisions VALUES (?,?)', (face, 'confirmed'))
        return identity

    def refresh(self):
        with connect(self.library.directory) as db:
            while face_matching.refresh(db):
                pass

    def test_diverse_references_preserve_multiple_confirmed_appearances_with_a_cap(self):
        self.group('known', [0, 55], 'Person', confirmed=True)
        with connect(self.library.directory) as db:
            for index in range(200):
                db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)',
                           (f'copy-{index}', self.ids[0], 'known', '[]', appearance(0).tobytes(), b'crop'))
        self.refresh()
        with connect(self.library.directory) as db:
            bank = face_matching.load_bank(db, 'known')
        self.assertEqual(len(bank), face_matching.REFERENCES)
        self.assertTrue({'known-00000', 'known-00001'} <= {item[0] for item in bank})

    def test_new_appearance_uses_varied_examples_not_only_front_view(self):
        self.group('known', [0, 60], 'Person', confirmed=True)
        self.group('other', [-70], 'Other', image_offset=3)
        with connect(self.library.directory) as db:
            People._store(db, self.ids[5], appearance(70), [0, 0, 1, 1], b'new')
            result = db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[5],)).fetchone()[0]
        self.assertEqual(result, 'known')

    def test_lookalike_competition_and_weak_match_stay_unassigned(self):
        self.group('one', [0], 'One')
        self.group('two', [10], 'Two', image_offset=1)
        with connect(self.library.directory) as db:
            People._store(db, self.ids[5], appearance(5), [], b'crop')
            person = db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[5],)).fetchone()[0]
        self.assertNotIn(person, ('one', 'two'))
        self.assertEqual(len(self.people.status()['people']), 3)

    def test_background_merges_strong_split_and_saved_search_agrees(self):
        self.group('named', [0, 50], 'Person', confirmed=True)
        self.group('split', [55], image_offset=3)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('named')), 3)
        self.assertEqual(self.people.members('split'), [])
        self.assertEqual(self.library.pictures({'q': 'Person'})['total'], 3)
        self.assertEqual(next(item for item in self.people.members('named') if item['image_id'] == self.ids[3])['decision'], 'automatic')
        reopened = People(self.library)
        self.assertEqual(len(reopened.members('named')), 3)

    def test_mixed_group_named_groups_and_same_photo_are_not_merged(self):
        self.group('one', [0], 'One', confirmed=True)
        self.group('two', [90], 'Two', confirmed=True, image_offset=1)
        self.group('mixed', [0, 90], image_offset=2)
        self.group('cooccurring', [0], image_offset=0)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('mixed')), 2)
        self.assertEqual(len(self.people.members('cooccurring')), 1)
        self.assertEqual(len(self.people.members('one')), 1)
        self.assertEqual(len(self.people.members('two')), 1)

    def test_deferred_and_rejected_matches_remain_protected(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        self.people.update({'action': 'defer', 'target': 'known', 'sources': ['split']})
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('split')), 1)
        self.people.update({'action': 'reject', 'target': 'known', 'sources': ['split']})
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('split')), 1)

    def test_user_change_during_comparison_invalidates_the_result(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        original = face_matching.destination
        def edited(db, source, *args):
            result = original(db, source, *args)
            if source == 'split':
                self.people.update({'action': 'name', 'person': source, 'name': 'Separate person'})
            return result
        with patch.object(face_matching, 'destination', side_effect=edited):
            self.people._regroup(lambda: False)
        self.assertEqual(self.people.members('split')[0]['name'], 'Separate person')
        self.assertEqual(len(self.people.members('known')), 1)

    def test_undo_does_not_immediately_repeat_an_automatic_merge(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        self.people.update({'action': 'match', 'target': 'known', 'sources': ['split']})
        self.people.update({'action': 'undo', 'id': self.people.status()['undo']['id']})
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('split')), 1)
        self.assertEqual(len(self.people.members('known')), 1)

    def test_reference_build_saves_pages_and_can_resume_after_cancellation(self):
        self.group('large', [index % 90 for index in range(260)])
        with connect(self.library.directory) as db:
            self.assertTrue(face_matching.refresh(db))
        with connect(self.library.directory) as db:
            cursor = db.execute('SELECT cursor FROM face_reference_dirty').fetchone()[0]
            with self.assertRaises(face_matching.Cancelled):
                face_matching.refresh(db, lambda: True)
        self.assertTrue(cursor)
        self.refresh()
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM face_reference_dirty').fetchone()[0], 0)
            self.assertLessEqual(db.execute('SELECT count(*) FROM face_references').fetchone()[0], 16)

    def test_queue_is_shared_across_libraries_using_the_same_encoder(self):
        other = Library(self.library.folder, self.library.directory / 'other', self.library.semantic.encoder)
        self.addCleanup(other.close)
        self.assertIs(other.inference, self.library.inference)

    def test_comparison_does_not_hold_people_lock(self):
        self.group('known', [0], 'Person')
        self.group('split', [2], image_offset=2)
        original = face_matching.winners
        def checked(*args, **kwargs):
            acquired = threading.Event()
            def read_status():
                self.people.status()
                acquired.set()
            worker = threading.Thread(target=read_status)
            worker.start()
            self.assertTrue(acquired.wait(2), 'Comparison blocked People status')
            worker.join(2)
            return original(*args, **kwargs)
        with patch.object(face_matching, 'winners', side_effect=checked):
            self.people._regroup(lambda: False)

    def test_multiple_unnamed_fragments_do_not_compete_as_known_people(self):
        self.group('known', [0], 'Person', confirmed=True)
        for index in range(4):
            self.group(f'split-{index}', [index + 1], image_offset=index + 1)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('known')), 5)
        self.assertEqual(self.library.pictures({'q': 'Person'})['total'], 5)

    def test_weak_saved_only_match_remains_an_optional_review(self):
        self.group('known', [0], 'Person')
        self.group('uncertain', [50], image_offset=2)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('uncertain')), 1)
        self.assertEqual([item['id'] for item in self.people.suggestions('known')['items']], ['uncertain'])

    def test_confirmed_reference_accepts_clear_lower_score_without_teaching_itself(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [55], image_offset=2)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('known')), 2)
        self.assertEqual(self.people.members('split'), [])
        with connect(self.library.directory) as db:
            People._store(db, self.ids[5], appearance(100), [], b'new')
            self.assertNotEqual(db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[5],)).fetchone()[0], 'known')

    def test_confirming_new_appearance_unlocks_later_matches_without_overriding_rejection(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('profile', [55], image_offset=1)
        self.group('later', [100], image_offset=2)
        self.group('rejected', [-55], image_offset=3)
        self.people.update({'action': 'reject', 'target': 'known', 'sources': ['rejected']})
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('later')), 1)
        # An automatic match cannot teach this appearance until explicitly confirmed.
        self.people.update({'action': 'assign', 'face': 'profile-00000', 'person': 'known'})
        self.people._regroup(lambda: False)
        self.assertEqual(self.people.members('later'), [])
        self.assertEqual(len(self.people.members('known')), 3)
        self.assertEqual(len(self.people.members('rejected')), 1)
        reopened = People(self.library)
        self.assertEqual({item['image_id'] for item in reopened.members('known')},
                         {self.ids[0], self.ids[1], self.ids[2]})
        self.assertEqual(self.library.pictures({'q': 'Person'})['total'], 3)

    def test_lower_score_acceptance_does_not_override_same_photo_or_mixed_group(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('same-photo', [55], image_offset=0)
        self.group('mixed', [55, 100], image_offset=2)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('known')), 1)
        self.assertEqual(len(self.people.members('same-photo')), 1)
        self.assertEqual(len(self.people.members('mixed')), 2)

    def test_lower_score_still_competes_against_legacy_named_rival(self):
        self.group('confirmed', [0], 'One', confirmed=True)
        self.group('legacy', [110], 'Two', image_offset=1)
        self.refresh()
        with connect(self.library.directory) as db:
            self.assertEqual(face_matching.candidates(db, np.stack([appearance(55)])), [None])

    def test_strong_unnamed_evidence_precedes_lower_score_name(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('unknown', [55], image_offset=2)
        self.refresh()
        with connect(self.library.directory) as db:
            self.assertEqual(face_matching.candidates(db, np.stack([appearance(55)])), ['unknown'])

    def test_inconsistent_anonymous_bank_does_not_fall_through_to_weak_name(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('unknown', [0, 40], image_offset=2)
        self.refresh()
        with connect(self.library.directory) as db:
            self.assertEqual(face_matching.candidates(db, np.stack([appearance(60)])), [None])

    def test_policy_cache_upgrade_preserves_faces_names_and_confirmations(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('unknown', [55], image_offset=2)
        self.refresh()
        with connect(self.library.directory) as db:
            before = [db.execute(sql).fetchall() for sql in (
                'SELECT * FROM faces ORDER BY id', 'SELECT * FROM people ORDER BY id',
                'SELECT * FROM face_decisions ORDER BY id')]
            db.execute("UPDATE face_matching_version SET version='diverse-references-v1'")
            face_matching.setup(db)
            after = [db.execute(sql).fetchall() for sql in (
                'SELECT * FROM faces ORDER BY id', 'SELECT * FROM people ORDER BY id',
                'SELECT * FROM face_decisions ORDER BY id')]
            self.assertEqual(before, after)
            self.assertEqual(db.execute('SELECT count(*) FROM face_reference_dirty').fetchone()[0], 2)

    def test_removed_photo_invalidates_its_references(self):
        self.group('known', [0], 'Person')
        self.refresh()
        with connect(self.library.directory) as db:
            db.execute('DELETE FROM images WHERE id=?', (self.ids[0],))
        self.refresh()
        with connect(self.library.directory) as db:
            self.assertEqual(face_matching.load_bank(db, 'known'), [])

    def test_confirmed_unnamed_faces_are_not_reassigned_in_background(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('separated', [0], confirmed=True, image_offset=2)
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('separated')), 1)

    def test_completed_library_regroups_without_loading_or_downloading_a_model(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        with connect(self.library.directory) as db:
            db.execute('INSERT INTO faces_processed SELECT id FROM images')
        with patch('server.faces.FaceEncoder.load') as load:
            self.people.enabled = True
            self.people.worker_lock.acquire()
            self.people._run()
        load.assert_not_called()
        self.assertEqual(len(self.people.members('known')), 2)

    def test_automatic_named_matches_cannot_become_unconfirmed_bridging_anchors(self):
        self.group('known', [0], 'Person', confirmed=True)
        with connect(self.library.directory) as db:
            People._store(db, self.ids[3], appearance(35), [], b'first')
            People._store(db, self.ids[4], appearance(65), [], b'second')
            self.assertEqual(db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[3],)).fetchone()[0], 'known')
            self.assertNotEqual(db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[4],)).fetchone()[0], 'known')

    def test_anonymous_group_cannot_expand_through_an_unbounded_similarity_chain(self):
        self.group('unknown', [0])
        with connect(self.library.directory) as db:
            for index, degrees in enumerate((20, 40, 60), 1):
                People._store(db, self.ids[index], appearance(degrees), [], b'new')
            self.assertEqual(db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[2],)).fetchone()[0], 'unknown')
            self.assertNotEqual(db.execute('SELECT person FROM faces WHERE image_id=?', (self.ids[3],)).fetchone()[0], 'unknown')

    def test_search_can_run_between_faces_in_a_group_photo(self):
        from types import SimpleNamespace

        from server.faces import FaceEncoder
        from server.indexing import InferenceQueue
        queue = InferenceQueue()
        order, workers = [], []
        landmark = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]])
        data = {}
        for stride in (8, 16, 32):
            count = (640 // stride) ** 2
            data[f'cls_{stride}'] = np.zeros((count, 1))
            data[f'obj_{stride}'] = np.zeros((count, 1))
            data[f'bbox_{stride}'] = np.zeros((count, 4))
            data[f'kps_{stride}'] = np.zeros((count, 10))
        for offset in (0, 192):
            index = 8 * 80 + (64 + offset) // 8
            data['cls_8'][index] = data['obj_8'][index] = 1
            data['bbox_8'][index] = [0, 0, math.log(8), math.log(8)]
            data['kps_8'][index] = ((landmark + [offset, 0] - [64 + offset, 64]) / 8).reshape(-1)
        def search():
            with queue.turn(lambda: False, foreground=True):
                order.append('search')
        def recognize(*args):
            self.assertTrue(queue.busy)
            order.append('face')
            if len(order) == 1:
                worker = threading.Thread(target=search)
                workers.append(worker)
                worker.start()
                with queue.condition:
                    self.assertTrue(queue.condition.wait_for(lambda: len(queue.waiters) == 1, timeout=2))
            return [appearance(0)[None, :]]
        encoder = FaceEncoder(self.library.directory / 'unused-models')
        encoder.detector = SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name='input')],
                                          get_outputs=lambda: [SimpleNamespace(name=name) for name in data], run=lambda *args: list(data.values()))
        encoder.recognizer = SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name='input')], run=recognize)
        result = encoder.encode(Image.new('RGB', (640, 640)), resource=queue)
        for worker in workers:
            worker.join(2)
        self.assertEqual(len(result), 2)
        self.assertEqual(order, ['face', 'search', 'face'])

    def test_automatic_grouping_has_its_own_persisted_safe_undo(self):
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        self.people.update({'action': 'name', 'person': 'known', 'name': 'Renamed person'})
        manual = self.people.status()['undo']
        self.people._regroup(lambda: False)
        self.people = People(self.library)
        state = self.people.status()
        self.assertEqual(state['undo'], manual)
        self.assertIsNotNone(state['autoUndo'])
        self.people.update({'action': 'undo', 'automatic': True, 'id': state['autoUndo']['id']})
        self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('split')), 1)
        self.assertEqual(len(self.people.members('known')), 1)
        self.assertIsNone(self.people.status()['autoUndo'])
        self.assertEqual(self.people.status()['undo'], manual)

    def test_automatic_merge_too_large_for_safe_undo_is_left_for_review(self):
        from server import people_history
        self.group('known', [0], 'Person', confirmed=True)
        self.group('split', [2], image_offset=2)
        with patch.object(people_history, 'LIMIT', 1):
            self.people._regroup(lambda: False)
        self.assertEqual(len(self.people.members('known')), 1)
        self.assertEqual(len(self.people.members('split')), 1)
        self.assertIsNone(self.people.status()['autoUndo'])
