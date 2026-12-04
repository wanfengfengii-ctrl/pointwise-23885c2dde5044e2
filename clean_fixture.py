"""Loopback HTTP fixtures for the workbench and independent station."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread

from contact_station.port import serve_station
from tests.support import Response, WorkbenchTests, load_layout, photo_sample


class ExchangeGate:
    """Pause the next exact method and path, before forwarding or after reply."""

    def __init__(self, method, path, *, stage='after', drop=False):
        if stage not in ('before', 'after'):
            raise ValueError('stage must be before or after')
        self.method = method
        self.path = path
        self.stage = stage
        self.drop = drop
        self.reached = Event()
        self.release = Event()
        self._claimed = False
        self._lock = Lock()

    def intercept(self, method, path, stage):
        if (method, path, stage) != (self.method, self.path, self.stage):
            return False
        with self._lock:
            if self._claimed:
                return False
            self._claimed = True
        self.reached.set()
        if not self.release.wait(timeout=5):
            raise TimeoutError('fixture gate was not released')
        return self.drop


def exchange(address, method, path, body=None, content_type=None):
    with closing(HTTPConnection(*address, timeout=8)) as connection:
        headers = {'Content-Type': content_type} if content_type else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return Response(response.status, {k.lower(): v for k, v in response.getheaders()}, response.read())


class HttpRelay(ThreadingHTTPServer):
    def __init__(self, upstream, gate=None):
        self.upstream = upstream
        self.gate = gate
        super().__init__(('127.0.0.1', 0), RelayHandler)


class RelayHandler(BaseHTTPRequestHandler):
    def _relay(self):
        gate = self.server.gate
        self.close_connection = True
        size = int(self.headers.get('Content-Length', '0'))
        body = self.rfile.read(size) if size else None
        try:
            if gate and gate.intercept(self.command, self.path, 'before'):
                return
            reply = exchange(self.server.upstream, self.command, self.path, body, self.headers.get('Content-Type'))
            if gate and gate.intercept(self.command, self.path, 'after'):
                return
        except (OSError, HTTPException):
            self.send_error(502, 'fixture upstream unavailable')
            return
        self.send_response(reply.status)
        for name in ('content-type', 'location'):
            if name in reply.headers:
                self.send_header(name, reply.headers[name])
        self.send_header('Content-Length', str(len(reply.body)))
        self.end_headers()
        self.wfile.write(reply.body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _relay


@contextmanager
def running(server):
    thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
    thread.start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        if thread.is_alive():
            raise RuntimeError('fixture server did not stop')


class ContactFixtureTests(WorkbenchTests):
    def test_station_and_old_workbench_reopen(self):
        sheet = self.issue()
        receipt, page = self.receive(sheet, 'chain')
        self.assertEqual(page.placements(), {'X': 'A', 'Y': 'B', 'Z': 'C'})
        book, original = self.seal(sheet)
        self.assertEqual(original.pairs('book-entry'), [['X', 'A'], ['Z', 'C'], ['Y', 'B']])
        with running(serve_station(self.path.with_name('contact.sqlite3'), port=0)) as station:
            self.stop()
            self.assertEqual(exchange(station, 'GET', '/healthz').status, 200)
            self.start()
            self.assertEqual(self.get_page(book).rows['book-entry'], original.rows['book-entry'])
            self.assertEqual(self.call('GET', f'{receipt}/photo').body, photo_sample())

    def test_gate_discards_reply_after_real_upstream_request(self):
        gate = ExchangeGate('POST', '/sheets', stage='after', drop=True)
        body = json.dumps(load_layout()).encode('utf-8')
        with running(HttpRelay(self._server.server_address, gate)) as relay:
            with ThreadPoolExecutor(max_workers=1) as workers:
                reply = workers.submit(exchange, relay, 'POST', '/sheets', body, 'application/json')
                try:
                    self.assertTrue(gate.reached.wait(timeout=3))
                    self.assertFalse(reply.done())
                    self.assertEqual(self.call('GET', '/sheets/1').status, 200)
                finally:
                    gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    reply.result(timeout=5)
        self.assertEqual(self.counts()['sheets'], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
