from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np

from server.cache import connect
from server.documents import OTHER, PAPERWORK, classify
from server.library import Library
from server.semantic import MODEL, Encoder


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'photos').mkdir()
        self.library = Library(root / 'photos', root / 'data', Encoder(root / 'models'))
        self.addCleanup(self.library.close)
        self.semantic = self.library.semantic
        prompts = np.zeros((len(PAPERWORK) + len(OTHER), 3), dtype=np.float32)
        prompts[:len(PAPERWORK), 0] = 1
        prompts[len(PAPERWORK):, 1] = 1
        self.semantic.encoder.features = Mock(return_value=prompts)
        self.prompts = prompts

    def seed(self, key, vector):
        image = f'{key:064x}'
        with connect(self.library.directory) as db:
            db.execute('INSERT INTO images VALUES (?,?,?,?,?,?,?)', (image, 32, 32, 'image/png', 100, None, None))
            db.execute('INSERT INTO files VALUES (?,?,?,?,?,?,?)', (f'{key}.png', '', image, 100, 0, '2026-11-26T00:00:00Z', None))
            db.execute('INSERT INTO semantic_embeddings VALUES (?,?,?)', (image, MODEL, np.array(vector, dtype='<f4').tobytes()))
        return image

    def test_cached_classification_refreshes_for_new_and_removed_photos(self):
        first = self.seed(1, [.3, .1, .9])
        self.seed(2, [.1, .3, .9])
        self.assertEqual(self.semantic.documents(), [first])
        self.assertEqual(self.semantic.documents(), [first])
        self.semantic.encoder.features.assert_called_once_with(text=[*PAPERWORK, *OTHER])
        second = self.seed(3, [.4, .1, .8])
        self.assertEqual(self.semantic.documents(), [first, second])
        with connect(self.library.directory) as db:
            db.execute('DELETE FROM images WHERE id=?', (first,))
        self.assertEqual(self.semantic.documents(), [second])
        self.assertEqual(self.semantic.encoder.features.call_count, 1)

    def test_empty_index_does_not_load_models(self):
        self.assertEqual(self.semantic.documents(), [])
        self.semantic.encoder.features.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'not set up'):
            self.library.pictures({'category': 'documents'})

    def test_paperwork_must_outscore_non_documents_and_clear_absolute_floor(self):
        rows = np.array([[.3, .1, .9], [.2, .3, .9], [.2, .199, .9], [.08, 0, .99], [np.nan, 0, 0]])
        self.assertEqual(classify(rows, self.prompts), [0])
        self.assertEqual(classify(np.tile(rows, (100, 1)), self.prompts), list(range(0, 500, 5)))

    def test_collection_excludes_non_documents_and_does_not_hide_group_members(self):
        first = self.seed(1, [.3, .1, .9])
        second = self.seed(2, [.4, .1, .8])
        self.seed(3, [.1, .3, .9])
        with connect(self.library.directory) as db:
            db.executemany('INSERT INTO image_groups VALUES (?,?,?)', [(first, first, 1), (second, first, .9)])
        one = self.library.pictures({'category': 'documents', 'limit': '1'})
        two = self.library.pictures({'category': 'documents', 'limit': '1', 'offset': '1'})
        self.assertEqual(one['total'], 2)
        self.assertTrue(one['hasMore'])
        self.assertFalse(two['hasMore'])
        self.assertEqual({one['items'][0]['id'], two['items'][0]['id']}, {first, second})
        self.assertEqual(self.library.pictures({'category': 'documents', 'q': '2.png'})['total'], 1)
