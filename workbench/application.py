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

from intake.receipts import init_intake_schema, load_receipt, submit_photo
from layout.catalog import init_layout_schema
from layout.issue import issue_sheet
from placement.confirmations import confirm_mark
from placement.ledger import init_placement_schema
from samplebook.read import read_book
from samplebook.seal import seal_book
from samplebook.snapshots import FrozenBook, init_book_schema
from workbench.confirmation_form import parse_confirmation_form
from workbench.intake_form import parse_intake_form
from workbench.receipt_page import render_receipt, view_receipt
from workbench.sheet_page import view_sheet


MAX_BODY_BYTES = 12 * 1024 * 1024
RESOURCE = re.compile(r'/(sheets|receipts|books)/([1-9][0-9]{0,18})(?:/([a-z]+))?')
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


def serve_workbench(database: str | Path, host: str = '127.0.0.1', port: int = 8000) -> ThreadingHTTPServer:
    path = Path(database).resolve()
    init_workspace(path)

    class Handler(WorkbenchHandler):
        database = path

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description='启动社区修复画室试色交样台')
    parser.add_argument('--database', type=Path, default=Path('workspace.sqlite3'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    with serve_workbench(args.database, args.host, args.port) as server:
        host, port = server.server_address
        print(f'试色交样台 http://{host}:{port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
