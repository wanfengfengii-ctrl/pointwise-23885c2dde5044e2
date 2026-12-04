import base64
import json
import unittest
from contextlib import closing
from dataclasses import dataclass, field
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from workbench.application import connect_workspace, serve_workbench


SAMPLES = Path(__file__).resolve().parent.parent / 'samples'
FORM_TYPE = 'application/x-www-form-urlencoded'
SAMPLE_NAME = 'wet.png'


def load_layout() -> dict:
    return json.loads((SAMPLES / 'sheet.json').read_text(encoding='utf-8'))


def observation_case(name: str) -> list[str]:
    return json.loads((SAMPLES / 'cases.json').read_text(encoding='utf-8'))[name]


def photo_sample(name: str = 'wet-a') -> bytes:
    return base64.b64decode((SAMPLES / f'{name}.b64').read_text(encoding='ascii').strip(), validate=True)


@dataclass
class Form:
    action: str
    inputs: dict[str, str] = field(default_factory=dict)
    choices: dict[str, list[str]] = field(default_factory=dict)


class Page(HTMLParser):
    def __init__(self, raw: bytes):
        super().__init__()
        self.elements: dict[str, dict] = {}
        self.forms: dict[str, Form] = {}
        self.rows: dict[str, list[dict]] = {}
        self.layers: list[str] = []
        self._form: Form | None = None
        self._select: str | None = None
        self.feed(raw.decode('utf-8'))
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        element_id = attrs.get('id')
        kind = attrs.get('data-kind')
        if element_id:
            self.elements[element_id] = attrs
        if kind:
            self.rows.setdefault(kind, []).append(attrs)
        if tag == 'li' and 'data-layer' in attrs:
            self.layers.append(attrs['data-layer'])
        if tag == 'form' and element_id:
            self._form = Form(attrs['action'])
            self.forms[element_id] = self._form
        if self._form is None:
            return
        if tag == 'input' and attrs.get('type') == 'hidden':
            self._form.inputs[attrs['name']] = attrs['value']
        if tag == 'select':
            self._select = attrs['name']
            self._form.choices[self._select] = []
        if tag == 'option' and self._select is not None:
            self._form.choices[self._select].append(attrs['value'])

    def handle_endtag(self, tag):
        if tag == 'select':
            self._select = None
        if tag == 'form':
            self._form = None

    def placements(self) -> dict[str, str]:
        return {
            row['data-mark']: row['data-slot'] for row in self.rows.get('placement', [])
            if row['data-state'] == 'placed'
        }

    def pending(self) -> dict[str, list[str]]:
        return {
            row['data-mark']: self.forms[f"confirm-{row['data-mark']}"].choices['slot']
            for row in self.rows.get('placement', []) if row['data-state'] == 'pending'
        }

    def firsts(self, kind: str = 'placement') -> dict[str, str]:
        return {row['data-mark']: row['data-first'] for row in self.rows.get(kind, []) if 'data-first' in row}

    def pairs(self, kind: str) -> list[list[str]]:
        return [[row['data-mark'], row['data-slot']] for row in self.rows.get(kind, [])]


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def page(self) -> Page:
        return Page(self.body)


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'workbench.sqlite3'
        self._server = None
        self.addCleanup(self.stop)
        self.start()

    def start(self):
        self._server = serve_workbench(self.path, port=0)
        self._thread = Thread(target=self._server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self._thread.start()

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=5)
            self.assertFalse(self._thread.is_alive())
            self._server = None

    def reopen(self):
        self.stop()
        self.start()

    def call(self, method: str, path: str, body: bytes | None = None, content_type: str = '') -> Response:
        host, port = self._server.server_address
        with closing(HTTPConnection(host, port, timeout=5)) as connection:
            headers = {'Content-Type': content_type} if content_type else {}
            connection.request(method, path, body=body, headers=headers)
            reply = connection.getresponse()
            return Response(reply.status, {name.lower(): value for name, value in reply.getheaders()}, reply.read())

    def issue(self, layout: dict | None = None) -> str:
        new_sheet = self.call('GET', '/')
        self.assertEqual(new_sheet.status, 200)
        action = new_sheet.page.forms['issue-form'].action
        body = urlencode({'layout': json.dumps(layout if layout is not None else load_layout())}).encode('ascii')
        reply = self.call('POST', action, body, FORM_TYPE)
        self.assertEqual(reply.status, 303, reply.body)
        return reply.headers['location']

    def issue_json(self, layout: dict) -> Response:
        return self.call('POST', '/sheets', json.dumps(layout).encode('utf-8'), 'application/json')

    def upload(self, sheet: str, lines: list[str], photo: bytes | None = None) -> Response:
        sheet_page = self.call('GET', sheet)
        self.assertEqual(sheet_page.status, 200)
        form = sheet_page.page.forms['intake-form']
        self.assertEqual(form.action, f'{sheet}/photos')
        boundary = 'pointwise-wet-sample'
        picture = photo_sample() if photo is None else photo
        body = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="{SAMPLE_NAME}"\r\n'
            'Content-Type: image/png\r\n\r\n'
        ).encode('ascii') + picture + (
            f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="observations"\r\n\r\n'
            + '\r\n'.join(lines) + f'\r\n--{boundary}--\r\n'
        ).encode('utf-8')
        return self.call('POST', form.action, body, f'multipart/form-data; boundary={boundary}')

    def receive(self, sheet: str, case: str) -> tuple[str, Page]:
        reply = self.upload(sheet, observation_case(case))
        self.assertEqual(reply.status, 201, reply.body)
        return reply.headers['location'], reply.page

    def get_page(self, path: str) -> Page:
        reply = self.call('GET', path)
        self.assertEqual(reply.status, 200, reply.body)
        return reply.page

    def receipt_id(self, path: str) -> str:
        return path.rsplit('/', 1)[-1]

    def post_form(self, form: Form, **values: str) -> Response:
        fields = form.inputs | values
        return self.call('POST', form.action, urlencode(fields).encode('ascii'), FORM_TYPE)

    def confirm(self, old_form: Form, slot: str) -> Response:
        self.assertIn(slot, old_form.choices['slot'])
        return self.post_form(old_form, slot=slot)

    def seal(self, sheet: str) -> tuple[str, Page]:
        reply = self.post_form(self.get_page(sheet).forms['seal-form'])
        self.assertEqual(reply.status, 303, reply.body)
        path = reply.headers['location']
        return path, self.get_page(path)

    def counts(self) -> dict[str, int]:
        names = ('sheets', 'sheet_slots', 'photos', 'original_marks', 'first_placements',
                 'confirmations', 'books', 'book_entries')
        with closing(connect_workspace(self.path)) as db:
            return {name: db.execute(f'SELECT count(*) FROM {name}').fetchone()[0] for name in names}


def emit_scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    record = {
        'case_id': case_id,
        'input': inputs,
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': code_paths,
        'oracle': oracle,
    }
    print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)
