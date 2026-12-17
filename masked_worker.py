"""Local masked-word inference using the checkpoint's trained prediction head."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

import torch
from transformers import AutoModelForMaskedLM, AutoTokenizer

torch.set_num_threads(2)
path = os.environ['EDGE_ENCODER_PATH']
tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
model, loading = AutoModelForMaskedLM.from_pretrained(
    path, local_files_only=True, output_loading_info=True,
)
if loading.get('missing_keys'):
    raise RuntimeError('The checkpoint has uninitialized prediction weights.')
model.eval()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.send({'status': 'ok'})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        text = data['text'].replace('<mask>', tokenizer.mask_token)
        inputs = tokenizer(text, return_tensors='pt', truncation=True, max_length=512)
        positions = (inputs['input_ids'][0] == tokenizer.mask_token_id).nonzero().flatten()
        if not 1 <= len(positions) <= 8:
            self.send({'error': 'Include 1 to 8 [MASK] tokens within the first 512 tokens.'}, 400)
            return
        with torch.inference_mode():
            logits = model(**inputs).logits
        ids = logits[0, positions].argmax(dim=-1)
        predictions = [tokenizer.decode([token], skip_special_tokens=True).strip()
                       for token in ids.tolist()]
        filled = inputs['input_ids'][0].clone()
        filled[positions] = ids
        self.send({
            'paragraphs': [
                ' '.join(predictions),
                'The completed text is “' + tokenizer.decode(filled, skip_special_tokens=True).strip().rstrip('.!?')[:360] + '”.',
            ],
            'predictions': predictions,
            'predicted_token_ids': ids.tolist(),
        })


HTTPServer(('127.0.0.1', int(os.environ.get('EDGE_MODEL_PORT', '5515'))), Handler).serve_forever()
