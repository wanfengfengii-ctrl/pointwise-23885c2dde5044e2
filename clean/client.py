"""编册台访问独立接触台的真实 HTTP 客户端。

接触台与编册台各自落库；签册时编册台按请求号向接触台核清实办序列。
网络失败、断联丢答或上游异常都归纳为 :class:`ContactUnavailable`，
由办理层转成 202 待核，同参重投可继续查办。
"""
import json
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit

from clean import CONTACT_TIMEOUT, ContactUnavailable


def _request(base_url: str, method: str, path: str, payload: object | None = None):
    parts = urlsplit(base_url)
    host = parts.hostname or '127.0.0.1'
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    prefix = parts.path.rstrip('/')
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    headers = {'Content-Type': 'application/json; charset=utf-8'} if body is not None else {}
    try:
        with closing(HTTPConnection(host, port, timeout=CONTACT_TIMEOUT)) as connection:
            connection.request(method, prefix + path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, data
    except (OSError, HTTPException) as error:
        raise ContactUnavailable(f'接触台连接失败：{error}') from error


def _decode_json(data: bytes) -> dict:
    try:
        document = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ContactUnavailable(f'接触台回包无法核清：{error}') from error
    if not isinstance(document, dict):
        raise ContactUnavailable('接触台回包格式异常')
    return document


def fetch_contacts(base_url: str | None, receipt_id: int) -> list[dict]:
    """读取某收件的全部转触记录（实办与暂候）。未配置接触台时视为空台账。"""
    if not base_url:
        return []
    status, _, data = _request(base_url, 'GET', f'/contacts/{receipt_id}')
    if status != 200:
        raise ContactUnavailable(f'接触台查询返回 {status}')
    document = _decode_json(data)
    contacts = document.get('contacts')
    if not isinstance(contacts, list):
        raise ContactUnavailable('接触台回包缺少 contacts 数组')
    return [item for item in contacts if isinstance(item, dict)]


def post_contact(base_url: str, receipt_id: int, payload: dict) -> tuple[int, dict]:
    """把一笔转触登记转发给接触台，返回 (HTTP 状态, JSON 体)。"""
    status, _, data = _request(base_url, 'POST', f'/contacts/{receipt_id}', payload)
    return status, _decode_json(data)
