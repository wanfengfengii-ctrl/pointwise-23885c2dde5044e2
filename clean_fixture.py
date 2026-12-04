"""Loopback HTTP fixtures for the workbench and independent station."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.parse import urlencode

from contact_station.port import serve_station
from tests.support import (
    FORM_TYPE,
    Response,
    WorkbenchTests,
    load_layout,
    observation_case,
    photo_sample,
)
from workbench.application import serve_workbench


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


class CleanDrillFixtureTests(unittest.TestCase):
    """用 HttpRelay/ExchangeGate 重演 CLEAN.md 的洁净办理与丢答续办。"""

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.station = serve_station(root / 'contacts.sqlite3', port=0)
        self.st_thread = Thread(
            target=self.station.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True,
        )
        self.st_thread.start()
        self.addCleanup(self._stop_station)
        self.saddr = self.station.server_address
        self.workbench = serve_workbench(
            root / 'workbench.sqlite3', port=0,
            contact_url=f'http://127.0.0.1:{self.saddr[1]}',
        )
        self.wb_thread = Thread(
            target=self.workbench.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True,
        )
        self.wb_thread.start()
        self.addCleanup(self._stop_workbench)
        self.waddr = self.workbench.server_address

    def _stop_station(self):
        self.station.shutdown()
        self.station.server_close()
        self.st_thread.join(timeout=5)
        self.assertFalse(self.st_thread.is_alive())

    def _stop_workbench(self):
        self.workbench.shutdown()
        self.workbench.server_close()
        self.wb_thread.join(timeout=5)
        self.assertFalse(self.wb_thread.is_alive())

    def _receive_chain(self):
        home = exchange(self.waddr, 'GET', '/')
        action = home.page.forms['issue-form'].action
        reply = exchange(
            self.waddr, 'POST', action,
            urlencode({'layout': json.dumps(load_layout())}).encode('ascii'), FORM_TYPE,
        )
        self.assertEqual(reply.status, 303, reply.body)
        sheet_id = int(reply.headers['location'].rsplit('/', 1)[-1])
        sheet_page = exchange(self.waddr, 'GET', f'/sheets/{sheet_id}').page
        upload_action = sheet_page.forms['intake-form'].action
        boundary = 'clean-drill-boundary'
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="wet.png"\r\n'
            'Content-Type: image/png\r\n\r\n'
        ).encode('ascii') + photo_sample() + (
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="observations"\r\n\r\n'
            + '\r\n'.join(observation_case('chain')) + f'\r\n--{boundary}--\r\n'
        ).encode('utf-8')
        received = exchange(
            self.waddr, 'POST', upload_action, body,
            f'multipart/form-data; boundary={boundary}',
        )
        self.assertEqual(received.status, 201, received.body)
        receipt_id = int(received.headers['location'].rsplit('/', 1)[-1])
        firsts = {mark: int(first_id) for mark, first_id in received.page.firsts().items()}
        return receipt_id, firsts

    def _json(self, address, method, path, payload):
        return exchange(
            address, method, path, json.dumps(payload).encode('utf-8'), 'application/json',
        )

    def test_clean_chain_and_lost_exchanges_replay(self):
        rid, firsts = self._receive_chain()
        x, y, z = firsts['X'], firsts['Y'], firsts['Z']
        opened = self._json(self.waddr, 'POST', f'/receipts/{rid}/clean', {})
        self.assertIn(opened.status, (200, 201))
        self.assertEqual(json.loads(opened.body)['first_ids'], [x, y, z])

        self.assertEqual(self._json(self.saddr, 'POST', f'/contacts/{rid}',
                                   {'request_id': 'drill-tool-x', 'donor': 'tool', 'recipient': x}).status, 201)
        self.assertEqual(self._json(self.saddr, 'POST', f'/contacts/{rid}',
                                   {'request_id': 'drill-x-y', 'donor': x, 'recipient': y}).status, 201)
        refused = self._json(self.waddr, 'POST', f'/receipts/{rid}/cleanbooks',
                             {'request_id': 'drill-sign-y', 'first_ids': [y]})
        self.assertEqual(refused.status, 409)
        self.assertEqual(json.loads(refused.body)['chains'], {str(y): [1, 2]})
        issued = self._json(self.waddr, 'POST', f'/receipts/{rid}/cleanbooks',
                            {'request_id': 'drill-sign-z', 'first_ids': [z]})
        self.assertIn(issued.status, (200, 201))
        book_id = json.loads(issued.body)['book_id']

        # 原签册已成立但回包经中继丢弃：同号同参直连复领同一册。
        sign_gate = ExchangeGate('POST', f'/receipts/{rid}/cleanbooks', stage='after', drop=True)
        with running(HttpRelay(self.waddr, sign_gate)) as relay_addr:
            payload = json.dumps({'request_id': 'drill-lost-sign', 'first_ids': [z]}).encode()
            with ThreadPoolExecutor(max_workers=1) as workers:
                future = workers.submit(
                    exchange, relay_addr, 'POST', f'/receipts/{rid}/cleanbooks',
                    payload, 'application/json',
                )
                self.assertTrue(sign_gate.reached.wait(timeout=5))
                sign_gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    future.result(timeout=5)
        replay = self._json(self.waddr, 'POST', f'/receipts/{rid}/cleanbooks',
                            {'request_id': 'drill-lost-sign', 'first_ids': [z]})
        self.assertIn(replay.status, (200, 201))
        self.assertEqual(json.loads(replay.body)['book_id'], book_id + 1)

        # 转触实办已落库但回包丢失：同号同参复领原执，台账不重复。
        contact_gate = ExchangeGate('POST', f'/contacts/{rid}', stage='after', drop=True)
        with running(HttpRelay(self.saddr, contact_gate)) as relay_addr:
            payload = json.dumps(
                {'request_id': 'drill-lost-contact', 'donor': 'tool', 'recipient': z},
            ).encode()
            with ThreadPoolExecutor(max_workers=1) as workers:
                future = workers.submit(
                    exchange, relay_addr, 'POST', f'/contacts/{rid}',
                    payload, 'application/json',
                )
                self.assertTrue(contact_gate.reached.wait(timeout=5))
                contact_gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    future.result(timeout=5)
        retry = self._json(self.saddr, 'POST', f'/contacts/{rid}',
                           {'request_id': 'drill-lost-contact', 'donor': 'tool', 'recipient': z})
        self.assertEqual(retry.status, 200)
        replayed = json.loads(retry.body)
        self.assertEqual((replayed['contact_id'], replayed['seq']), (3, 3))
        records = json.loads(exchange(self.saddr, 'GET', f'/contacts/{rid}').body)['contacts']
        self.assertEqual([r['request_id'] for r in records],
                         ['drill-tool-x', 'drill-x-y', 'drill-lost-contact'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
