import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

from server.cache import connect
from server.faces import People
from server.library import Library
from server.semantic import Encoder


class FaceGroupingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.photos = self.root / 'photos'
        self.photos.mkdir()
        for index, colour in enumerate(('red', 'blue', 'green')):
            Image.new('RGB', (32, 32), colour).save(self.photos / f'{index}.png')
        self.library = Library(self.photos, self.root / 'catalog', Encoder(self.root / 'models'))
        self.library.scan()
        self.addCleanup(self.library.close)
        self.people = self.library.people
        self.ids = [row['id'] for row in self.library.pictures({})['items']]
        self.front = np.eye(1, 128, dtype='<f4').reshape(-1)
        self.profile = np.roll(self.front, 1)

    def group(self, entries, name=''):
        person = secrets.token_hex(8)
        with connect(self.library.directory) as db:
            db.execute('INSERT INTO people VALUES (?,?)', (person, name))
            for photo, vector in entries:
                db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)',
                           (secrets.token_hex(12), photo, person, '[0,0,1,1]', vector.astype('<f4').tobytes(), b'crop'))
        self.library.revision += 1
        return person

    def candidates(self, person):
        return [item['id'] for item in self.people.suggestions(person)['items']]

    def test_chunked_scores_match_the_full_matrix_at_batch_boundaries(self):
        random = np.random.default_rng(42)
        features = random.normal(size=(129, 128)).astype('f4')
        references = random.normal(size=(257, 128)).astype('f4')
        features /= np.linalg.norm(features, axis=1, keepdims=True)
        references /= np.linalg.norm(references, axis=1, keepdims=True)
        np.testing.assert_allclose(People._similarities(features, references),
                                   (features @ references.T).max(axis=1), atol=1e-6)

    def test_new_photo_uses_every_exemplar_of_a_merged_identity(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        side = self.group([(self.ids[1], self.profile)])
        self.people.update({'action': 'merge', 'source': side, 'target': person})
        with connect(self.library.directory) as db:
            People._store(db, self.ids[2], self.profile, [0, 0, 1, 1], b'crop')
        self.assertEqual(len(self.people.members(person)), 3)

    def test_multiple_exemplars_of_one_identity_do_not_create_false_ambiguity(self):
        person = self.group([(self.ids[0], self.front), (self.ids[1], self.front)], 'Family')
        with connect(self.library.directory) as db:
            People._store(db, self.ids[2], self.front, [0, 0, 1, 1], b'crop')
        self.assertEqual(len(self.people.members(person)), 3)

    def test_ambiguous_named_identities_are_never_suggested(self):
        person = self.group([(self.ids[0], self.front)], 'One')
        self.group([(self.ids[2], self.front)], 'Two')
        self.group([(self.ids[1], self.front)])
        self.assertEqual(self.candidates(person), [])

    def test_existing_split_is_only_searchable_after_confirmation(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        split = self.group([(self.ids[1], self.front)])
        self.assertEqual(self.candidates(person), [split])
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 1)
        result = self.people.update({'action': 'match', 'target': person, 'sources': [split]})
        self.assertEqual(result['selectedPerson'], person)
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 2)
        self.assertEqual(self.candidates(person), [])

    def test_mixed_and_same_photo_groups_are_excluded(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        self.group([(self.ids[1], self.front), (self.ids[2], self.profile)])
        self.group([(self.ids[0], self.front)])
        self.assertEqual(self.candidates(person), [])

    def test_rejection_survives_reopening_and_separating_the_group(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        split = self.group([(self.ids[1], self.front), (self.ids[2], self.front)])
        self.people.update({'action': 'reject', 'target': person, 'sources': [split]})
        self.assertEqual(People(self.library).suggestions(person)['items'], [])
        face = self.people.members(split)[0]['id']
        self.people.update({'action': 'separate', 'face': face})
        self.assertEqual(self.candidates(person), [])

    def test_manual_separation_is_respected_but_explicit_merge_can_override(self):
        person = self.group([(self.ids[0], self.front), (self.ids[1], self.front)], 'Family')
        face = self.people.members(person)[0]['id']
        result = self.people.update({'action': 'separate', 'face': face})
        split = next(group['id'] for group in result['people'] if group['id'] != person)
        self.assertEqual(self.candidates(person), [])
        self.people.update({'action': 'merge', 'source': split, 'target': person})
        self.assertEqual(len(self.people.members(person)), 2)

    def test_batch_validation_is_atomic_when_a_suggestion_was_renamed(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        first = self.group([(self.ids[1], self.front)])
        changed = self.group([(self.ids[2], self.front)])
        self.people.update({'action': 'name', 'person': changed, 'name': 'Someone else'})
        with self.assertRaisesRegex(ValueError, 'group changed'):
            self.people.update({'action': 'match', 'target': person, 'sources': [first, changed]})
        self.assertEqual(len(self.people.members(person)), 1)
        self.assertEqual(len(self.people.members(first)), 1)

    def test_invalid_vectors_do_not_enter_suggestions(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        self.group([(self.ids[1], np.zeros(128))])
        self.group([(self.ids[1], np.full(128, np.nan))])
        self.group([(self.ids[1], np.ones(127))])
        self.assertEqual(self.candidates(person), [])

    def test_successful_name_is_durable_after_immediate_process_exit(self):
        person = self.group([(self.ids[0], self.front)], 'Before')
        script = '''
import os, sys
from pathlib import Path
from server.library import Library
from server.semantic import Encoder
root = Path(sys.argv[1])
library = Library(root / 'photos', root / 'catalog', Encoder(root / 'models'))
library.people.update({'action': 'name', 'person': sys.argv[2], 'name': 'Saved immediately'})
os._exit(0)
'''
        subprocess.run([sys.executable, '-B', '-c', script, str(self.root), person], check=True, timeout=15)
        self.assertEqual(self.library.pictures({'q': 'Saved immediately'})['total'], 1)
        self.assertEqual(self.people.status()['people'][0]['name'], 'Saved immediately')

    def test_confirmed_clear_also_removes_persisted_rejections(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        split = self.group([(self.ids[1], self.front)])
        self.people.update({'action': 'reject', 'target': person, 'sources': [split]})
        self.people.update({'action': 'clear', 'confirmed': True})
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM people_separations').fetchone()[0], 0)
        self.assertEqual(self.people.status()['people'], [])

    def test_names_merges_rejections_and_search_survive_a_fresh_process(self):
        person = self.group([(self.ids[0], self.front)], 'José Family')
        match = self.group([(self.ids[1], self.front)])
        rejected = self.group([(self.ids[2], self.front)])
        self.people.update({'action': 'reject', 'target': person, 'sources': [rejected]})
        self.people.update({'action': 'match', 'target': person, 'sources': [match]})
        script = '''
import json, sys
from pathlib import Path
from server.library import Library
from server.semantic import Encoder
root = Path(sys.argv[1])
library = Library(root / 'photos', root / 'catalog', Encoder(root / 'models'))
print(json.dumps({'people': [(p['name'], p['photos']) for p in library.people.status()['people'] if p['name']],
                  'search': library.pictures({'q': 'JOSÉ FAMILY', 'mode': 'hybrid'})['total'],
                  'explicit': library.pictures({'q': 'person:"JOSÉ FAMILY"'})['total'],
                  'suggestions': library.people.suggestions(sys.argv[2])['total']}))
library.close()
'''
        output = subprocess.check_output([sys.executable, '-B', '-c', script, str(self.root), person], text=True, timeout=15)
        result = json.loads(output)
        self.assertEqual(result, {'people': [['José Family', 2]], 'search': 2, 'explicit': 2, 'suggestions': 0})

    def test_suggestion_pages_and_duplicate_batch_ids_preserve_all_photos(self):
        for index in range(26):
            Image.new('RGB', (32, 32), (index, 20, 50)).save(self.photos / f'extra-{index}.png')
        self.library.scan()
        ids = [row['id'] for row in self.library.pictures({})['items']]
        person = self.group([(ids[0], self.front)], 'Family')
        for photo in ids[1:]:
            self.group([(photo, self.front)])
        before = self.people.suggestions(person)
        self.assertEqual(len(before['items']), 24)
        self.assertEqual(before['total'], len(ids) - 1)
        self.people.update({'action': 'match', 'target': person, 'sources': [item['id'] for item in before['items']]})
        remaining = self.people.suggestions(person)
        source = remaining['items'][0]['id']
        self.people.update({'action': 'match', 'target': person, 'sources': [source, source]})
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 26)
        self.assertEqual(self.people.suggestions(person)['total'], len(ids) - 26)

    def undo_latest(self):
        return self.people.update({'action': 'undo', 'id': self.people.status()['undo']['id']})

    def test_decision_migration_keeps_legacy_assignments_and_restart(self):
        person = self.group([(self.ids[0], self.front)], 'Saved')
        face = self.people.members(person)[0]
        self.assertEqual(face['decision'], 'saved')
        self.people.update({'action': 'name', 'person': person, 'name': 'Renamed'})
        self.people = People(self.library)
        self.assertEqual(self.people.members(person)[0]['decision'], 'confirmed')
        self.assertEqual(self.people.members(person)[0]['id'], face['id'])
        self.undo_latest()
        self.assertEqual(self.people.members(person)[0]['decision'], 'saved')
        self.assertEqual(self.people.members(person)[0]['name'], 'Saved')

    def test_undo_merge_restores_groups_and_exact_search(self):
        target = self.group([(self.ids[0], self.front)], 'Family')
        source = self.group([(self.ids[1], self.front)])
        self.people.update({'action': 'match', 'target': target, 'sources': [source]})
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 2)
        decisions = {row['image_id']: row['decision'] for row in self.people.members(target)}
        self.assertEqual(decisions[self.ids[0]], 'saved')
        self.assertEqual(decisions[self.ids[1]], 'confirmed')
        self.undo_latest()
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 1)
        self.assertEqual(len(self.people.members(source)), 1)

    def test_undo_ignore_restores_artifacts_and_separate_restores_constraints(self):
        person = self.group([(self.ids[0], self.front), (self.ids[1], self.front)], 'Family')
        face = self.people.members(person)[0]['id']
        self.people.update({'action': 'ignore', 'face': face})
        self.assertIsNone(self.people.crop(face))
        self.undo_latest()
        self.assertEqual(self.people.crop(face), b'crop')
        self.people.update({'action': 'separate', 'face': face})
        self.undo_latest()
        self.assertEqual(len(self.people.members(person)), 2)
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM people_separations').fetchone()[0], 0)

    def test_undo_refuses_new_background_members_atomically(self):
        person = self.group([(self.ids[0], self.front)])
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        with connect(self.library.directory) as db:
            self.people._store(db, self.ids[1], self.front, [0, 0, 1, 1], b'new')
        self.assertEqual(self.people.members(person)[1]['decision'], 'automatic')
        with self.assertRaisesRegex(ValueError, 'newer work'):
            self.undo_latest()
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 2)
        self.assertIsNotNone(self.people.status()['undo'])

    def test_unrelated_changes_allow_undo_but_stale_command_does_not(self):
        person = self.group([(self.ids[0], self.front)])
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        old = self.people.status()['undo']['id']
        other = self.group([(self.ids[1], self.profile)])
        self.undo_latest()
        self.assertEqual(len(self.people.members(other)), 1)
        self.people.update({'action': 'name', 'person': person, 'name': 'Again'})
        with self.assertRaisesRegex(ValueError, 'latest correction changed'):
            self.people.update({'action': 'undo', 'id': old})
        self.assertEqual(self.people.members(person)[0]['name'], 'Again')

    def test_not_sure_survives_restart_without_rejecting_and_reconsiders_evidence(self):
        target = self.group([(self.ids[0], self.front)], 'Family')
        source = self.group([(self.ids[1], self.front)])
        self.assertEqual(self.candidates(target), [source])
        self.people.update({'action': 'defer', 'target': target, 'sources': [source]})
        self.people = People(self.library)
        self.assertEqual(self.candidates(target), [])
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM people_separations').fetchone()[0], 0)
        self.group([(self.ids[2], self.profile)])
        self.assertEqual(self.candidates(target), [])
        self.undo_latest()
        self.assertEqual(self.candidates(target), [source])
        self.people.update({'action': 'defer', 'target': target, 'sources': [source]})
        with connect(self.library.directory) as db:
            db.execute('UPDATE faces SET vector=? WHERE person=?', ((self.front * .99).tobytes(), source))
        self.assertEqual(self.candidates(target), [source])

    def test_clear_erases_history_decisions_and_deferred_artifacts(self):
        person = self.group([(self.ids[0], self.front)])
        face = self.people.members(person)[0]['id']
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        self.people.update({'action': 'ignore', 'face': face})
        self.people.update({'action': 'clear', 'confirmed': True})
        self.assertIsNone(self.people.status()['undo'])
        with connect(self.library.directory) as db:
            for table in ('face_decisions', 'people_history', 'people_deferred'):
                self.assertEqual(db.execute(f'SELECT count(*) FROM {table}').fetchone()[0], 0)

    def test_history_is_bounded_and_group_move_does_not_copy_embeddings(self):
        person = self.group([(self.ids[0], self.front)])
        for index in range(25):
            self.people.update({'action': 'name', 'person': person, 'name': f'Person {index}'})
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM people_history').fetchone()[0], 20)
            payload = db.execute('SELECT payload FROM people_history ORDER BY id DESC LIMIT 1').fetchone()[0]
            self.assertNotIn('artifacts', payload)
            self.assertNotIn(self.front.tobytes().hex().upper(), payload)

    def test_old_schema_migration_does_not_invent_confirmation_or_reassign(self):
        person = self.group([(self.ids[0], self.front)], 'Family')
        original = self.people.members(person)[0]
        with connect(self.library.directory) as db:
            for table in ('face_decisions', 'people_deferred', 'people_history'):
                db.execute(f'DROP TABLE {table}')
        migrated = People(self.library)
        self.assertEqual(migrated.members(person)[0], original)
        self.assertIsNone(migrated.status()['undo'])

    def test_undo_detects_changed_vectors_and_missing_photos(self):
        person = self.group([(self.ids[0], self.front)])
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        with connect(self.library.directory) as db:
            db.execute('UPDATE faces SET vector=? WHERE person=?', (self.profile.tobytes(), person))
        with self.assertRaisesRegex(ValueError, 'newer work'):
            self.undo_latest()
        with connect(self.library.directory) as db:
            db.execute('UPDATE faces SET vector=? WHERE person=?', (self.front.tobytes(), person))
            db.execute('DELETE FROM images WHERE id=?', (self.ids[0],))
        with self.assertRaisesRegex(ValueError, 'newer work|original photo'):
            self.people.update({'action': 'undo', 'id': self.people.status()['undo']['id']})

    def test_failed_batch_is_atomic_and_rejection_can_be_undone(self):
        target = self.group([(self.ids[0], self.front)], 'Family')
        source = self.group([(self.ids[1], self.front)])
        with self.assertRaises(ValueError):
            self.people.update({'action': 'match', 'target': target, 'sources': [source, 'missing']})
        self.assertEqual(self.library.pictures({'q': 'Family'})['total'], 1)
        self.assertIsNone(self.people.status()['undo'])
        self.people.update({'action': 'reject', 'target': target, 'sources': [source]})
        self.assertEqual(self.candidates(target), [])
        self.undo_latest()
        self.assertEqual(self.candidates(target), [source])

    def test_undo_confirmation_restores_automatic_provenance(self):
        with connect(self.library.directory) as db:
            self.people._store(db, self.ids[0], self.front, [0, 0, 1, 1], b'crop')
            person = db.execute('SELECT person FROM faces').fetchone()[0]
        self.people.update({'action': 'name', 'person': person, 'name': 'Family'})
        self.assertEqual(self.people.members(person)[0]['decision'], 'confirmed')
        self.undo_latest()
        self.assertEqual(self.people.members(person)[0]['decision'], 'automatic')

    def test_undo_refreshed_deferral_restores_previous_evidence(self):
        target = self.group([(self.ids[0], self.front)], 'Family')
        source = self.group([(self.ids[1], self.front)])
        self.people.update({'action': 'defer', 'target': target, 'sources': [source]})
        with connect(self.library.directory) as db:
            original = db.execute('SELECT evidence FROM people_deferred').fetchone()[0]
            db.execute('UPDATE faces SET vector=? WHERE person=?', ((self.front * .99).tobytes(), source))
        self.people.update({'action': 'defer', 'target': target, 'sources': [source]})
        self.undo_latest()
        with connect(self.library.directory) as db:
            self.assertEqual(db.execute('SELECT evidence FROM people_deferred').fetchone()[0], original)
