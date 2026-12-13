"""Minimal same-origin server that archives each visitor's definition and drawing.
Run python server.py, then open http://localhost:8000/.
For public hosting, add proper moderation, rate limits, authentication, HTTPS and storage.
"""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit
import base64
import binascii
import json
import os
import re
import struct

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'opinions.json'
LOCK = Lock()
MAX_REQUEST_BYTES = 700_000
MAX_IMAGE_BYTES = 480_000
MAX_OPINIONS = 100
IMAGE_PREFIX = 'data:image/png;base64,'

ARCHIVE_GENERATION = 'v26'
RESET_MARKER = ROOT / '.archive_generation'


def reset_previous_archive_once():
    """One-time archive reset for v26; later launches keep newly collected records."""
    try:
        previous = RESET_MARKER.read_text(encoding='utf-8').strip()
    except OSError:
        previous = ''
    if previous != ARCHIVE_GENERATION:
        with LOCK:
            DATA.write_text('[]\n', encoding='utf-8')
            RESET_MARKER.write_text(ARCHIVE_GENERATION, encoding='utf-8')



def normalize(entry):
    if isinstance(entry, str):
        return {'id': 'legacy-' + entry, 'text': entry, 'image': None}
    if isinstance(entry, dict) and isinstance(entry.get('text'), str):
        return {'id': str(entry.get('id', 'legacy-' + entry['text']))[:100],
                'text': entry['text'][:220],
                'image': entry.get('image') if isinstance(entry.get('image'), str) and entry['image'].startswith(IMAGE_PREFIX) else None}
    return None


def load_opinions():
    try:
        records = json.loads(DATA.read_text(encoding='utf-8'))
        if isinstance(records, list):
            return [r for item in records if (r := normalize(item))][-MAX_OPINIONS:]
    except (ValueError, OSError):
        pass
    return []


def valid_png_dataurl(url):
    if not isinstance(url, str) or not url.startswith(IMAGE_PREFIX):
        return False
    try:
        raw = base64.b64decode(url[len(IMAGE_PREFIX):], validate=True)
        if not (8 < len(raw) <= MAX_IMAGE_BYTES and raw[:8] == b'\x89PNG\r\n\x1a\n'):
            return False
        if raw[12:16] != b'IHDR':
            return False
        w, h = struct.unpack('>II', raw[16:24])
        return 1 <= w <= 1200 and 1 <= h <= 2000
    except (ValueError, binascii.Error, struct.error):
        return False


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def json_response(self, status, content):
        payload = json.dumps(content, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/opinions':
            with LOCK:
                records = load_opinions()
            return self.json_response(200, {'opinions': records})
        if path == '/':
            self.path = '/index.html'
        if path in ('/opinions.json', '/server.py'):
            return self.json_response(403, {'error': 'Forbidden'})
        return super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path != '/api/opinions':
            return self.json_response(404, {'error': 'Not found'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= MAX_REQUEST_BYTES:
                return self.json_response(413, {'error': 'Invalid request size'})
            payload = json.loads(self.rfile.read(length).decode('utf-8'))
            if not isinstance(payload, dict):
                raise ValueError('not an object')
            text = payload.get('text')
            identifier = payload.get('id')
            image = payload.get('image')
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 220:
                return self.json_response(400, {'error': 'Please enter 1–220 characters'})
            if not isinstance(identifier, str) or not re.fullmatch(r'[\w-]{5,100}', identifier):
                return self.json_response(400, {'error': 'Invalid record id'})
            if not valid_png_dataurl(image):
                return self.json_response(400, {'error': 'Invalid PNG drawing'})
        except (ValueError, UnicodeDecodeError):
            return self.json_response(400, {'error': 'Invalid JSON'})
        item = {'id': identifier, 'text': text.strip(), 'image': image}
        with LOCK:
            records = load_opinions()
            if not any(record['id'] == item['id'] for record in records):
                records.append(item)
            DATA.write_text(json.dumps(records[-MAX_OPINIONS:], ensure_ascii=False, indent=2), encoding='utf-8')
        return self.json_response(200, {'ok': True, 'id': identifier})


if __name__ == '__main__':
    reset_previous_archive_once()
    host = os.environ.get('HOST', '127.0.0.1')
    port = int(os.environ.get('PORT', '8000'))
    print(f'Open http://{host}:{port}/')
    ThreadingHTTPServer((host, port), Handler).serve_forever()
