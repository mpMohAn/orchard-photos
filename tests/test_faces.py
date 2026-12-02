from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from server.cache import connect
from server.faces import People
from server.library import Library
from server.semantic import Encoder


class PeopleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.photos = self.root / 'photos'
        self.photos.mkdir()
        for index, colour in enumerate(('red', 'blue', 'green')):
            Image.new('RGB', (48, 48), colour).save(self.photos / f'{index}.png')
        self.library = Library(self.photos, self.root / 'catalog', Encoder(self.root / 'models'))
        self.library.scan()
        self.addCleanup(self.library.close)
        self.people = self.library.people
        self.ids = [item['id'] for item in self.library.pictures({})['items']]
        self.vector = np.eye(1, 128, dtype='<f4').reshape(-1)

    def seed(self):
        with connect(self.library.directory) as db:
            People._store(db, self.ids[0], self.vector, [0, 0, 1, 1], b'crop')
            People._store(db, self.ids[1], self.vector, [0, 0, 1, 1], b'crop')
            People._store(db, self.ids[2], np.roll(self.vector, 1), [0, 0, 1, 1], b'crop')

    def test_off_by_default_and_requires_explicit_consent(self):
        self.assertFalse(self.people.status()['enabled'])
        with self.assertRaises(ValueError):
            self.people.update({'action': 'enable'})
        self.assertEqual(self.people.status()['processed'], 0)
        self.assertFalse((self.root / 'models/faces').exists())

    def test_person_gallery_and_name_filter_include_similar_photos(self):
        self.seed()
        person = self.people.status()['people'][0]['id']
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        with connect(self.library.directory) as db:
            db.executemany('INSERT INTO image_groups(image_id,group_id,score) VALUES (?,?,?)',
                           [(image_id, self.ids[0], 1) for image_id in self.ids[:2]])
        self.library.revision += 1
        self.assertEqual(self.library.pictures({})['total'], 2)
        for params in ({'person': person}, {'q': 'person:"Family"', 'mode': 'hybrid'}):
            with self.subTest(params=params):
                result = self.library.pictures(params)
                self.assertEqual(result['total'], 2)
                self.assertEqual({row['id'] for row in result['items']}, set(self.ids[:2]))
                first = self.library.pictures({**params, 'limit': '1'})
                second = self.library.pictures({**params, 'limit': '1', 'offset': '1'})
                self.assertTrue(first['hasMore'])
                self.assertFalse(second['hasMore'])
                self.assertNotEqual(first['items'][0]['id'], second['items'][0]['id'])

    def test_saved_name_search_excludes_text_and_visual_matches(self):
        self.seed()
        person = self.people.status()['people'][0]['id']
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        with connect(self.library.directory) as db:
            db.execute('UPDATE files SET path=? WHERE image_id=?', ('Family invitation.png', self.ids[2]))
        self.library.revision += 1
        with patch.object(self.library.semantic, 'search', side_effect=AssertionError('Person searches must use assigned faces')):
            for query in ('Family', ' family ', 'Ｆａｍｉｌｙ'):
                for mode in ('name', 'hybrid', 'visual'):
                    with self.subTest(query=query, mode=mode):
                        result = self.library.pictures({'q': query, 'mode': mode})
                        self.assertEqual({row['id'] for row in result['items']}, set(self.ids[:2]))
        text = self.library.pictures({'q': 'name:Family', 'mode': 'name'})
        self.assertEqual([row['id'] for row in text['items']], [self.ids[2]])
        self.people.update({'action': 'ignore', 'face': self.people.members(person)[0]['id']})
        self.assertEqual(self.library.pictures({'q': 'Family', 'mode': 'hybrid'})['total'], 1)

    def test_merge_requires_a_named_destination(self):
        self.seed()
        groups = self.people.status()['people']
        with self.assertRaisesRegex(ValueError, 'named person'):
            self.people.update({'action': 'merge', 'source': groups[0]['id'], 'target': groups[1]['id']})
        self.assertEqual(len(self.people.status()['people']), 2)

    def test_groups_persist_and_names_filter_photos(self):
        self.seed()
        groups = self.people.status()['people']
        self.assertEqual([person['photos'] for person in groups], [2, 1])
        self.people.update({'action': 'name', 'person': groups[0]['id'], 'name': 'Family'})
        self.assertEqual(People(self.library).status()['people'][0]['name'], 'Family')
        self.assertEqual(self.library.pictures({'person': groups[0]['id']})['total'], 2)
        self.assertEqual(self.library.pictures({'q': 'person:"Family"', 'mode': 'hybrid'})['total'], 2)

    def test_manual_merge_separate_and_ignore_leave_originals_intact(self):
        self.seed()
        groups = self.people.status()['people']
        self.people.update({'action': 'name', 'person': groups[0]['id'], 'name': 'Family'})
        result = self.people.update({'action': 'merge', 'source': groups[1]['id'], 'target': groups[0]['id']})
        self.assertEqual(result['selectedPerson'], groups[0]['id'])
        self.assertEqual(result['people'][0]['name'], 'Family')
        self.assertEqual(result['people'][0]['photos'], 3)
        self.assertEqual(self.library.pictures({'person': groups[0]['id']})['total'], 3)
        face = self.people.members(groups[0]['id'])[0]['id']
        self.people.update({'action': 'separate', 'face': face})
        self.assertEqual(len(self.people.status()['people']), 2)
        self.assertEqual(self.library.pictures({'person': groups[0]['id']})['total'], 2)
        self.people.update({'action': 'ignore', 'face': face})
        self.assertIsNone(self.people.crop(face))
        self.assertEqual(len(list(self.photos.glob('*.png'))), 3)

    def test_clear_requires_confirmation_and_erases_face_data(self):
        self.seed()
        with self.assertRaises(ValueError):
            self.people.update({'action': 'clear'})
        self.people.update({'action': 'clear', 'confirmed': True})
        self.assertEqual(self.people.status()['people'], [])
        self.assertFalse(self.people.status()['enabled'])
        self.assertEqual(self.library.pictures({})['total'], 3)

    def test_pause_and_clear_prevent_in_flight_results_from_reappearing(self):
        entered, release = threading.Event(), threading.Event()
        vector = self.vector

        class FakeEncoder:
            def __init__(self, directory):
                pass

            def load(self, cancelled, resource=None):
                return True

            def encode(self, image, **kwargs):
                entered.set()
                release.wait(3)
                return [(vector, [0, 0, 1, 1], b'crop')]

        with patch('server.faces.FaceEncoder', FakeEncoder):
            self.people.update({'action': 'enable', 'consent': True})
            self.assertTrue(entered.wait(3))
            self.people.update({'action': 'clear', 'confirmed': True})
            release.set()
            deadline = time.monotonic() + 3
            while self.people.worker_lock.locked() and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertFalse(self.people.worker_lock.locked())
        self.assertEqual(self.people.status()['processed'], 0)
        self.assertEqual(self.people.status()['people'], [])

    def test_different_faces_in_the_same_photo_stay_separate(self):
        with connect(self.library.directory) as db:
            People._store(db, self.ids[0], self.vector, [0, 0, .5, 1], b'first')
            People._store(db, self.ids[0], self.vector, [.5, 0, 1, 1], b'second')
        self.assertEqual(len(self.people.status()['people']), 2)

    def test_model_version_change_preserves_groups_until_confirmed_clear(self):
        self.seed()
        with connect(self.library.directory) as db:
            db.execute('UPDATE people_settings SET version=?', ('older-model',))
        people = People(self.library)
        self.assertFalse(people.status()['enabled'])
        self.assertEqual(len(people.status()['people']), 2)
        with self.assertRaises(ValueError):
            people.update({'action': 'enable', 'consent': True})
        people.update({'action': 'clear', 'confirmed': True})
        self.assertTrue(people.compatible)
        self.assertEqual(people.status()['people'], [])

    def test_face_can_be_assigned_to_existing_person_or_new_name(self):
        self.seed()
        groups = self.people.status()['people']
        face = self.people.members(groups[0]['id'])[0]['id']
        with self.assertRaises(ValueError):
            self.people.update({'action': 'assign', 'face': face, 'person': 'missing'})
        self.people.update({'action': 'assign', 'face': face, 'person': groups[1]['id']})
        self.assertIn(face, [item['id'] for item in self.people.members(groups[1]['id'])])
        result = self.people.update({'action': 'assign', 'face': face, 'name': 'New person'})
        named = next(item for item in result['people'] if item['name'] == 'New person')
        self.assertEqual(self.people.members(named['id'])[0]['id'], face)
        self.assertEqual(self.library.pictures({'q': 'person:"New person"'})['total'], 1)

    def test_naming_does_not_restart_model_loading(self):
        self.seed()
        person = self.people.status()['people'][0]['id']
        with patch.object(self.people, 'start') as start:
            self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        start.assert_not_called()


    def test_names_sort_alphabetically_before_unnamed_groups(self):
        self.seed()
        first = self.people.status()['people'][0]['id']
        face = self.people.members(first)[0]['id']
        self.people.update({'action': 'separate', 'face': face})
        groups = self.people.status()['people']
        self.people.update({'action': 'name', 'person': groups[0]['id'], 'name': 'Zoe'})
        self.people.update({'action': 'name', 'person': groups[1]['id'], 'name': 'amy'})
        self.assertEqual([person['name'] for person in self.people.status()['people']], ['amy', 'Zoe', ''])

    def test_reusing_a_name_combines_groups_and_returns_the_selected_identity(self):
        self.seed()
        groups = self.people.status()['people']
        target = groups[0]['id']
        self.people.update({'action': 'name', 'person': target, 'name': 'Mom'})
        result = self.people.update({'action': 'name', 'person': groups[1]['id'], 'name': '  mom  '})
        self.assertEqual(result['selectedPerson'], target)
        self.assertEqual([(person['name'], person['photos']) for person in result['people']], [('Mom', 3)])
        self.assertTrue(all(face['name'] == 'Mom' and face['person'] == target for face in self.people.members(target)))
        self.assertEqual(People(self.library).status()['people'][0]['photos'], 3)

    def test_naming_from_a_face_can_apply_to_its_whole_group(self):
        self.seed()
        group = self.people.status()['people'][0]['id']
        face = self.people.members(group)[0]['id']
        result = self.people.update({'action': 'assign', 'face': face, 'name': 'Family', 'scope': 'group'})
        self.assertEqual(result['selectedPerson'], group)
        self.assertEqual(self.library.pictures({'q': 'person:Family'})['total'], 2)
        self.assertTrue(all(face['name'] == 'Family' for face in self.people.members(group)))

    def test_matching_an_unnamed_group_collects_all_its_photos(self):
        self.seed()
        groups = self.people.status()['people']
        source, target = groups[0]['id'], groups[1]['id']
        self.people.update({'action': 'name', 'person': target, 'name': 'Mom'})
        face = self.people.members(source)[0]['id']
        result = self.people.update({'action': 'assign', 'face': face, 'person': target, 'scope': 'group'})
        self.assertEqual(result['selectedPerson'], target)
        self.assertEqual(len(result['people']), 1)
        self.assertEqual(self.library.pictures({'person': target})['total'], 3)

    def test_renaming_keeps_manually_separated_faces_separate(self):
        self.seed()
        group = self.people.status()['people'][0]['id']
        self.people.update({'action': 'name', 'person': group, 'name': 'Mom'})
        face = self.people.members(group)[0]['id']
        self.people.update({'action': 'separate', 'face': face})
        self.people.update({'action': 'name', 'person': group, 'name': 'Mom'})
        self.assertEqual(len(self.people.members(group)), 1)
        self.assertEqual(len(self.people.status()['people']), 3)
