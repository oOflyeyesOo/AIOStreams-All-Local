"""Rate-limited generated fixture, for disposable ingestion/playback tests only."""
import http.server
import json
import os
import re
import threading
import time
from media_fixture import Handler, MEDIA

sent_bytes = 0
lock = threading.Lock()


class DiskHandler(Handler):
    def do_GET(self):
        global sent_bytes
        path = self.path.split('?', 1)[0]
        if path == '/metrics':
            with lock:
                body = json.dumps({'sent_bytes': sent_bytes, 'file_bytes': MEDIA.stat().st_size}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path != '/media/fixture.webm':
            return super().do_GET()
        size = MEDIA.stat().st_size
        start, end = 0, size - 1
        requested = self.headers.get('Range')
        if requested:
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', requested)
            if not match or int(match[1]) >= size:
                self.send_error(416)
                return
            start, end = int(match[1]), min(int(match[2]) if match[2] else end, end)
            if end < start:
                self.send_error(416)
                return
        self.send_response(206 if requested else 200)
        self.send_header('Content-Type', 'video/webm')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(end-start+1))
        if requested:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        try:
            with MEDIA.open('rb') as source:
                source.seek(start)
                remaining = end-start+1
                while remaining:
                    chunk = source.read(min(8192, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    with lock:
                        sent_bytes += len(chunk)
                    remaining -= len(chunk)
                    time.sleep(len(chunk)/160000)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == '__main__':
    if os.environ.get('AIO_FRESH_INSTALL_TEST') != 'true':
        raise SystemExit('Disposable fixture opt-in required')
    http.server.ThreadingHTTPServer(('0.0.0.0', 8099), DiskHandler).serve_forever()
