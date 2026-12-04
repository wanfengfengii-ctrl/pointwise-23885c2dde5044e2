"""Local HTTP entry point for the independent contact station."""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from clean import MAX_BODY_BYTES
from clean.taint import parse_contact_payload
from contact_station.ledger import (
    ContactRequestConflict,
    apply_contact,
    init_station_schema,
    list_contact_records,
)


def connect_station(database: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(database, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


CONTACT_PATH = re.compile(r'^/contacts/([1-9][0-9]{0,18})$')


class StationHandler(BaseHTTPRequestHandler):
    database: str | Path

    def log_message(self, fmt: str, *args) -> None:
        # 保留默认访问日志到 stderr，便于演练时核对真实请求。
        super().log_message(fmt, *args)

    # -- 公共响应工具 -----------------------------------------------------
    def _cors(self) -> None:
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Max-Age', '600')

    def _json(self, status: int, document: dict, *, extra_headers: tuple[tuple[str, str], ...] = ()) -> None:
        body = json.dumps(document, ensure_ascii=False).encode('utf-8')
        self.send_response(HTTPStatus(status))
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        if self.headers.get('Transfer-Encoding'):
            raise ValueError('请求须提供固定长度')
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) > 1:
            raise ValueError('请求须使用一个内容长度')
        size = int(lengths[0]) if lengths else 0
        if size < 0:
            raise ValueError('请求长度无效')
        if size > MAX_BODY_BYTES:
            raise ValueError('请求体不能超过 12 MiB')
        body = self.rfile.read(size)
        if len(body) != size:
            raise ValueError('请求内容不完整')
        return body

    def _json_payload(self) -> dict:
        raw = self._body()
        if not raw:
            raise ValueError('转触请求须提交 JSON 对象')
        try:
            payload = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f'转触 JSON 格式无效：{error}') from error
        if not isinstance(payload, dict):
            raise ValueError('转触请求须为 JSON 对象')
        return payload

    def _handle_error(self, error: Exception) -> None:
        if isinstance(error, ContactRequestConflict):
            self._json(409, {'status': 'conflict', 'reason': str(error)})
        elif isinstance(error, ValueError):
            self._json(422, {'status': 'invalid', 'reason': str(error)})
        else:
            raise

    # -- 路由 -------------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors()
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == '/healthz':
            with closing(connect_station(self.database)) as db:
                db.execute('SELECT 1').fetchone()
            body = b'contact station ready\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)
            return
        match = CONTACT_PATH.fullmatch(path)
        if match is not None:
            self._get_contacts(int(match.group(1)))
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        match = CONTACT_PATH.fullmatch(path)
        if match is None:
            self.send_error(404)
            return
        self._post_contact(int(match.group(1)))

    def _get_contacts(self, receipt_id: int) -> None:
        with closing(connect_station(self.database)) as db:
            records = list_contact_records(db, receipt_id)
        self._json(200, {'receipt_id': receipt_id, 'contacts': records})

    def _post_contact(self, receipt_id: int) -> None:
        try:
            payload = self._json_payload()
            request_id, donor, recipient = parse_contact_payload(payload)
            with closing(connect_station(self.database)) as db:
                contact, replayed = apply_contact(db, receipt_id, request_id, donor, recipient)
        except (ValueError, ContactRequestConflict) as error:
            self._handle_error(error)
            return
        body = contact.wire()
        body['status'] = 'applied'
        self._json(200 if replayed else 201, body)


def serve_station(database: str | Path, port: int = 8001) -> ThreadingHTTPServer:
    path = Path(database).resolve()
    with closing(connect_station(path)) as db:
        init_station_schema(db)

    class Handler(StationHandler):
        pass

    Handler.database = path
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description='启动转触接触台')
    parser.add_argument('--database', type=Path, default=Path('contacts.sqlite3'))
    parser.add_argument('--port', type=int, default=8001)
    args = parser.parse_args()
    with serve_station(args.database, args.port) as server:
        host, port = server.server_address
        print(f'接触台 http://{host}:{port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
