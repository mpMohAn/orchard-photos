from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from server.documents import OTHER, PAPERWORK, text_features
from server.indexing import InferenceQueue
from server.semantic import Encoder


class ResourceOrderTests(unittest.TestCase):
    def test_document_prompt_generation_waits_without_holding_encoder_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            queue, lock = InferenceQueue(), threading.RLock()
            encoder = SimpleNamespace(cache=Path(temporary), inference=queue, lock=lock,
                                      features=lambda **kwargs: np.tile([1., 0.], (len(PAPERWORK) + len(OTHER), 1)))
            results = []
            with queue.turn(lambda: False):
                worker = threading.Thread(target=lambda: results.append(text_features(encoder, 'generated', 2)))
                worker.start()
                with queue.condition:
                    self.assertTrue(queue.condition.wait_for(lambda: len(queue.waiters) == 1, timeout=2))
                acquired = lock.acquire(blocking=False)
                self.assertTrue(acquired)
                if acquired:
                    lock.release()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(results), 1)

    def test_first_model_download_does_not_occupy_compute_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            encoder = Encoder(Path(temporary))
            observed = []
            def downloading():
                observed.append(encoder.inference.busy)
                raise RuntimeError('Generated offline failure')
            with patch.object(encoder, 'downloaded', return_value=False), patch.object(encoder, '_fetch', side_effect=downloading):
                with self.assertRaisesRegex(RuntimeError, 'Generated offline'):
                    encoder.load()
            self.assertEqual(observed, [False])
            self.assertFalse(encoder.inference.busy)
            self.assertIsNone(encoder.activity)
