"""洁净对照办理（CLEAN.md）的端到端回归。

全部经过真实 HTTP 与 SQLite：接触台与编册台各用临时库、独立线程服务；
断联/丢答场景复用 clean_fixture.HttpRelay + ExchangeGate。
"""
import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from clean_fixture import ExchangeGate, HttpRelay, exchange, running
from contact_station.port import serve_station
from tests.support import FORM_TYPE, Page, load_layout, observation_case, photo_sample
from workbench.application import connect_workspace, serve_workbench


def http_request(address, method, path, body=None, headers=None, timeout=8):
    host, port = address
    with closing(HTTPConnection(host, port, timeout=timeout)) as connection:
        connection.request(method, path, body=body, headers=headers or {})
        reply = connection.getresponse()
        return reply.status, {k.lower(): v for k, v in reply.getheaders()}, reply.read()


def json_call(address, method, path, payload=None, accept_json=False):
    body = json.dumps(payload).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json'} if body is not None else {}
    if accept_json:
        headers['Accept'] = 'application/json'
    status, headers_out, data = http_request(address, method, path, body, headers)
    try:
        document = json.loads(data.decode('utf-8')) if data else None
    except json.JSONDecodeError:
        document = None
    return status, headers_out, data, document


class CleanFlowTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.ws_path = self.root / 'workbench.sqlite3'
        self.cs_path = self.root / 'contacts.sqlite3'
        self.station = serve_station(self.cs_path, port=0)
        self.station_thread = Thread(
            target=self.station.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True,
        )
        self.station_thread.start()
        self.addCleanup(self._stop_station)
        self.saddr = self.station.server_address
        self.workbench = serve_workbench(
            self.ws_path, port=0, contact_url=f'http://127.0.0.1:{self.saddr[1]}',
        )
        self.workbench_thread = Thread(
            target=self.workbench.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True,
        )
        self.workbench_thread.start()
        self.addCleanup(self._stop_workbench)
        self.waddr = self.workbench.server_address

    def _stop_station(self):
        self.station.shutdown()
        self.station.server_close()
        self.station_thread.join(timeout=5)
        self.assertFalse(self.station_thread.is_alive())

    def _stop_workbench(self):
        self.workbench.shutdown()
        self.workbench.server_close()
        self.workbench_thread.join(timeout=5)
        self.assertFalse(self.workbench_thread.is_alive())

    # -- 业务装配辅助 -----------------------------------------------------
    def issue_sheet(self) -> int:
        status, _, data = http_request(self.waddr, 'GET', '/')
        self.assertEqual(status, 200)
        action = Page(data).forms['issue-form'].action
        body = urlencode({'layout': json.dumps(load_layout())}).encode('ascii')
        status, headers, _ = http_request(
            self.waddr, 'POST', action, body, {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(status, 303)
        return int(headers['location'].rsplit('/', 1)[-1])

    def receive_chain(self, sheet_id: int, case: str = 'chain', photo: bytes | None = None):
        status, _, page_data = http_request(self.waddr, 'GET', f'/sheets/{sheet_id}')
        self.assertEqual(status, 200)
        form_action = Page(page_data).forms['intake-form'].action
        boundary = 'pointwise-clean-boundary'
        picture = photo_sample() if photo is None else photo
        lines = observation_case(case)
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="wet.png"\r\n'
            'Content-Type: image/png\r\n\r\n'
        ).encode('ascii') + picture + (
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="observations"\r\n\r\n'
            + '\r\n'.join(lines) + f'\r\n--{boundary}--\r\n'
        ).encode('utf-8')
        status, headers, data = http_request(
            self.waddr, 'POST', form_action, body,
            {'Content-Type': f'multipart/form-data; boundary={boundary}'},
        )
        self.assertEqual(status, 201, data)
        location = headers['location']
        receipt_id = int(location.rsplit('/', 1)[-1])
        firsts = Page(data).firsts()
        return receipt_id, {mark: int(first_id) for mark, first_id in firsts.items()}

    def open_round(self, receipt_id: int):
        status, _, _, doc = json_call(
            self.waddr, 'POST', f'/receipts/{receipt_id}/clean', {},
        )
        self.assertIn(status, (200, 201))
        self.assertEqual(doc['receipt_id'], receipt_id)
        return status, doc['first_ids']

    def contact(self, receipt_id: int, request_id: str, donor, recipient, address=None):
        return json_call(
            address or self.saddr, 'POST', f'/contacts/{receipt_id}',
            {'request_id': request_id, 'donor': donor, 'recipient': recipient},
        )

    def sign(self, receipt_id: int, request_id: str, first_ids, address=None, accept_json=False):
        return json_call(
            address or self.waddr, 'POST', f'/receipts/{receipt_id}/cleanbooks',
            {'request_id': request_id, 'first_ids': list(first_ids)}, accept_json=accept_json,
        )

    def contacts_list(self, receipt_id: int, address=None):
        status, _, _, doc = json_call(address or self.saddr, 'GET', f'/contacts/{receipt_id}')
        self.assertEqual(status, 200)
        return doc['contacts']

    # -- CLEAN.md 办理演练 ------------------------------------------------
    def test_forward_chain_y_tainted_z_issued(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y, z = firsts['X'], firsts['Y'], firsts['Z']
        self.assertEqual((x, y, z), (1, 2, 3))
        status, round_ids = self.open_round(rid)
        self.assertEqual(status, 201)
        self.assertEqual(round_ids, [x, y, z])
        # 重复开启回到同一轮。
        replay_status, replay_ids = self.open_round(rid)
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay_ids, [x, y, z])

        s1, _, _, c1 = self.contact(rid, 'req-tool-x', 'tool', x)
        self.assertEqual((s1, c1['status'], c1['seq'], c1['contact_id']), (201, 'applied', 1, 1))
        s2, _, _, c2 = self.contact(rid, 'req-x-y', x, y)
        self.assertEqual((s2, c2['status'], c2['seq'], c2['contact_id']), (201, 'applied', 2, 2))

        records = self.contacts_list(rid)
        self.assertEqual([(r['seq'], r['donor'], r['recipient'], r['request_id']) for r in records],
                         [(1, 'tool', x, 'req-tool-x'), (2, x, y, 'req-x-y')])

        bad_status, _, _, bad = self.sign(rid, 'sign-y', [y])
        self.assertEqual(bad_status, 409)
        self.assertEqual(bad['status'], 'tainted')
        # 链按失格首执号列出实际传播执号（contact_id），按传播顺序排列。
        self.assertEqual(bad['chains'], {str(y): [c1['contact_id'], c2['contact_id']]})
        # 链中每一笔都能在接触记录中查回。
        by_contact = {r['contact_id']: r for r in records}
        chain_edges = [(by_contact[cid]['donor'], by_contact[cid]['recipient'])
                       for cid in bad['chains'][str(y)]]
        self.assertEqual(chain_edges, [('tool', x), (x, y)])

        ok_status, _, _, issued = self.sign(rid, 'sign-z', [z])
        self.assertIn(ok_status, (200, 201))
        self.assertEqual(issued['status'], 'issued')
        self.assertEqual(issued['first_ids'], [z])
        self.assertEqual(issued['cutoff'], 2)
        book_id = issued['book_id']

        # 同号同参复领原结果。
        replay_bad = self.sign(rid, 'sign-y', [y])
        self.assertEqual(replay_bad[0], 409)
        self.assertEqual(replay_bad[3]['chains'], bad['chains'])
        replay_ok = self.sign(rid, 'sign-z', [z])
        self.assertEqual(replay_ok[0], 200)
        self.assertEqual(replay_ok[3]['book_id'], book_id)
        self.assertEqual(replay_ok[3]['cutoff'], 2)

        # 册页 JSON 契约字段与原照地址。
        book_status, book_headers, book_data, book_doc = json_call(
            self.waddr, 'GET', f'/cleanbooks/{book_id}', accept_json=True,
        )
        self.assertEqual(book_status, 200)
        self.assertIn('application/json', book_headers['content-type'])
        self.assertEqual(
            book_doc,
            {'book_id': book_id, 'receipt_id': rid, 'first_ids': [z],
             'cutoff': 2, 'photo_url': f'/receipts/{rid}/photo'},
        )
        photo_status, _, photo_data = http_request(self.waddr, 'GET', f'/receipts/{rid}/photo')
        self.assertEqual(photo_status, 200)
        self.assertEqual(photo_data, photo_sample())

        # HTML 册页可核对原照、入册首执与接触截点。
        html_status, _, html_data = http_request(self.waddr, 'GET', f'/cleanbooks/{book_id}')
        self.assertEqual(html_status, 200)
        page = Page(html_data)
        self.assertEqual(page.elements['clean-book-summary']['data-cutoff'], '2')
        self.assertEqual(page.rows['clean-book-entry'][0]['data-first'], str(z))
        self.assertEqual(page.rows['clean-book-entry'][0]['data-mark'], 'Z')
        self.assertEqual(page.rows['clean-basis-contact'][0]['data-seq'], '1')
        self.assertEqual(page.rows['clean-basis-contact'][1]['data-seq'], '2')
        self.assertIn(f'/receipts/{rid}/photo', html_data.decode('utf-8'))

    def test_reverse_order_y_clean_x_tainted(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y, z = firsts['X'], firsts['Y'], firsts['Z']
        self.open_round(rid)
        # 两笔倒序实办：先 X→Y（此时 X 尚未沾色），再刮片→X。
        s1, _, _, c1 = self.contact(rid, 'rev-x-y', x, y)
        self.assertEqual((s1, c1['seq']), (201, 1))
        s2, _, _, c2 = self.contact(rid, 'rev-tool-x', 'tool', x)
        self.assertEqual((s2, c2['seq']), (201, 2))

        y_status, _, _, y_book = self.sign(rid, 'sign-y-clean', [y])
        self.assertIn(y_status, (200, 201))
        self.assertEqual(y_book['status'], 'issued')
        self.assertEqual(y_book['cutoff'], 2)  # 前缀包含两笔，但 Y 未被当时的 X 传色

        x_status, _, _, x_bad = self.sign(rid, 'sign-x-bad', [x])
        self.assertEqual(x_status, 409)
        self.assertEqual(x_bad['chains'], {str(x): [c2['contact_id']]})

        # Z 始终洁净，也可签出。
        z_status, _, _, z_book = self.sign(rid, 'sign-z-clean', [z])
        self.assertIn(z_status, (200, 201))
        self.assertEqual(z_book['cutoff'], 2)

    def test_second_receipt_chain_uses_global_contact_ids(self):
        sheet_id = self.issue_sheet()
        rid1, f1 = self.receive_chain(sheet_id)
        rid2, f2 = self.receive_chain(sheet_id)
        self.assertNotEqual(rid1, rid2)
        self.assertEqual((f2['X'], f2['Y'], f2['Z']), (4, 5, 6))
        self.open_round(rid1)
        self.open_round(rid2)
        self.contact(rid1, 'r1-tool-x', 'tool', f1['X'])
        self.contact(rid1, 'r1-x-y', f1['X'], f1['Y'])
        # 新收件上的两笔：seq 从 1 开始，contact_id 为台账全局行号 3、4。
        _, _, _, c3 = self.contact(rid2, 'r2-tool-x', 'tool', f2['X'])
        _, _, _, c4 = self.contact(rid2, 'r2-x-y', f2['X'], f2['Y'])
        self.assertEqual((c3['seq'], c3['contact_id']), (1, 3))
        self.assertEqual((c4['seq'], c4['contact_id']), (2, 4))
        status, _, _, bad = self.sign(rid2, 'r2-sign-y', [f2['Y']])
        self.assertEqual(status, 409)
        self.assertEqual(bad['chains'], {str(f2['Y']): [3, 4]})

    def test_issued_book_frozen_against_later_taint(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y = firsts['X'], firsts['Y']
        self.open_round(rid)
        self.contact(rid, 'freeze-tool-x', 'tool', x)  # seq1：X 沾色，Y 尚洁净
        first = self.sign(rid, 'freeze-sign-y', [y])
        self.assertIn(first[0], (200, 201))
        book_id = first[3]['book_id']
        self.assertEqual(first[3]['cutoff'], 1)

        # 签册依据成立后才实办 X→Y：原册与原截点不变。
        later, _, _, later_contact = self.contact(rid, 'freeze-x-y-late', x, y)
        self.assertEqual((later, later_contact['seq']), (201, 2))

        book = json_call(self.waddr, 'GET', f'/cleanbooks/{book_id}', accept_json=True)[3]
        self.assertEqual(book['cutoff'], 1)
        self.assertEqual(book['first_ids'], [y])
        replay = self.sign(rid, 'freeze-sign-y', [y])
        self.assertEqual(replay[0], 200)
        self.assertEqual(replay[3]['cutoff'], 1)
        self.assertEqual(replay[3]['book_id'], book_id)

        # 新申请按当前沾色情况办理：Y 此时已失格。
        new_sign = self.sign(rid, 'freeze-sign-y-again', [y])
        self.assertEqual(new_sign[0], 409)
        self.assertEqual(new_sign[3]['chains'], {str(y): [1, 2]})

    def _gated_workbench_for_station(self, gate):
        """把编册台到接触台的调用经一次性闸门中继，并另起一个编册台实例。"""
        relay = HttpRelay(self.saddr, gate)
        relay_thread = Thread(target=relay.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        relay_thread.start()
        relay_addr = relay.server_address
        gated_wb = serve_workbench(
            self.ws_path, port=0, contact_url=f'http://127.0.0.1:{relay_addr[1]}',
        )
        wb_thread = Thread(target=gated_wb.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        wb_thread.start()

        def cleanup_gated():
            gated_wb.shutdown()
            gated_wb.server_close()
            wb_thread.join(timeout=5)
            relay.shutdown()
            relay.server_close()
            relay_thread.join(timeout=5)
            self.assertFalse(wb_thread.is_alive())
            self.assertFalse(relay_thread.is_alive())

        self.addCleanup(cleanup_gated)
        return gated_wb.server_address

    def test_pending_sign_keeps_non_impacting_contact_appliable(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y, z = firsts['X'], firsts['Y'], firsts['Z']
        self.open_round(rid)
        self.contact(rid, 'pend-tool-x', 'tool', x)  # seq1

        gate = ExchangeGate('GET', f'/contacts/{rid}', stage='after', drop=True)
        gated_addr = self._gated_workbench_for_station(gate)
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(self.sign, rid, 'pend-sign-y', [y], address=gated_addr)
            self.assertTrue(gate.reached.wait(timeout=5))
            gate.release.set()
            status, _, _, pending = future.result(timeout=8)
        self.assertEqual(status, 202)
        self.assertEqual(pending['status'], 'pending')
        self.assertIn('reason', pending)

        # 签册未决期间，不改变 Y 洁净资格的 X→Z 仍可直接在接触台实办。
        contact_status, _, _, cz = self.contact(rid, 'pend-x-z', x, z)
        self.assertEqual(contact_status, 201)
        self.assertEqual(cz['seq'], 2)

        # 闸门一次性已消费：同号同参续办，核清完整前缀后 Y 仍洁净，出册 cutoff=2。
        retried = self.sign(rid, 'pend-sign-y', [y], address=gated_addr)
        self.assertIn(retried[0], (200, 201))
        self.assertEqual(retried[3]['status'], 'issued')
        self.assertEqual(retried[3]['cutoff'], 2)

    def test_pending_sign_then_impacting_contact_is_counted(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y = firsts['X'], firsts['Y']
        self.open_round(rid)
        self.contact(rid, 'block-tool-x', 'tool', x)  # seq1

        gate = ExchangeGate('GET', f'/contacts/{rid}', stage='before', drop=True)
        gated_addr = self._gated_workbench_for_station(gate)
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(self.sign, rid, 'block-sign-y', [y], address=gated_addr)
            self.assertTrue(gate.reached.wait(timeout=5))
            gate.release.set()
            status, _, _, pending = future.result(timeout=8)
        self.assertEqual(status, 202)

        # 待核期间 X→Y 实办；续办核清时必须计入，Y 拒签并列链。
        _, _, _, xy = self.contact(rid, 'block-x-y', x, y)
        self.assertEqual(xy['seq'], 2)
        retried = self.sign(rid, 'block-sign-y', [y], address=gated_addr)
        self.assertEqual(retried[0], 409)
        self.assertEqual(retried[3]['chains'], {str(y): [1, 2]})

    def test_lost_contact_reply_is_honored_on_retry(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x = firsts['X']
        self.open_round(rid)
        gate = ExchangeGate('POST', f'/contacts/{rid}', stage='after', drop=True)
        with running(HttpRelay(self.saddr, gate)) as relay_addr:
            body = json.dumps({'request_id': 'lost-contact', 'donor': 'tool', 'recipient': x}).encode()
            with ThreadPoolExecutor(max_workers=1) as workers:
                future = workers.submit(
                    exchange, relay_addr, 'POST', f'/contacts/{rid}', body, 'application/json',
                )
                self.assertTrue(gate.reached.wait(timeout=5))
                self.assertFalse(future.done())
                gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    future.result(timeout=5)
            # 上游其实已经实办并落库；同号同参重投（闸门已一次性消费）复领原执。
            status, _, _, replayed = self.contact(rid, 'lost-contact', 'tool', x)
            self.assertEqual(status, 200)
            self.assertEqual(replayed['status'], 'applied')
            self.assertEqual((replayed['contact_id'], replayed['seq']), (1, 1))
            records = self.contacts_list(rid)
            self.assertEqual(len(records), 1)
            station_db = sqlite3.connect(self.cs_path)
            try:
                self.assertEqual(station_db.execute('SELECT count(*) FROM contacts').fetchone()[0], 1)
            finally:
                station_db.close()

    def test_contact_request_never_arrived_then_applies(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x = firsts['X']
        self.open_round(rid)
        gate = ExchangeGate('POST', f'/contacts/{rid}', stage='before', drop=True)
        with running(HttpRelay(self.saddr, gate)) as relay_addr:
            body = json.dumps({'request_id': 'missing-contact', 'donor': 'tool', 'recipient': x}).encode()
            with ThreadPoolExecutor(max_workers=1) as workers:
                future = workers.submit(
                    exchange, relay_addr, 'POST', f'/contacts/{rid}', body, 'application/json',
                )
                self.assertTrue(gate.reached.wait(timeout=5))
                gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    future.result(timeout=5)
            self.assertEqual(self.contacts_list(rid), [])
            status, _, _, applied = self.contact(rid, 'missing-contact', 'tool', x)
            self.assertEqual(status, 201)
            self.assertEqual(applied['seq'], 1)

    def test_lost_cleanbook_reply_replays_same_book(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        z = firsts['Z']
        self.open_round(rid)
        self.contact(rid, 'lostbook-tool-x', 'tool', firsts['X'])
        gate = ExchangeGate('POST', f'/receipts/{rid}/cleanbooks', stage='after', drop=True)
        with running(HttpRelay(self.waddr, gate)) as relay_addr:
            payload = json.dumps({'request_id': 'lost-sign', 'first_ids': [z]}).encode()
            with ThreadPoolExecutor(max_workers=1) as workers:
                future = workers.submit(
                    exchange, relay_addr, 'POST', f'/receipts/{rid}/cleanbooks',
                    payload, 'application/json',
                )
                self.assertTrue(gate.reached.wait(timeout=5))
                gate.release.set()
                with self.assertRaises(RemoteDisconnected):
                    future.result(timeout=5)
            # 原签册已成立：同号同参重投复领同一册号、名单与截点。
            status, _, _, replay = self.sign(rid, 'lost-sign', [z])
            self.assertIn(status, (200, 201))
            self.assertEqual(replay['status'], 'issued')
            book_id = replay['book_id']
            self.assertEqual(replay['cutoff'], 1)
        with closing(connect_workspace(self.ws_path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM clean_books').fetchone()[0], 1)
            row = db.execute('SELECT book_id, cutoff FROM clean_books').fetchone()
            self.assertEqual((row[0], row[1]), (book_id, 1))

    def test_same_request_conflicts_and_cross_receipt(self):
        sheet_id = self.issue_sheet()
        rid1, f1 = self.receive_chain(sheet_id)
        rid2, f2 = self.receive_chain(sheet_id)
        self.open_round(rid1)
        self.open_round(rid2)

        # 接触台同号改参 -> 409。
        s, _, _, _ = self.contact(rid1, 'dup-contact', 'tool', f1['X'])
        self.assertEqual(s, 201)
        s, _, _, doc = self.contact(rid1, 'dup-contact', 'tool', f1['Y'])
        self.assertEqual(s, 409)
        self.assertIn('reason', doc)
        # 接触台同号串收件 -> 409。
        s, _, _, doc = self.contact(rid2, 'dup-contact', 'tool', f2['X'])
        self.assertEqual(s, 409)
        # 同号同参复领仍成功。
        s, _, _, again = self.contact(rid1, 'dup-contact', 'tool', f1['X'])
        self.assertEqual(s, 200)
        self.assertEqual(again['contact_id'], 1)

        # 签册同号改参 -> 409。
        s, _, _, _ = self.sign(rid1, 'dup-sign', [f1['Z']])
        self.assertIn(s, (200, 201))
        s, _, _, doc = self.sign(rid1, 'dup-sign', [f1['X']])
        self.assertEqual(s, 409)
        # 签册同号串收件 -> 409（即使名单是新收件的合法首执）。
        s, _, _, doc = self.sign(rid2, 'dup-sign', [f2['Z']])
        self.assertEqual(s, 409)
        # 引用本轮名单以外的首执 -> 409。
        s, _, _, doc = self.sign(rid2, 'outside-roster', [f1['X']])
        self.assertEqual(s, 409)

    def test_unknown_and_malformed(self):
        # 未知收件 / 册号 -> 404。
        s, _, _, _ = json_call(self.waddr, 'POST', '/receipts/999/clean', {})
        self.assertEqual(s, 404)
        s, _, _, _ = self.sign(999, 'x', [1])
        self.assertEqual(s, 404)
        s, _, _, _ = json_call(self.waddr, 'GET', '/cleanbooks/999', accept_json=True)
        self.assertEqual(s, 404)
        s, _, _, _ = json_call(self.waddr, 'GET', '/receipts/999/clean')
        self.assertEqual(s, 404)
        # 接触台未知路径编号形态 -> 404。
        status, _, _, _ = json_call(self.saddr, 'GET', '/contacts/0')
        self.assertEqual(status, 404)

        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        self.open_round(rid)
        # 格式错 -> 422：空请求号、空名单、重复首执、非正整数、同对象供受。
        for payload in (
            {'request_id': '', 'first_ids': [firsts['Z']]},
            {'request_id': 'r', 'first_ids': []},
            {'request_id': 'r', 'first_ids': [firsts['Z'], firsts['Z']]},
            {'request_id': 'r', 'first_ids': [0]},
            {'request_id': 'r', 'first_ids': ['nope']},
        ):
            s, _, _, doc = json_call(self.waddr, 'POST', f'/receipts/{rid}/cleanbooks', payload)
            self.assertEqual(s, 422, payload)
            self.assertTrue(doc.get('reason'))
        for payload in (
            {'request_id': 'c', 'donor': 'tool', 'recipient': 'tool'},
            {'request_id': 'c', 'donor': 1, 'recipient': 1},
            {'request_id': '', 'donor': 'tool', 'recipient': 1},
            {'request_id': 'c', 'donor': '1', 'recipient': 2},  # 首执须为整数类型
        ):
            s, _, _, doc = json_call(self.saddr, 'POST', f'/contacts/{rid}', payload)
            self.assertEqual(s, 422, payload)
            self.assertTrue(doc.get('reason'))
        # 额外字段不影响约定字段办理（接口按已知字段解释）。
        s, _, _, doc = json_call(
            self.saddr, 'POST', f'/contacts/{rid}',
            {'request_id': 'c-extra', 'donor': 'tool', 'recipient': firsts['Z'], 'note': 'x'},
        )
        self.assertEqual(s, 201, doc)
        # 非法 JSON 体 -> 422。
        status, _, data = http_request(
            self.waddr, 'POST', f'/receipts/{rid}/clean', b'{not-json',
            {'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 422)

    def test_snapshot_roster_at_open_ignores_later_firsts(self):
        sheet_id = self.issue_sheet()
        # overlap 收件交样时只有 Z 可唯一归位（first_id=1）。
        rid = self.upload_case(sheet_id, 'overlap')
        initial = Page(self.upload_page_data).firsts()
        self.assertEqual(set(initial), {'Z'})
        self.open_round(rid)
        _, ids = self.open_round(rid)
        self.assertEqual(ids, [int(initial['Z'])])
        # 旧页补辨 X→B，连带落 X、Y 两首执。
        _, _, page_data = http_request(self.waddr, 'GET', f'/receipts/{rid}')
        page = Page(page_data)
        form = page.forms['confirm-X']
        body = urlencode({'mark': 'X', 'slot': 'B', 'token': form.inputs['token']}).encode('ascii')
        status, _, result_data = http_request(
            self.waddr, 'POST', form.action, body, {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(status, 200, result_data)
        after = Page(result_data).firsts()
        self.assertEqual(set(after), {'X', 'Y', 'Z'})
        # 轮次名单仍是开启快照（仅 Z）。
        _, ids_again = self.open_round(rid)
        self.assertEqual(ids_again, [int(initial['Z'])])
        # 新首执不在本轮名单，签册引用 -> 409。
        s, _, _, doc = self.sign(rid, 'late-x', [int(after['X'])])
        self.assertEqual(s, 409)
        # 快照内 Z 仍可出册。
        s, _, _, issued = self.sign(rid, 'sign-z-snapshot', [int(initial['Z'])])
        self.assertIn(s, (200, 201))
        self.assertEqual(issued['first_ids'], [int(initial['Z'])])

    def upload_case(self, sheet_id: int, case: str) -> int:
        status, _, page_data = http_request(self.waddr, 'GET', f'/sheets/{sheet_id}')
        form_action = Page(page_data).forms['intake-form'].action
        boundary = 'pointwise-snapshot-boundary'
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="wet.png"\r\n'
            'Content-Type: image/png\r\n\r\n'
        ).encode('ascii') + photo_sample() + (
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="observations"\r\n\r\n'
            + '\r\n'.join(observation_case(case)) + f'\r\n--{boundary}--\r\n'
        ).encode('utf-8')
        status, headers, data = http_request(
            self.waddr, 'POST', form_action, body,
            {'Content-Type': f'multipart/form-data; boundary={boundary}'},
        )
        self.assertEqual(status, 201, data)
        self.upload_page_data = data
        return int(headers['location'].rsplit('/', 1)[-1])

    def test_web_pages_distinguish_states_and_form_flow(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, z = firsts['X'], firsts['Z']
        self.open_round(rid)
        self.contact(rid, 'web-tool-x', 'tool', x)

        status, _, data = http_request(self.waddr, 'GET', f'/receipts/{rid}/clean')
        self.assertEqual(status, 200)
        page = Page(data)
        self.assertEqual(page.elements['clean-summary']['data-state'], 'open')
        self.assertEqual(page.elements['clean-summary']['data-contact-url'],
                         f'http://127.0.0.1:{self.saddr[1]}')
        roster = {row['data-first']: row for row in page.rows['clean-first']}
        self.assertEqual(set(roster), {str(x), str(firsts['Y']), str(z)})
        contact_form = page.forms['clean-contact-form']
        self.assertEqual(contact_form.action, f'/contacts/{rid}')
        self.assertIn('tool', contact_form.choices['donor'])
        self.assertIn(str(z), contact_form.choices['donor'])
        sign_form = page.forms['clean-sign-form']
        self.assertEqual(sign_form.action, f'/receipts/{rid}/cleanbooks')
        self.assertIn('first_ids', data.decode('utf-8'))

        # 网页转触表单（urlencoded）经编册台同源入口转发，页面显示实办状态。
        form_body = urlencode({'request_id': 'web-form-x-y', 'donor': str(x), 'recipient': str(firsts['Y'])}).encode()
        status, _, result_data = http_request(
            self.waddr, 'POST', f'/contacts/{rid}', form_body, {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(status, 200, result_data)
        result_page = Page(result_data)
        self.assertEqual(result_page.elements['clean-contact-result']['data-state'], 'applied')
        applied_rows = [r for r in result_page.rows['clean-contact'] if r['data-state'] == 'applied']
        self.assertEqual([r['data-seq'] for r in applied_rows], ['1', '2'])

        # 网页签册表单只勾 Z -> 303 到洁净册页。
        sign_body = urlencode({'request_id': 'web-sign-z', 'first_ids': str(z)}).encode()
        status, headers, _ = http_request(
            self.waddr, 'POST', f'/receipts/{rid}/cleanbooks', sign_body, {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(status, 303)
        book_path = headers['location']
        self.assertRegex(book_path, r'^/cleanbooks/\d+$')
        book_status, _, book_data = http_request(self.waddr, 'GET', book_path)
        self.assertEqual(book_status, 200)
        book_page = Page(book_data)
        self.assertEqual(book_page.elements['clean-book-summary']['data-cutoff'], '2')
        self.assertEqual(book_page.rows['clean-book-entry'][0]['data-first'], str(z))
        self.assertEqual(book_page.elements['clean-book-summary']['data-receipt'], str(rid))

        # 网页签 Y（已沾色）-> 409 页面并带实执链。
        bad_body = urlencode({'request_id': 'web-sign-y-bad', 'first_ids': str(firsts['Y'])}).encode()
        bad_status, _, bad_data = http_request(
            self.waddr, 'POST', f'/receipts/{rid}/cleanbooks', bad_body, {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(bad_status, 409)
        bad_page = Page(bad_data)
        self.assertEqual(bad_page.elements['clean-sign-result']['data-state'], 'tainted')
        self.assertTrue(bad_page.rows.get('tainted-chain'))

        # 原收件页有洁净核对入口。
        _, _, receipt_data = http_request(self.waddr, 'GET', f'/receipts/{rid}')
        self.assertIn('id="clean-entry"', receipt_data.decode('utf-8'))

    def test_restart_both_servers_with_original_databases(self):
        sheet_id = self.issue_sheet()
        rid, firsts = self.receive_chain(sheet_id)
        x, y, z = firsts['X'], firsts['Y'], firsts['Z']
        self.open_round(rid)
        self.contact(rid, 'restart-tool-x', 'tool', x)  # seq1：X 沾色
        issued = self.sign(rid, 'restart-sign-z', [z])[3]  # Z 在截点 1 内洁净
        book_id = issued['book_id']
        self.assertEqual(issued['cutoff'], 1)
        # 随后 X→Y 实办（seq2），再签 Y 被拒并留档；Z 册仍冻结在截点 1。
        self.contact(rid, 'restart-x-y', x, y)
        y_rejected = self.sign(rid, 'restart-sign-y', [y])
        self.assertEqual(y_rejected[0], 409)
        self.assertEqual(y_rejected[3]['chains'], {str(y): [1, 2]})
        # 重启两端（原库路径）。
        self._stop_workbench()
        self._stop_station()
        self.station = serve_station(self.cs_path, port=0)
        self.station_thread = Thread(target=self.station.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.station_thread.start()
        self.saddr = self.station.server_address
        self.workbench = serve_workbench(
            self.ws_path, port=0, contact_url=f'http://127.0.0.1:{self.saddr[1]}',
        )
        self.workbench_thread = Thread(target=self.workbench.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.workbench_thread.start()
        self.waddr = self.workbench.server_address

        records = self.contacts_list(rid)
        self.assertEqual([r['request_id'] for r in records],
                         ['restart-tool-x', 'restart-x-y'])
        book = json_call(self.waddr, 'GET', f'/cleanbooks/{book_id}', accept_json=True)[3]
        self.assertEqual(book, {'book_id': book_id, 'receipt_id': rid, 'first_ids': [z],
                                 'cutoff': 1, 'photo_url': f'/receipts/{rid}/photo'})
        # 原号原参续办/复领：Z 册仍在；Y 拒签结果不变。
        z_replay = self.sign(rid, 'restart-sign-z', [z])
        self.assertEqual(z_replay[3]['book_id'], book_id)
        y_replay = self.sign(rid, 'restart-sign-y', [y])
        self.assertEqual(y_replay[0], 409)
        self.assertEqual(y_replay[3]['chains'], {str(y): [1, 2]})
        # 原照仍可领取。
        status, _, data = http_request(self.waddr, 'GET', f'/receipts/{rid}/photo')
        self.assertEqual((status, data), (200, photo_sample()))
        # 普通封册与旧册地址照常。
        status, _, sheet_data = http_request(self.waddr, 'GET', f'/sheets/{sheet_id}')
        seal_form = Page(sheet_data).forms['seal-form']
        status, headers, _ = http_request(
            self.waddr, 'POST', seal_form.action, b'', {'Content-Type': FORM_TYPE},
        )
        self.assertEqual(status, 303)
        old_book_path = headers['location']
        status, _, old_data = http_request(self.waddr, 'GET', old_book_path)
        self.assertEqual(status, 200)
        self.assertIn('book-summary', Page(old_data).elements)


if __name__ == '__main__':
    unittest.main(verbosity=2)
