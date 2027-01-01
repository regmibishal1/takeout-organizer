"""The review page's server: one page and a small JSON API, for the browser
on this computer only.

It listens on 127.0.0.1, never on the network. Every address starts with a
random token made for this run, so another program or web page on the
computer that does not know the token gets nothing; the Host and Origin of
each request must be this server's own, which stops a web page from reaching
it through a made-up name. Files are addressed by number, never by path, and
only files the manifest lists inside the library are read. Nothing from the
internet is loaded by the page.
"""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from . import review, review_page

MAX_BODY = 64 * 1024
CHUNK = 256 * 1024

# What the browser may show as itself; anything else is sent as a download.
_SHOWN_TYPES = ('image/', 'video/')

_POLICY = ("default-src 'none'; img-src 'self'; media-src 'self'; connect-src 'self'; "
           "style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; "
           "form-action 'none'; frame-ancestors 'none'")


class ReviewServer:
    """Serves one Library until stop() or the page's Stop button."""

    def __init__(self, library: review.Library, port: int = 0):
        self.library = library
        self.token = secrets.token_urlsafe(24)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', port), _handler(self))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.stopped = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/{self.token}/"

    def hosts(self) -> Tuple[str, str]:
        return f"127.0.0.1:{self.port}", f"localhost:{self.port}"

    def serve(self) -> None:
        """Serve until stopped."""
        try:
            self.httpd.serve_forever(poll_interval=0.2)
        finally:
            self.httpd.server_close()

    def stop(self) -> None:
        if not self.stopped.is_set():
            self.stopped.set()
            threading.Thread(target=self.httpd.shutdown, daemon=True).start()


def _handler(server: ReviewServer):
    library = server.library

    class Handler(BaseHTTPRequestHandler):
        server_version = 'TakeoutOrganizerReview'
        sys_version = ''
        protocol_version = 'HTTP/1.1'
        timeout = 60   # a connection that sends nothing does not hold a thread

        def log_message(self, format, *args):  # noqa: A002 - the base class's name
            pass

        # ---- answering ------------------------------------------------

        def _head(self, status: int, content_type: str, length: int,
                  extra: Optional[Dict[str, str]] = None, cache: bool = False) -> None:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(length))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', _POLICY)
            self.send_header('Cache-Control',
                             'private, max-age=3600' if cache else 'no-store')
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()

        def _bytes(self, status: int, content_type: str, body: bytes) -> None:
            self._head(status, content_type, len(body))
            if self.command != 'HEAD':
                self.wfile.write(body)

        def _json(self, data: Any, status: int = 200) -> None:
            self._bytes(status, 'application/json; charset=utf-8',
                        json.dumps(data, ensure_ascii=True).encode('ascii'))

        def _refuse(self, status: int, message: str) -> None:
            self.close_connection = True
            self._json({'error': message}, status)

        def _file(self, path: str, content_type: str, cache: bool = True) -> None:
            """Send a file, or the part of it a Range header asks for (a
            browser needs that to move around in a video)."""
            with open(path, 'rb') as f:
                self._send(f, os.fstat(f.fileno()).st_size, content_type, cache)

        def _send(self, f, size: int, content_type: str, cache: bool) -> None:
            start, end, status = 0, size - 1, 200
            extra = {'Accept-Ranges': 'bytes'}
            wanted = self.headers.get('Range', '')
            if wanted.startswith('bytes=') and ',' not in wanted and size:
                first, _, last = wanted[6:].partition('-')
                try:
                    if first:
                        start = int(first)
                        end = min(int(last), size - 1) if last else size - 1
                    else:
                        start = max(size - int(last), 0)
                except ValueError:
                    start, end = 0, size - 1
                if start > end or start >= size:
                    self._head(416, content_type, 0, {'Content-Range': f'bytes */{size}'})
                    return
                status = 206
                extra['Content-Range'] = f'bytes {start}-{end}/{size}'
            length = end - start + 1 if size else 0
            self._head(status, content_type, length, extra, cache=cache)
            if self.command == 'HEAD' or not length:
                return
            f.seek(start)
            left = length
            while left > 0:
                block = f.read(min(CHUNK, left))
                if not block:
                    # Shorter than it was: the length promised cannot be kept.
                    self.close_connection = True
                    break
                self.wfile.write(block)
                left -= len(block)

        # ---- who is asking --------------------------------------------

        def _route(self) -> Optional[str]:
            """The path after the token, or None (answered) when the request
            is not from this server's own page."""
            if self.headers.get('Host', '') not in server.hosts():
                self._refuse(403, 'Not this address.')
                return None
            origin = self.headers.get('Origin')
            if origin is not None and origin not in tuple(
                    f'http://{host}' for host in server.hosts()):
                self._refuse(403, 'Not from this page.')
                return None
            path = self.path.split('?', 1)[0]
            prefix = f'/{server.token}/'
            given = path[:len(prefix)]
            if len(path) < len(prefix) or not hmac.compare_digest(
                    given.encode('utf-8', 'replace'), prefix.encode('utf-8')):
                self._refuse(404, 'Not found.')
                return None
            return path[len(prefix):]

        @staticmethod
        def _number(text: str) -> int:
            if not text.isascii() or not text.isdigit() or len(text) > 9:
                raise review.ReviewError('No such file.')
            return int(text)

        # ---- requests -------------------------------------------------

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            route = self._route()
            if route is None:
                return
            try:
                if route == '':
                    self._bytes(200, 'text/html; charset=utf-8',
                                review_page.PAGE.encode('utf-8'))
                elif route == 'api/state':
                    self._json(library.state())
                elif route.startswith('api/info/'):
                    self._json(library.info(self._number(route[9:])))
                elif route.startswith(('thumb/', 'view/')):
                    kind, _, number = route.partition('/')
                    edge = review.THUMB_EDGE if kind == 'thumb' else review.VIEW_EDGE
                    picture = library.picture(self._number(number), edge)
                    if picture is None:
                        self._refuse(404, 'No preview.')
                    else:
                        self._file(picture, 'image/jpeg')
                elif route.startswith('file/'):
                    path = library.file_path(self._number(route[5:]))
                    guessed = mimetypes.guess_type(path)[0] or ''
                    if guessed.startswith(_SHOWN_TYPES) and guessed != 'image/svg+xml':
                        self._file(path, guessed)
                    else:
                        self._head(200, 'application/octet-stream', 0,
                                   {'Content-Disposition': 'attachment'})
                else:
                    self._refuse(404, 'Not found.')
            except review.ReviewError as exc:
                self._refuse(404, str(exc))
            except (BrokenPipeError, ConnectionError, TimeoutError):
                self.close_connection = True
            except OSError:
                # The file went away between the listing and now. Nothing has
                # been sent yet: a file is opened before its answer starts.
                self._refuse(404, 'That file is not in the library.')

        def do_POST(self) -> None:  # noqa: N802
            route = self._route()
            if route is None:
                return
            if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                self._refuse(415, 'Send JSON.')
                return
            try:
                length = int(self.headers.get('Content-Length', ''))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                self._refuse(413, 'Too large.')
                return
            try:
                body = json.loads(self.rfile.read(length) or b'{}')
                if not isinstance(body, dict):
                    raise ValueError('not an object')
            except (ValueError, RecursionError):
                self._refuse(400, 'Not JSON.')
                return
            try:
                if route == 'api/decide':
                    self._json(library.decide(self._index(body), str(body.get('keep'))))
                elif route == 'api/restore':
                    self._json(library.restore(self._index(body)))
                elif route == 'api/stop':
                    self._json({'stopped': True})
                    server.stop()
                else:
                    self._refuse(404, 'Not found.')
            except review.ReviewError as exc:
                self._json({'error': str(exc)}, 409)
            except (BrokenPipeError, ConnectionError):
                self.close_connection = True

        @staticmethod
        def _index(body: Dict[str, Any]) -> int:
            pair = body.get('pair')
            if isinstance(pair, bool) or not isinstance(pair, int):
                raise review.ReviewError('No such pair.')
            return pair

    return Handler
