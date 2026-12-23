"""Run the real API on loopback with throwaway storage and stand-in sign-in.

For the website's vault-rotation tests only. Any bearer token is accepted as a
user ID, so this must never be reachable from another machine.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Thread

sys.path.insert(0, str(Path(__file__).parents[1]))


class FakeSupabase(BaseHTTPRequestHandler):
    def do_GET(self):
        user = self.headers['Authorization'].removeprefix('Bearer ')
        body = [{'role': 'patient'}] if '/user_roles' in self.path else {'id': user}
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5099
    supabase = ThreadingHTTPServer(('127.0.0.1', 0), FakeSupabase)
    Thread(target=supabase.serve_forever, daemon=True).start()
    os.environ.update(SUPABASE_URL=f'http://127.0.0.1:{supabase.server_port}', SUPABASE_PUBLISHABLE_KEY='test',
                      DOCUMENT_STORAGE_BACKEND='local', VAULT_STORAGE_BACKEND='local',
                      NO_PROXY='127.0.0.1', no_proxy='127.0.0.1')
    for name in ('GRANT_DATA_DIR', 'GRANT_VAULT_DIR', 'FAUCET_ADDRESS'):
        os.environ.pop(name, None)
    from grant_api import create_app
    with tempfile.TemporaryDirectory() as directory:
        create_app(data_dir=directory, master_key=os.urandom(32)).run(host='127.0.0.1', port=port)
