"""Local HTTP entry point for the independent contact station."""
import argparse
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def connect_station(database: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(database, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


class StationHandler(BaseHTTPRequestHandler):
    database: str | Path

    def do_GET(self) -> None:
        if self.path != '/healthz':
            self.send_error(404)
            return
        with closing(connect_station(self.database)) as db:
            db.execute('SELECT 1').fetchone()
        body = b'contact station ready\n'
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve_station(database: str | Path, port: int = 8001) -> ThreadingHTTPServer:
    class Handler(StationHandler):
        pass

    Handler.database = database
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
