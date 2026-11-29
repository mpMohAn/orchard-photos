from pathlib import Path
import tempfile
import threading
import unittest

from server.indexing import IndexingControls


class IndexingControlTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'indexing.json'
        self.controls = IndexingControls(self.path)

    def test_pause_and_cpu_setting_survive_restart(self):
        self.controls.update({'paused': True, 'threads': 2})
        reopened = IndexingControls(self.path)
        self.assertEqual(reopened.status(), {'paused': True, 'threads': 2})

    def test_invalid_requests_do_not_change_settings(self):
        for value in ({'paused': 'true'}, {'threads': True}, {'threads': -1}, {'threads': 65}, {'other': 1}, {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.controls.update(value)
        self.assertFalse(self.path.exists())

    def test_corrupt_settings_do_not_prevent_launch(self):
        self.path.write_text('not json')
        self.assertEqual(IndexingControls(self.path).status(), {'paused': False, 'threads': 0})

    def test_pause_blocks_work_until_resume(self):
        self.controls.update({'paused': True})
        completed = threading.Event()
        worker = threading.Thread(target=lambda: (self.controls.checkpoint(lambda: False), completed.set()))
        worker.start()
        try:
            self.assertFalse(completed.wait(.15))
            self.controls.update({'paused': False})
            self.assertTrue(completed.wait(2))
        finally:
            self.controls.update({'paused': False})
            worker.join(2)

    def test_shutdown_interrupts_a_paused_worker(self):
        self.controls.update({'paused': True})
        cancelled = threading.Event()
        result = []
        worker = threading.Thread(target=lambda: result.append(self.controls.checkpoint(cancelled.is_set)))
        worker.start()
        cancelled.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, [False])


class InferenceAdmissionTests(unittest.TestCase):
    def queued(self, resource, count):
        with resource.condition:
            self.assertTrue(resource.condition.wait_for(lambda: len(resource.waiters) == count, timeout=2))

    def test_interactive_search_precedes_waiting_background_work(self):
        from server.indexing import InferenceQueue
        resource = InferenceQueue()
        order = []
        def work(label, foreground=False):
            with resource.turn(lambda: False, foreground=foreground) as active:
                if active:
                    order.append(label)
        with resource.turn(lambda: False):
            background = threading.Thread(target=work, args=('background',))
            background.start()
            self.queued(resource, 1)
            foreground = threading.Thread(target=work, args=('search', True))
            foreground.start()
            self.queued(resource, 2)
        for worker in (background, foreground):
            worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertEqual(order, ['search', 'background'])

    def test_background_is_not_starved_by_continuous_searches(self):
        from server.indexing import InferenceQueue
        resource = InferenceQueue()
        order = []
        workers = []
        def work(label, foreground):
            with resource.turn(lambda: False, foreground=foreground):
                order.append(label)
        with resource.turn(lambda: False):
            for index in range(6):
                worker = threading.Thread(target=work, args=(index, index != 0))
                workers.append(worker)
                worker.start()
                self.queued(resource, index + 1)
        for worker in workers:
            worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertEqual(order[:4], [1, 2, 3, 4])
        self.assertEqual(order[4:], [0, 5])

    def test_cancelled_library_does_not_block_other_work(self):
        from server.indexing import InferenceQueue
        resource = InferenceQueue()
        cancelled = threading.Event()
        result = []
        def wait():
            with resource.turn(cancelled.is_set) as active:
                result.append(active)
        with resource.turn(lambda: False):
            worker = threading.Thread(target=wait)
            worker.start()
            self.queued(resource, 1)
            cancelled.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertEqual(result, [False])
        with resource.turn(lambda: False, foreground=True) as active:
            self.assertTrue(active)

    def test_nested_model_load_does_not_release_the_outer_compute_turn(self):
        from server.indexing import InferenceQueue
        resource = InferenceQueue()
        with resource.turn(lambda: False, foreground=True):
            with resource.turn(lambda: False) as active:
                self.assertTrue(active)
            self.assertTrue(resource.busy)
        self.assertFalse(resource.busy)
        self.assertIsNone(resource.owner)
