import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

from server.cache import connect
from server.scanner import Scanner


class ScanSchedulingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.photos = self.root / 'photos'
        self.photos.mkdir()
        self.scanner = Scanner(self.photos, self.root / 'cache')

    def photo(self, name, modified):
        path = self.photos / name
        Image.new('RGB', (32, 24), 'blue').save(path)
        # Whole seconds keep ordering distinct on filesystems with coarser timestamps.
        os.utime(path, ns=(modified * 1_000_000_000, modified * 1_000_000_000))

    def test_newest_files_are_dispatched_first(self):
        for index, name in enumerate(('old.png', 'middle.png', 'new.png')):
            self.photo(name, index + 1)
        order = []
        real = self.scanner._examine
        def examine(entry):
            order.append(entry[0])
            return real(entry)
        with patch('server.scanner.WORKERS', 1), patch('server.scanner.AHEAD', 1), patch.object(self.scanner, '_examine', side_effect=examine):
            self.scanner.scan()
        self.assertEqual(order, ['new.png', 'middle.png', 'old.png'])

    def test_slow_file_does_not_block_refill_publication_or_bounded_commits(self):
        self.photo('slow.png', 100)
        for index in range(12):
            self.photo(f'fast-{index}.png', index + 1)
        release, published = threading.Event(), threading.Event()
        errors, counts = [], []
        real = self.scanner._examine
        def examine(entry):
            if entry[0] == 'slow.png':
                release.wait(5)
            return real(entry)
        def committed():
            with connect(self.scanner.directory) as db:
                count = db.execute('SELECT count(*) FROM files').fetchone()[0]
                counts.append(count)
                if count >= 9:
                    published.set()
        def run():
            try:
                self.scanner.scan(committed=committed)
            except Exception as error:
                errors.append(error)
        with patch('server.scanner.WORKERS', 2), patch('server.scanner.AHEAD', 2), patch('server.scanner.COMMIT_SECONDS', 1000), patch('server.scanner.COMMIT_ITEMS', 4), patch.object(self.scanner, '_examine', side_effect=examine):
            worker = threading.Thread(target=run)
            worker.start()
            try:
                self.assertTrue(published.wait(3), 'Fast results waited for the slow file or an entire batch')
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(counts[-1], 13)
        self.assertTrue(all(right - left <= 4 for left, right in zip([0, *counts], counts)))
