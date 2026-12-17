from web_client import client_for, config_for, extensions_for
import tempfile
import unittest
from pathlib import Path
from app import create_app
from catalog import Catalog
from model import ModelError

class PrivacyTest(unittest.TestCase):
    def test_public_page_and_status_hide_identities(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Catalog('/missing', '/missing')
            app = create_app({'AUTH_DB': str(Path(folder)/'auth.sqlite'),
                              'EDGE_AUTH_SECRET': 'test'*16}, controller=model)
            client = client_for(app)
            html = client.get('/').get_data(as_text=True)
            for identity in ['msheriffusa', 'SmolLM', 'EdgeCoder']:
                self.assertNotIn(identity, html)
            self.assertEqual(client.get('/api/status').json['model'], 'Model B')
            response = client.post('/api/model/select', json={'model':'A'},
                headers={'Origin':'https://edge.ai.msheriff.com'})
            self.assertEqual(response.status_code, 401)

    def test_selection_requires_unloaded_model(self):
        model = Catalog('/missing', '/missing')
        self.assertEqual(model.select('A')['model'], 'Model A')
        model.state = 'loaded'
        with self.assertRaises(ModelError) as raised:
            model.select('B')
        self.assertEqual(raised.exception.status, 409)

    def test_unknown_model_rejected(self):
        model = Catalog('/missing', '/missing')
        with self.assertRaises(ModelError):
            model.select('Z')
