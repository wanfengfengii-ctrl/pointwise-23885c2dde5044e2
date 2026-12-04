from html import escape
from urllib.parse import parse_qs

from placement.results import MarkPlacement


def render_confirmation_form(receipt_id: int, row: MarkPlacement) -> str:
    mark = escape(row.mark)
    # Each pending stroke can ultimately accept only one slot. Its pages share this retry key.
    token = escape(f'page-{receipt_id}-{row.mark}')
    options = ''.join(f'<option value="{escape(slot)}">{escape(slot)}</option>' for slot in row.options)
    return (
        f'<form id="confirm-{mark}" method="post" action="/receipts/{receipt_id}/confirm">'
        f'<input type="hidden" name="mark" value="{mark}">'
        f'<input type="hidden" name="token" value="{token}">'
        f'<label>确认 {mark} 的落点 <select name="slot" required>{options}</select></label>'
        '<button>确认落点</button></form>'
    )


def parse_confirmation_form(body: bytes) -> tuple[str, str, str]:
    fields = parse_qs(
        body.decode('utf-8'), keep_blank_values=True, strict_parsing=True,
        encoding='utf-8', errors='strict', max_num_fields=3,
    )
    keys = ('mark', 'slot', 'token')
    if set(fields) != set(keys) or any(len(fields[key]) != 1 for key in keys):
        raise ValueError('补辨表单须各提供一个笔号、位标和确认标识')
    return fields['mark'][0], fields['slot'][0], fields['token'][0]
