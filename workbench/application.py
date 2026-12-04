import argparse
import json
import re
import sqlite3
from contextlib import closing
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from clean import CleanConflict, ContactUnavailable
from clean.client import fetch_contacts, post_contact
from clean.store import (
    get_clean_round,
    init_clean_schema,
    load_clean_book,
    open_clean_round,
    submit_cleanbook,
)
from clean.taint import (
    form_object,
    normalize_first_ids,
    normalize_request_id,
    parse_contact_payload,
)
from intake.receipts import init_intake_schema, load_receipt, submit_photo
from layout.catalog import init_layout_schema
from layout.issue import issue_sheet
from placement.confirmations import confirm_mark
from placement.ledger import init_placement_schema
from samplebook.read import read_book
from samplebook.seal import seal_book
from samplebook.snapshots import FrozenBook, init_book_schema
from workbench.clean_page import render_clean_book, render_clean_round
from workbench.confirmation_form import parse_confirmation_form
from workbench.intake_form import parse_intake_form
from workbench.receipt_page import render_receipt, view_receipt
from workbench.sheet_page import view_sheet


MAX_BODY_BYTES = 12 * 1024 * 1024
RESOURCE = re.compile(r'/(sheets|receipts|books)/([1-9][0-9]{0,18})(?:/([a-z]+))?')
CLEAN_OPEN_GET = re.compile(r'^/receipts/([1-9][0-9]{0,18})/clean$')
CLEAN_BOOKS_POST = re.compile(r'^/receipts/([1-9][0-9]{0,18})/cleanbooks$')
CLEAN_BOOK_READ = re.compile(r'^/cleanbooks/([1-9][0-9]{0,18})$')
CONTACT_GATEWAY = re.compile(r'^/contacts/([1-9][0-9]{0,18})$')
STYLE = '''
body {font: 1rem/1.55 system-ui, sans-serif; color: #271f1a; background: #f7f2e7; margin: 0}
main, nav {max-width: 58rem; margin: auto; padding: 1rem}
h1, h2 {line-height: 1.2} a {color: #684023} table {width: 100%; border-collapse: collapse}
th, td {border-bottom: 1px solid #c9bdad; text-align: left; padding: .55rem}
form {margin: .65rem 0} label {display: block} small {display: block}
button, select, input, textarea {font: inherit} button {margin: .35rem 0; padding: .35rem .7rem}
textarea {display: block; width: min(100%, 46rem); box-sizing: border-box}
[data-state=conflict] {border-left: .3rem solid #984131; padding: .65rem}
'''


def connect_workspace(database: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(database, isolation_level=None)
    db.execute('PRAGMA foreign_keys = ON')
    return db


def init_workspace(database: str | Path) -> None:
    with closing(connect_workspace(database)) as db:
        init_layout_schema(db)
        init_intake_schema(db)
        init_placement_schema(db)
        init_book_schema(db)
        init_clean_schema(db)


def _issue_page() -> str:
    return (
        '<h1>签发试色单</h1>'
        '<form id="issue-form" method="post" action="/sheets">'
        '<label>纸样布局 JSON <small>填写纸幅、材料层、材料先后约束和具名格位。</small>'
        '<textarea name="layout" rows="14" required></textarea></label>'
        '<button>定版签发</button></form>'
    )


def _book_page(book: FrozenBook) -> str:
    layers = ''.join(f'<li data-layer="{escape(name)}">{escape(name)}</li>' for name in book.layer_order)
    rows = ''.join(
        f'<tr data-kind="book-entry" data-position="{row.position}" data-mark="{escape(row.mark)}" '
        f'data-slot="{escape(row.slot)}" data-layer="{escape(row.layer)}" data-receipt="{row.receipt_id}" '
        f'data-first="{row.first_id}" data-grid-row="{row.row}" data-grid-column="{row.column}">'
        f'<td>{row.position}</td><th scope="row">{escape(row.mark)}</th>'
        f'<td>{escape(row.slot)} ({row.row}, {row.column})</td><td>{escape(row.layer)}</td>'
        f'<td><a href="/receipts/{row.receipt_id}">收件 {row.receipt_id}</a> · '
        f'<a href="/receipts/{row.receipt_id}/photo" download>{escape(row.filename)}</a></td>'
        f'<td>{row.first_id}</td></tr>'
        for row in book.entries
    )
    return (
        f'<h1 id="book-summary" data-book="{book.book_id}">成样册 {book.book_id}</h1>'
        f'<p><a href="/sheets/{book.sheet_id}">试色单 {book.sheet_id}</a></p>'
        f'<h2>出版材料序</h2><ol>{layers}</ol><h2>封存试色</h2>'
        '<table><thead><tr><th>序次</th><th>笔号</th><th>位标</th><th>材料</th>'
        f'<th>原件出处</th><th>首执</th></tr></thead><tbody>{rows}</tbody></table>'
    )


class RequestTooLarge(ValueError):
    pass


class WorkbenchHandler(BaseHTTPRequestHandler):
    database: str | Path
    contact_url: str | None = None

    def do_GET(self) -> None:
        self._dispatch('GET')

    def do_POST(self) -> None:
        self._dispatch('POST')

    def _dispatch(self, method: str) -> None:
        try:
            path = urlsplit(self.path).path
            with closing(connect_workspace(self.database)) as db:
                if method == 'GET':
                    self._get(db, path)
                else:
                    self._post(db, path)
        except KeyError as error:
            self._error(404, str(error.args[0]))
        except RequestTooLarge as error:
            self._error(413, str(error))
        except ValueError as error:
            self._error(422, str(error))

    def _resource(self, path: str) -> tuple[str, int, str | None]:
        match = RESOURCE.fullmatch(path)
        if match is None:
            raise KeyError('找不到工作台页面')
        kind, number, action = match.groups()
        object_id = int(number)
        if object_id >= 2**63:
            raise KeyError('找不到工作台页面')
        return kind, object_id, action

    def _get(self, db: sqlite3.Connection, path: str) -> None:
        match = CLEAN_OPEN_GET.fullmatch(path)
        if match is not None:
            self._clean_round_page(db, int(match.group(1)))
            return
        match = CLEAN_BOOK_READ.fullmatch(path)
        if match is not None:
            self._clean_book_read(db, int(match.group(1)))
            return
        match = CONTACT_GATEWAY.fullmatch(path)
        if match is not None:
            self._contact_gateway_get(int(match.group(1)))
            return
        if path in ('/', '/sheets/new'):
            self._page(200, '签发试色单', _issue_page())
            return
        kind, object_id, action = self._resource(path)
        match kind, action:
            case 'sheets', None:
                self._page(200, '试色单', view_sheet(db, object_id))
            case 'receipts', None:
                self._page(200, '照片收件', view_receipt(db, object_id))
            case 'receipts', 'photo':
                receipt = load_receipt(db, object_id)
                self._respond(200, 'application/octet-stream', receipt.photo.content, attachment=True)
            case 'books', None:
                self._page(200, '成样册', _book_page(read_book(db, object_id)))
            case _:
                raise KeyError('找不到工作台页面')

    def _post(self, db: sqlite3.Connection, path: str) -> None:
        match = CLEAN_OPEN_GET.fullmatch(path)
        if match is not None:
            self._clean_open(db, int(match.group(1)))
            return
        match = CLEAN_BOOKS_POST.fullmatch(path)
        if match is not None:
            self._clean_books(db, int(match.group(1)))
            return
        match = CONTACT_GATEWAY.fullmatch(path)
        if match is not None:
            self._contact_gateway_post(db, int(match.group(1)))
            return
        if path == '/sheets':
            sheet = issue_sheet(db, self._layout_payload())
            self._redirect(f'/sheets/{sheet.sheet_id}')
            return
        kind, object_id, action = self._resource(path)
        match kind, action:
            case 'sheets', 'photos':
                filename, content, observations = parse_intake_form(
                    self.headers.get('Content-Type', ''), self._body()
                )
                receipt, view = submit_photo(db, object_id, filename, content, observations)
                self._page(
                    201, '照片已收件', render_receipt(receipt, view),
                    location=f'/receipts/{receipt.receipt_id}',
                )
            case 'receipts', 'confirm':
                if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                    raise ValueError('请使用原收件页的补辨表单')
                mark, slot, token = parse_confirmation_form(self._body())
                outcome = confirm_mark(db, object_id, mark, slot, token)
                status = 409 if outcome.conflict is not None else 200
                self._page(status, '照片收件', render_receipt(outcome.receipt, outcome.current, outcome))
            case 'sheets', 'books':
                self._body()
                book = seal_book(db, object_id)
                self._redirect(f'/books/{book.book_id}')
            case _:
                raise KeyError('找不到办理入口')

    def _layout_payload(self) -> object:
        content_type = self.headers.get_content_type()
        text = self._body().decode('utf-8')
        if content_type == 'application/x-www-form-urlencoded':
            values = parse_qs(text, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            if set(values) != {'layout'} or len(values['layout']) != 1:
                raise ValueError('签单表单须提交一份纸样布局')
            text = values['layout'][0]
        elif content_type != 'application/json':
            raise ValueError('纸样须使用 JSON 布局或签单表单提交')
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise ValueError(f'纸样 JSON 第 {error.lineno} 行格式无效') from error

    # -- 洁净对照办理（CLEAN.md） ----------------------------------------
    def _json_response(self, status: int, document: dict) -> None:
        body = json.dumps(document, ensure_ascii=False).encode('utf-8')
        self._respond(status, 'application/json; charset=utf-8', body)

    def _wants_json(self) -> bool:
        return self.headers.get_content_type() == 'application/json'

    def _accepts_json(self) -> bool:
        return 'application/json' in (self.headers.get('Accept') or '').lower()

    def _read_json_object(self) -> dict:
        try:
            payload = json.loads(self._body().decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f'请求 JSON 格式无效：{error}') from error
        if not isinstance(payload, dict):
            raise ValueError('请求须为 JSON 对象')
        return payload

    def _clean_round_page(self, db: sqlite3.Connection, receipt_id: int) -> None:
        try:
            page = render_clean_round(db, receipt_id, self.contact_url)
        except KeyError as error:
            self._error(404, str(error.args[0]))
            return
        self._page(200, '洁净核对轮', page)

    def _clean_open(self, db: sqlite3.Connection, receipt_id: int) -> None:
        if self._wants_json():
            try:
                self._read_json_object()  # 契约体为 {}；对象即可
                existed = get_clean_round(db, receipt_id) is not None
                round_ = open_clean_round(db, receipt_id)
            except KeyError as error:
                self._json_response(404, {'reason': str(error.args[0])})
                return
            except RequestTooLarge as error:
                self._json_response(413, {'reason': str(error)})
                return
            except ValueError as error:
                self._json_response(422, {'reason': str(error)})
                return
            self._json_response(
                200 if existed else 201,
                {'receipt_id': receipt_id, 'first_ids': list(round_.first_ids)},
            )
            return
        # 网页表单：开启后回到同一轮页面。
        self._body()
        try:
            open_clean_round(db, receipt_id)
        except KeyError as error:
            self._error(404, str(error.args[0]))
            return
        self._redirect(f'/receipts/{receipt_id}/clean')

    def _clean_book_read(self, db: sqlite3.Connection, book_id: int) -> None:
        try:
            book = load_clean_book(db, book_id)
        except KeyError as error:
            if self._accepts_json():
                self._json_response(404, {'reason': str(error.args[0])})
            else:
                self._error(404, str(error.args[0]))
            return
        if self._accepts_json():
            self._json_response(200, {
                'book_id': book.book_id,
                'receipt_id': book.receipt_id,
                'first_ids': list(book.first_ids),
                'cutoff': book.cutoff,
                'photo_url': f'/receipts/{book.receipt_id}/photo',
            })
            return
        self._page(200, f'洁净册 {book.book_id}', render_clean_book(db, book))

    def _clean_books(self, db: sqlite3.Connection, receipt_id: int) -> None:
        if self._wants_json():
            try:
                payload = self._read_json_object()
                request_id = normalize_request_id(payload.get('request_id'))
                first_ids = normalize_first_ids(payload.get('first_ids'))
                result = submit_cleanbook(
                    db, self.contact_url, receipt_id, request_id, first_ids,
                )
            except KeyError as error:
                self._json_response(404, {'reason': str(error.args[0])})
                return
            except CleanConflict as error:
                self._json_response(409, {'status': 'conflict', 'reason': str(error)})
                return
            except RequestTooLarge as error:
                self._json_response(413, {'reason': str(error)})
                return
            except ValueError as error:
                self._json_response(422, {'reason': str(error)})
                return
            self._json_response(result.status, result.body)
            return

        # 网页签册表单：first_ids 为同名复选框的多个值。
        fields = parse_qs(self._body().decode('utf-8'), keep_blank_values=True)
        raw_request = fields.get('request_id', [''])[0]
        try:
            request_id = normalize_request_id(raw_request)
            first_ids = normalize_first_ids(fields.get('first_ids', []))
        except ValueError as error:
            page = render_clean_round(db, receipt_id, self.contact_url, feedback={
                'scope': 'sign', 'status': 422, 'request_id': raw_request,
                'first_ids': fields.get('first_ids', []), 'body': {'reason': str(error)},
            })
            self._page(422, '无法签册', page)
            return
        try:
            result = submit_cleanbook(
                db, self.contact_url, receipt_id, request_id, first_ids,
            )
        except KeyError as error:
            self._error(404, str(error.args[0]))
            return
        except CleanConflict as error:
            page = render_clean_round(db, receipt_id, self.contact_url, feedback={
                'scope': 'sign', 'status': 409, 'request_id': request_id,
                'first_ids': list(first_ids),
                'body': {'status': 'conflict', 'request_id': request_id, 'reason': str(error)},
            })
            self._page(409, '洁净核对', page)
            return
        if result.body.get('status') == 'issued':
            self._redirect(f"/cleanbooks/{result.body['book_id']}")
            return
        page = render_clean_round(db, receipt_id, self.contact_url, feedback={
            'scope': 'sign', 'status': result.status, 'request_id': request_id,
            'first_ids': list(first_ids), 'replayed': result.replayed,
            'body': result.body,
        })
        self._page(result.status, '洁净核对', page)

    def _contact_gateway_get(self, receipt_id: int) -> None:
        try:
            contacts = fetch_contacts(self.contact_url, receipt_id)
        except ContactUnavailable as error:
            self._json_response(502, {'reason': str(error)})
            return
        self._json_response(200, {'receipt_id': receipt_id, 'contacts': contacts})

    def _contact_gateway_post(self, db: sqlite3.Connection, receipt_id: int) -> None:
        """网页转触表单的同源办理入口：按相同规则转发给独立接触台。"""
        if self._wants_json():
            try:
                payload = self._read_json_object()
                request_id, donor, recipient = parse_contact_payload(payload)
                forward = {
                    'request_id': request_id,
                    'donor': int(donor) if donor.isdigit() else donor,
                    'recipient': int(recipient) if recipient.isdigit() else recipient,
                }
            except RequestTooLarge as error:
                self._json_response(413, {'reason': str(error)})
                return
            except ValueError as error:
                self._json_response(422, {'reason': str(error)})
                return
            if not self.contact_url:
                self._json_response(503, {'reason': '编册台未配置接触台地址（--contact-url）'})
                return
            try:
                status, document = post_contact(self.contact_url, receipt_id, forward)
            except ContactUnavailable as error:
                self._json_response(202, {
                    'status': 'pending', 'request_id': request_id, 'reason': str(error),
                })
                return
            self._json_response(status, document)
            return

        fields = parse_qs(self._body().decode('utf-8'), keep_blank_values=True)
        raw_request = fields.get('request_id', [''])[0]
        raw_donor = fields.get('donor', [''])[0]
        raw_recipient = fields.get('recipient', [''])[0]
        preset = {'request_id': raw_request, 'donor': raw_donor, 'recipient': raw_recipient}

        def render_feedback(http_status: int, body: dict, *, replayed: bool = False) -> None:
            page = render_clean_round(db, receipt_id, self.contact_url, feedback={
                'scope': 'contact', 'status': http_status, 'body': body, 'contact': preset,
                'replayed': replayed,
            })
            self._page(http_status, '洁净核对', page)

        try:
            request_id = normalize_request_id(raw_request)
            donor = form_object(raw_donor)
            recipient = form_object(raw_recipient)
            if donor == recipient:
                raise ValueError('供方与受方须为不同对象')
        except ValueError as error:
            render_feedback(422, {'reason': str(error)})
            return
        if not self.contact_url:
            render_feedback(503, {'reason': '编册台未配置接触台地址（--contact-url），请用第二条命令连接两端'})
            return
        forward = {
            'request_id': request_id,
            'donor': int(donor) if donor.isdigit() else donor,
            'recipient': int(recipient) if recipient.isdigit() else recipient,
        }
        try:
            status, document = post_contact(self.contact_url, receipt_id, forward)
        except ContactUnavailable as error:
            render_feedback(202, {'status': 'pending', 'request_id': request_id, 'reason': str(error)})
            return
        # 网页表单沿用原收件页办理约定：成功回 200 HTML（JSON 接口仍用 201/200）。
        html_status = 200 if 200 <= status < 300 else status
        render_feedback(html_status, document, replayed=(status == 200))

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
            raise RequestTooLarge('请求不能超过 12 MiB')
        body = self.rfile.read(size)
        if len(body) != size:
            raise ValueError('请求内容不完整')
        return body

    def _error(self, status: int, message: str) -> None:
        title = '未找到' if status == 404 else '无法办理'
        self._page(status, title, f'<h1>{title}</h1><p>{escape(message)}</p>')

    def _redirect(self, location: str) -> None:
        self._page(303, '继续办理', f'<p><a href="{location}">继续办理</a></p>', location=location)

    def _page(self, status: int, title: str, body: str, *, location: str | None = None) -> None:
        html = (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)} · 试色交样台</title><style>{STYLE}</style>'
            f'<nav><a href="/">试色交样台</a></nav><main>{body}</main></html>'
        )
        self._respond(status, 'text/html; charset=utf-8', html.encode('utf-8'), location=location)

    def _respond(
        self, status: int, content_type: str, body: bytes, *,
        location: str | None = None, attachment: bool = False,
    ) -> None:
        self.send_response(HTTPStatus(status))
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        if location is not None:
            self.send_header('Location', location)
        if attachment:
            self.send_header('Content-Disposition', 'attachment')
        self.end_headers()
        self.wfile.write(body)


def serve_workbench(
    database: str | Path,
    host: str = '127.0.0.1',
    port: int = 8000,
    contact_url: str | None = None,
) -> ThreadingHTTPServer:
    path = Path(database).resolve()
    init_workspace(path)
    normalized_contact = contact_url.rstrip('/') if contact_url else None

    class Handler(WorkbenchHandler):
        database = path
        contact_url = normalized_contact

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description='启动社区修复画室试色交样台（编册台）')
    parser.add_argument('--database', type=Path, default=Path('workspace.sqlite3'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument(
        '--contact-url',
        default=None,
        help='独立接触台地址，例如 http://127.0.0.1:8001；洁净签册据此核清转触序列',
    )
    args = parser.parse_args()
    with serve_workbench(args.database, args.host, args.port, args.contact_url) as server:
        host, port = server.server_address
        print(f'试色交样台 http://{host}:{port}/', flush=True)
        if args.contact_url:
            print(f'接触台对接 {args.contact_url}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
