from web_client import client_for, config_for, extensions_for
import tempfile
import unittest
from pathlib import Path
from model import system_memory
from app import create_app, SESSION_COOKIE
from catalog import Catalog

class MemoryAdminTest(unittest.TestCase):
    def test_available_memory_includes_reclaimable_ram(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'meminfo'
            path.write_text('MemTotal: 1000 kB\nMemFree: 20 kB\nMemAvailable: 400 kB\n')
            result = system_memory(path)
            self.assertEqual(result['system_free_percent'], 40)
            self.assertEqual(result['system_available_bytes'], 409600)

    def test_names_only_available_to_authenticated_admin(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app({'AUTH_DB':str(Path(folder)/'auth.sqlite'),
                              'EDGE_AUTH_SECRET':'test'*16},
                             controller=Catalog('/missing','/missing'))
            client = client_for(app)
            self.assertEqual(client.get('/api/model/catalog').status_code, 401)
            auth = extensions_for(app)['edge_auth']
            handle, code = auth.new_challenge()
            token = auth.verify(handle, code)
            client.set_cookie(SESSION_COOKIE, token)
            result = client.get('/api/model/catalog')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['models'][0]['name'], 'knowledgator/EdgeCoder-31M')
            self.assertEqual(result.json['models'][2]['name'], 'microsoft/deberta-base')
            public = client.get('/').get_data(as_text=True)
            self.assertNotIn('EdgeCoder', public)
            self.assertNotIn('SmolLM', public)
