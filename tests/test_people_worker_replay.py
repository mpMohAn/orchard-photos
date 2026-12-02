"""Replay the actual People worker with generated images and scripted embeddings.

This checks lifecycle/assignment behavior, not detector or recognition accuracy.
"""
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from server import face_matching
from server.cache import connect
from server.library import Library
from server.semantic import Encoder


class WorkerReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.photos = self.root / 'photos'
        self.photos.mkdir()
        self.calls = []
        self.entered, self.release = threading.Event(), threading.Event()
        self.block = None
        owner = self

        class ScriptedEncoder:
            def __init__(self, directory):
                pass

            def load(self, cancelled, resource=None):
                return not cancelled()

            def encode(self, image, cancelled=lambda: False, resource=None):
                code = image.getpixel((0, 0))[0]
                owner.calls.append(code)
                if code == owner.block:
                    owner.entered.set()
                    if not owner.release.wait(5):
                        raise RuntimeError('Test did not release its controlled inference.')
                if cancelled():
                    raise face_matching.Cancelled
                vector = np.zeros(128, dtype='<f4')
                if code in (1, 2, 5, 6, 7):
                    angle = np.deg2rad({1: 0, 2: 20, 5: 35, 6: 0, 7: 55}[code])
                    vector[:2] = [np.cos(angle), np.sin(angle)]
                else:
                    vector[code - 2] = 1
                # Participate in the real shared admission queue, without a model.
                with resource.turn(cancelled) as active:
                    if not active:
                        raise face_matching.Cancelled
                    found = [(vector, [.1, .1, .4, .5], b'generated-crop')]
                    if code == 6:
                        found.append((vector.copy(), [.6, .1, .9, .5], b'generated-crop'))
                    return found

        self.patcher = patch('server.faces.FaceEncoder', ScriptedEncoder)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.library = Library(self.photos, self.root / 'catalog', Encoder(self.root / 'models'))
        self.addCleanup(self.close)

    def close(self):
        self.release.set()
        self.library.close()
        deadline = time.monotonic() + 5
        while self.library.people.worker_lock.locked() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.library.people.worker_lock.locked(), 'Generated worker leaked beyond test cleanup')

    def add(self, code, filename=None, size=(48, 48)):
        path = self.photos / (filename or f'{code}.png')
        Image.new('RGB', size, (code, code * 20, 30)).save(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def settle(self):
        deadline = time.monotonic() + 5
        while self.library.people.worker_lock.locked() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.library.people.worker_lock.locked(), 'People worker did not finish')
        self.assertNotEqual(self.library.people.state, 'error', self.library.people.error)

    def row(self, image):
        with connect(self.library.directory) as db:
            return db.execute('SELECT id,person FROM faces WHERE image_id=? AND ignored=0', (image,)).fetchone()

    def collection(self, params):
        ids, offset = [], 0
        while True:
            page = self.library.pictures({**params, 'limit': '1', 'offset': str(offset)})
            ids.extend(item['id'] for item in page['items'])
            if not page['hasMore']:
                return set(ids)
            self.assertTrue(page['items'], 'Collection failed to advance')
            offset += len(page['items'])
            self.assertLess(offset, 50)

    def assert_members(self, person, expected):
        self.assertEqual(self.collection({'person': person}), set(expected))
        self.assertEqual(self.collection({'q': 'Person A', 'mode': 'hybrid'}), set(expected))

    def anchor(self):
        image = self.add(1)
        self.library.scan()
        self.library.people.update({'action': 'enable', 'consent': True})
        self.settle()
        person = self.row(image)[1]
        self.library.people.update({'action': 'name', 'person': person, 'name': 'Person A'})
        self.settle()
        return image, person

    def test_incremental_match_merge_undo_restart_and_confirmed_profile(self):
        anchor, person = self.anchor()
        front, profile = self.add(2), self.add(3)
        stranger = self.add(4, 'Person A invitation.png')
        with patch.object(self.library.people, '_photo_matches', wraps=self.library.people._photo_matches) as match:
            self.library.scan()
            self.settle()
        self.assertEqual(match.call_count, 3)
        self.assertEqual(self.row(front)[1], person)
        source = self.row(profile)[1]
        self.assertNotEqual(source, person)
        self.assertNotEqual(self.row(stranger)[1], person)
        self.assert_members(person, [anchor, front])
        result = self.library.people.update({'action': 'match', 'sources': [source], 'target': person})
        self.settle()
        self.assertEqual(result['selectedPerson'], person)
        self.assert_members(person, [anchor, front, profile])
        self.assertNotIn(source, [item['id'] for item in self.library.people.status()['people']])
        undo = self.library.people.status()['undo']['id']
        self.library.people.update({'action': 'undo', 'id': undo})
        self.settle()
        self.assertEqual(self.row(profile)[1], source)
        self.assert_members(person, [anchor, front])
        self.library.people.update({'action': 'match', 'sources': [source], 'target': person})
        self.settle()
        self.library.people.update({'action': 'pause'})
        self.settle()
        self.library.close()
        self.library = Library(self.photos, self.root / 'catalog', Encoder(self.root / 'models'))
        self.assertTrue(self.library.people.paused)
        self.assert_members(person, [anchor, front, profile])
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT state FROM face_decisions WHERE id=?', (self.row(profile)[0],)).fetchone()[0], 'confirmed')
        # Different bytes, same independently scripted profile vector.
        new_profile = self.add(3, 'later-profile.png', size=(49, 48))
        self.library.scan()
        self.library.people.update({'action': 'resume'})
        self.settle()
        self.assertEqual(self.row(new_profile)[1], person)
        self.assert_members(person, [anchor, front, profile, new_profile])

    def test_naming_reconciles_existing_weaker_fragment_via_background_queue(self):
        anchor, fragment = self.add(1), self.add(7)
        self.library.scan()
        self.library.people.update({'action': 'enable', 'consent': True})
        self.settle()
        person, source = self.row(anchor)[1], self.row(fragment)[1]
        self.assertNotEqual(person, source)
        self.library.people.update({'action': 'name', 'person': person, 'name': 'Person A'})
        self.settle()
        self.assertEqual(self.row(fragment)[1], person)
        self.assert_members(person, [anchor, fragment])
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM face_reference_dirty').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM people_group_jobs').fetchone()[0], 0)

    def test_two_detections_in_one_photo_do_not_silently_share_named_identity(self):
        anchor, person = self.anchor()
        group_photo = self.add(6)
        self.library.scan()
        self.settle()
        with connect(self.library.directory) as db:
            groups = [row[0] for row in db.execute('SELECT person FROM faces WHERE image_id=?', (group_photo,))]
        self.assertEqual(len(groups), 2)
        self.assertEqual(len(set(groups)), 2)
        self.assertIn(person, groups)
        self.assert_members(person, [anchor, group_photo])

    def test_pause_discards_inflight_result_and_resume_retries_without_duplicates(self):
        anchor, person = self.anchor()
        self.block = 2
        incoming = self.add(2)
        self.library.scan()
        self.assertTrue(self.entered.wait(3))
        # Reading the gallery must remain possible during controlled inference.
        self.assert_members(person, [anchor])
        self.library.people.update({'action': 'pause'})
        self.release.set()
        self.settle()
        self.assertIsNone(self.row(incoming))
        with connect(self.library.directory) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM faces_processed WHERE image_id=?', (incoming,)).fetchone())
        self.library.people.update({'action': 'resume'})
        self.settle()
        self.assertEqual(self.calls.count(2), 2)
        self.assert_members(person, [anchor, incoming])
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM faces WHERE image_id=?', (incoming,)).fetchone()[0], 1)

    def test_changed_source_is_not_committed_and_rescan_recovers(self):
        anchor, person = self.anchor()
        self.library.people.update({'action': 'pause'})
        incoming = self.add(2)
        self.library.scan()
        Image.new('RGB', (49, 48), (2, 40, 30)).save(self.photos / '2.png')
        self.library.people.update({'action': 'resume'})
        self.settle_error()
        self.assertIsNone(self.row(incoming))
        self.assert_members(person, [anchor])
        self.library.people.update({'action': 'pause'})
        self.library.scan()
        replacement = hashlib.sha256((self.photos / '2.png').read_bytes()).hexdigest()
        self.library.people.update({'action': 'resume'})
        self.settle()
        self.assert_members(person, [anchor, replacement])

    def settle_error(self):
        deadline = time.monotonic() + 5
        while self.library.people.worker_lock.locked() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.library.people.worker_lock.locked())
        self.assertEqual(self.library.people.state, 'error')
