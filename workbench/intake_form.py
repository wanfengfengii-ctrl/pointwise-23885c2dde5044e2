from email import policy
from email.parser import BytesParser
from html import escape

from layout.sheets import IssuedSheet


def render_intake_form(sheet: IssuedSheet) -> str:
    known_slots = '、'.join(escape(slot.name) for slot in sheet.spec.slots)
    return (
        f'<form id="intake-form" method="post" action="/sheets/{sheet.sheet_id}/photos" '
        'enctype="multipart/form-data">'
        '<label>湿样照片 <input type="file" name="photo" accept="image/*" required></label>'
        f'<label>逐笔观察 <small>本单位标：{known_slots}。每行一笔，例如 X=A,B。</small>'
        '<textarea name="observations" rows="5" required></textarea></label>'
        '<button>交样</button></form>'
    )


def parse_intake_form(
    content_type: str, body: bytes
) -> tuple[str, bytes, list[tuple[str, list[str]]]]:
    if '\n' in content_type or '\r' in content_type:
        raise ValueError('上传格式无效')
    header = f'Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n'
    message = BytesParser(policy=policy.default).parsebytes(header.encode('ascii') + body)
    if message.get_content_type() != 'multipart/form-data' or not message.is_multipart() or message.defects:
        raise ValueError('请从交样表单上传一张照片和逐笔观察')
    parts = {}
    for part in message.iter_parts():
        field = part.get_param('name', header='Content-Disposition')
        if (
            field not in ('photo', 'observations') or field in parts or part.is_multipart()
            or part.get_content_disposition() != 'form-data' or part.defects
        ):
            raise ValueError('交样只接受一张照片和一份观察')
        parts[field] = part
    if set(parts) != {'photo', 'observations'}:
        raise ValueError('交样须有照片和逐笔观察')
    photo = parts['photo']
    filename = photo.get_filename()
    if filename is None:
        raise ValueError('请选择要上传的照片')
    content = photo.get_payload(decode=True)
    text = parts['observations'].get_payload(decode=True).decode('utf-8')
    observations = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        mark, separator, slots = line.partition('=')
        if not separator:
            raise ValueError(f'第 {line_number} 行须使用 笔号=位标')
        options = [option.strip() for option in slots.split(',')] if slots.strip() else []
        observations.append((mark.strip(), options))
    return filename, content, observations
