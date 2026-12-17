from web_client import client_for, config_for, extensions_for
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app, SESSION_COOKIE
from catalog import Catalog
from model import ModelError
from speeds import ModelSpeeds


class SpeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, {'EDGE_STATE_DIR': str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_snapshot_is_read_only_and_seeded(self):
        path = self.root/'speeds.sqlite'
        snapshot = ModelSpeeds(path).snapshot()
        self.assertFalse(path.exists())
        self.assertEqual(snapshot['B']['count'], 5)
        self.assertEqual(snapshot['B']['live_count'], 0)
        self.assertAlmostEqual(snapshot['B']['avg_seconds'], .9973602927755564)
        self.assertNotIn('F', snapshot)

    def test_aggregate_persists_and_new_models_start_empty(self):
        path = self.root/'speeds.sqlite'
        stats = ModelSpeeds(path)
        original = stats.snapshot()['B']
        stats.record('B', 3)
        stats.record('F', 2)
        stats.record('F', 4)
        rows = ModelSpeeds(path).snapshot()
        self.assertEqual(rows['B']['count'], 6)
        self.assertEqual(rows['B']['live_count'], 1)
        self.assertAlmostEqual(rows['B']['total_seconds'], original['total_seconds']+3)
        self.assertEqual(rows['F']['avg_seconds'], 3)
        self.assertEqual(rows['F']['min_seconds'], 2)
        self.assertEqual(rows['F']['max_seconds'], 4)
        self.assertEqual(rows['F']['live_count'], 2)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_only_successful_model_inference_is_recorded(self):
        model = Catalog('/missing', '/missing')
        model.speeds = Mock()
        model._reply = Mock(return_value={'paragraphs':['Paris']})
        with patch('catalog.time.monotonic', side_effect=[10, 12]):
            model.reply([{'role':'user', 'content':'Capital of France?'}])
        model.speeds.record.assert_called_once_with('B', 2)
        model.speeds.reset_mock()
        model.reply([{'role':'user', 'content':'What is 1+2?'}])
        model.speeds.record.assert_not_called()
        model._reply.side_effect = ModelError('Unloaded')
        with self.assertRaises(ModelError):
            model.reply([{'role':'user', 'content':'Capital of France?'}])
        model.speeds.record.assert_not_called()

    def test_report_and_metadata_are_private_and_link_opens_new_window(self):
        model = Catalog('/missing', '/missing')
        app = create_app({'AUTH_DB':str(self.root/'auth.sqlite'),
                          'EDGE_AUTH_SECRET':'test'*16}, controller=model)
        client = client_for(app)
        self.assertEqual(client.get('/admin/model-speeds').status_code, 401)
        self.assertEqual(client.get('/api/model/catalog').status_code, 401)
        public = client.get('/').get_data(as_text=True)
        self.assertNotIn('EdgeCoder', public)
        self.assertIn('href="/admin/model-speeds"', public)
        self.assertIn('target="_blank" rel="noopener noreferrer"', public)
        auth = extensions_for(app)['edge_auth']
        handle, code = auth.new_challenge()
        client.set_cookie(SESSION_COOKIE, auth.verify(handle, code))
        page = client.get('/admin/model-speeds')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Cache-Control'], 'no-store')
        self.assertIn('knowledgator/EdgeCoder-31M', page.get_data(as_text=True))
        self.assertIn('10.36 s', page.get_data(as_text=True))
        catalog = client.get('/api/model/catalog').json['models']
        self.assertEqual(catalog[1]['speed']['count'], 5)
        model.speeds.record('B', 2)
        catalog = client.get('/api/model/catalog').json['models']
        self.assertEqual(catalog[1]['speed']['live_count'], 1)
        client.delete_cookie(SESSION_COOKIE)
        self.assertEqual(client.get('/admin/model-speeds').status_code, 401)
