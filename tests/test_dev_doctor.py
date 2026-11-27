from io import BytesIO
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

CHECK = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/dev-doctor'))['server_check']


class DoctorTests(unittest.TestCase):
    def check_with_response(self, body):
        with patch.dict(CHECK.__globals__, {'urlopen': Mock(return_value=BytesIO(body))}):
            return CHECK('http://127.0.0.1:4501')

    def test_real_api_shape_is_recognised(self):
        self.assertTrue(self.check_with_response(b'{"app":"Orchard","version":"0.3.0","library":null}')[0])

    def test_static_frontend_is_not_reported_as_a_working_app(self):
        ok, reason = self.check_with_response(b'<!doctype html><title>Orchard</title>')
        self.assertFalse(ok)
        self.assertIn('static frontend', reason)

    def test_unrelated_json_server_is_rejected(self):
        self.assertFalse(self.check_with_response(b'{"app":"Other","library":null}')[0])

    def test_non_local_and_credential_urls_are_not_requested(self):
        request = Mock(side_effect=AssertionError('Must not send a request'))
        with patch.dict(CHECK.__globals__, {'urlopen': request}):
            for url in ('https://example.com', 'http://user:secret@localhost:4400', 'file:///tmp/status'):
                self.assertFalse(CHECK(url)[0])
        request.assert_not_called()
