"""洁净核对轮网页与洁净册页的服务端渲染。

页面只承担办理与核对：转触登记表单走编册台同一路径的办理入口，
由编册台按相同规则转发接触台；状态行用 data-state 区分
``applied`` / ``pending`` / ``conflict``，暂候与冲突均带可读原因。
"""
import sqlite3
import uuid
from html import escape

from clean.client import fetch_contacts
from clean.store import CleanBook, CleanRound, get_clean_round, list_clean_books
from intake.receipts import load_receipt
from placement.ledger import FirstPlacement, load_first_placements


def _object_text(value: object, placements: dict[int, FirstPlacement]) -> str:
    if value == 'tool':
        return '刮片 tool（起初沾色）'
    try:
        first_id = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(value)
    first = placements.get(first_id)
    if first is not None:
        return f'首执 {first_id}（{first.mark} → {first.slot}）'
    return f'首执 {first_id}'


def _chain_table(chains: dict[str, list[int]], placements: dict[int, FirstPlacement],
                 records_by_contact: dict[int, dict]) -> str:
    rows = []
    for first_key, chain in chains.items():
        try:
            first_id = int(first_key)
        except ValueError:
            first_id = None
        first = placements.get(first_id) if first_id is not None else None
        target = f'{escape(first.mark)}（首执 {first_key} → {escape(first.slot)}）' if first else f'首执 {escape(first_key)}'
        steps = ''.join(
            f'<li>传播执号 <code>{contact_id}</code>'
            + (
                f'（实办序号 {records_by_contact[contact_id]["seq"]}，'
                f'{escape(str(records_by_contact[contact_id].get("donor")))} → '
                f'{escape(str(records_by_contact[contact_id].get("recipient")))}）'
                if contact_id in records_by_contact
                else ''
            )
            + '</li>'
            for contact_id in chain
        )
        rows.append(
            f'<tr data-kind="tainted-chain" data-first="{escape(first_key)}" data-chain="{"-".join(map(str, chain))}">'
            f'<th scope="row">{target}</th><td><ol>{steps}</ol></td></tr>'
        )
    return (
        '<table><thead><tr><th>失格原笔</th><th>从刮片起的实际传播执号链</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
    )


def _contact_feedback(feedback: dict) -> str:
    body = feedback.get('body') or {}
    status = feedback.get('status', 200)
    if status == 202 or body.get('status') == 'pending':
        return (
            '<section id="clean-contact-result" data-state="pending"><h2>转触暂候</h2>'
            f'<p>{escape(str(body.get("reason", "接触台失答，转触待核")))}</p>'
            '<p>同请求号同参重新提交可继续查办或复领。</p></section>'
        )
    if status >= 400 or body.get('status') in ('conflict', 'invalid'):
        reason = escape(str(body.get('reason') or body.get('error') or '转触办理未完成'))
        return (
            f'<section id="clean-contact-result" data-state="conflict"><h2>转触冲突</h2>'
            f'<p>{reason}</p><p>同请求号改参或串收件会被拒绝；请改用新请求号或核对参数。</p></section>'
        )
    state = 'replayed' if feedback.get('replayed') else 'applied'
    title = '同号复领原转触结果' if feedback.get('replayed') else '转触已实办'
    return (
        f'<section id="clean-contact-result" data-state="{state}" '
        f'data-contact-id="{escape(str(body.get("contact_id", "")))}" '
        f'data-seq="{escape(str(body.get("seq", "")))}"><h2>{title}</h2>'
        f'<p>请求号 {escape(str(body.get("request_id", "")))}：'
        f'{escape(str(body.get("donor", "")))} → {escape(str(body.get("recipient", "")))}，'
        f'接触执号 {escape(str(body.get("contact_id", "")))}，'
        f'实办序号 {escape(str(body.get("seq", "")))}。</p></section>'
    )


def _sign_feedback(feedback: dict, placements: dict[int, FirstPlacement],
                   records_by_contact: dict[int, dict]) -> str:
    body = feedback.get('body') or {}
    status = feedback.get('status', 200)
    if status == 202 or body.get('status') == 'pending':
        return (
            '<section id="clean-sign-result" data-state="pending"><h2>签册待核</h2>'
            f'<p>{escape(str(body.get("reason", "接触记录尚未核清")))}</p>'
            '<p>签册请求已留存；接触台恢复后用同一请求号、同一名单重投即可继续。</p></section>'
        )
    if body.get('status') == 'tainted':
        chains = body.get('chains') if isinstance(body.get('chains'), dict) else {}
        return (
            '<section id="clean-sign-result" data-state="tainted"><h2>洁净核对未通过</h2>'
            f'<p>请求号 {escape(str(body.get("request_id", "")))} 所选原笔存在示踪色传播，不予出册。</p>'
            + _chain_table(chains, placements, records_by_contact)
            + '</section>'
        )
    reason = escape(str(body.get('reason') or '签册请求冲突'))
    request_id = escape(str(body.get('request_id') or feedback.get('request_id') or ''))
    return (
        '<section id="clean-sign-result" data-state="conflict"><h2>签册冲突</h2>'
        f'<p>请求号 {request_id}：{reason}</p>'
        '<p>同号改参或串收件会被拒绝；请核对请求号与名单后重新办理。</p></section>'
    )


def _roster_rows(round_: CleanRound, placements: dict[int, FirstPlacement]) -> str:
    rows = []
    for first_id in round_.first_ids:
        first = placements.get(first_id)
        if first is None:
            continue
        rows.append(
            f'<tr data-kind="clean-first" data-state="roster" data-first="{first_id}" '
            f'data-mark="{escape(first.mark)}" data-slot="{escape(first.slot)}">'
            f'<th scope="row">{escape(first.mark)}</th><td>开启轮次时已归位</td>'
            f'<td>{escape(first.slot)}</td><td>首执 {first_id}</td></tr>'
        )
    return ''.join(rows)


def _contact_rows(records: list[dict], placements: dict[int, FirstPlacement]) -> str:
    rows = []
    for record in records:
        state = record.get('status', 'applied')
        if state == 'applied':
            donor = escape(_object_text(record.get('donor'), placements))
            recipient = escape(_object_text(record.get('recipient'), placements))
            rows.append(
                f'<tr data-kind="clean-contact" data-state="applied" '
                f'data-contact-id="{escape(str(record.get("contact_id", "")))}" '
                f'data-seq="{escape(str(record.get("seq", "")))}" '
                f'data-request="{escape(str(record.get("request_id", "")))}">'
                f'<td>{escape(str(record.get("seq", "")))}</td>'
                f'<td>{donor}</td><td>{recipient}</td>'
                f'<td>{escape(str(record.get("request_id", "")))}</td>'
                f'<td>已实办（执号 {escape(str(record.get("contact_id", "")))}）</td></tr>'
            )
        else:
            rows.append(
                f'<tr data-kind="clean-contact" data-state="pending" '
                f'data-request="{escape(str(record.get("request_id", "")))}">'
                f'<td>—</td><td>{escape(str(record.get("donor", "")))}</td>'
                f'<td>{escape(str(record.get("recipient", "")))}</td>'
                f'<td>{escape(str(record.get("request_id", "")))}</td>'
                f'<td>暂候：{escape(str(record.get("reason", "")))}</td></tr>'
            )
    return ''.join(rows)


def render_clean_round(
    db: sqlite3.Connection,
    receipt_id: int,
    contact_url: str | None = None,
    feedback: dict | None = None,
) -> str:
    receipt = load_receipt(db, receipt_id)
    round_ = get_clean_round(db, receipt_id)
    feedback = feedback or {}

    if round_ is None:
        return (
            f'<h1 id="clean-summary" data-receipt="{receipt_id}" data-state="unopened">收件 {receipt_id} 洁净核对</h1>'
            f'<p><a href="/receipts/{receipt_id}">返回原收件页</a> · '
            f'<a href="/receipts/{receipt_id}/photo" download="{escape(receipt.photo.filename)}">原照片</a></p>'
            '<p>本轮将采用开启时该收件已归位的全部首执，并配一枚起初沾有示踪色的刮片（<code>tool</code>）。</p>'
            f'<form id="open-clean-form" method="post" action="/receipts/{receipt_id}/clean">'
            '<button>开启洁净核对轮</button></form>'
        )

    placements = {first.first_id: first for first in load_first_placements(db, receipt_id)}
    try:
        records = fetch_contacts(contact_url, receipt_id)
        ledger_error = None
    except Exception as error:  # 接触台断联时网页仍可展示轮次与表单
        records = []
        ledger_error = str(error)
    applied = [record for record in records if record.get('status', 'applied') == 'applied']
    records_by_contact = {
        record['contact_id']: record for record in applied if isinstance(record.get('contact_id'), int)
    }
    books = list_clean_books(db, receipt_id)

    contact_feedback_html = _contact_feedback(feedback) if feedback.get('scope') == 'contact' else ''
    sign_feedback_html = (
        _sign_feedback(feedback, placements, records_by_contact) if feedback.get('scope') == 'sign' else ''
    )

    contact_preset = feedback.get('contact') or {}
    preserved_sign_ids = feedback.get('first_ids')
    contact_request_default = contact_preset.get('request_id') or f'web-c-{receipt_id}-{uuid.uuid4().hex[:10]}'
    sign_request_default = feedback.get('request_id') or f'web-s-{receipt_id}-{uuid.uuid4().hex[:10]}'

    donor_options = ['<option value="tool">刮片 tool（起初沾色）</option>']
    recipient_options = ['<option value="tool">刮片 tool（起初沾色）</option>']
    for first_id in round_.first_ids:
        first = placements.get(first_id)
        label = f'{first_id} · {first.mark} → {first.slot}' if first else str(first_id)
        selected_d = ' selected' if str(contact_preset.get('donor', '')) == str(first_id) else ''
        selected_r = ' selected' if str(contact_preset.get('recipient', '')) == str(first_id) else ''
        donor_options.append(f'<option value="{first_id}"{selected_d}>{escape(label)}</option>')
        recipient_options.append(f'<option value="{first_id}"{selected_r}>{escape(label)}</option>')
    if contact_preset.get('donor') == 'tool':
        donor_options[0] = '<option value="tool" selected>刮片 tool（起初沾色）</option>'
    if contact_preset.get('recipient') == 'tool':
        recipient_options[0] = '<option value="tool" selected>刮片 tool（起初沾色）</option>'

    checkboxes = ''.join(
        '<label><input type="checkbox" name="first_ids" value="{fid}"{checked}> '
        '首执 {fid}（{mark} → {slot}）</label>'.format(
            fid=fid,
            mark=escape(placements[fid].mark) if fid in placements else '?',
            slot=escape(placements[fid].slot) if fid in placements else '?',
            checked='' if preserved_sign_ids is not None and fid not in preserved_sign_ids else ' checked',
        )
        for fid in round_.first_ids
    ) or '<p>本轮没有开启时已归位的首执，暂无可签名单。</p>'

    book_links = ''.join(
        f'<li><a id="clean-book-link-{book.book_id}" href="/cleanbooks/{book.book_id}" '
        f'data-book="{book.book_id}">洁净册 {book.book_id}</a> · 名单 '
        f'{escape(", ".join(map(str, book.first_ids)))} · 接触截点 {book.cutoff}</li>'
        for book in books
    ) or '<li>尚未签出洁净册</li>'

    ledger_note = (
        f'<p id="contact-ledger-error" data-state="unreachable">接触台记录暂不可核清：{escape(ledger_error)}。'
        '接触台恢复后本页会重新读取实办序列；也可直接向接触台同号续办。</p>'
        if ledger_error else ''
    )

    return (
        f'<h1 id="clean-summary" data-receipt="{receipt_id}" data-state="open" '
        f'data-contact-url="{escape(contact_url or "")}">收件 {receipt_id} 洁净核对轮</h1>'
        f'<p><a href="/receipts/{receipt_id}">返回原收件页</a> · '
        f'<a href="/receipts/{receipt_id}/photo" download="{escape(receipt.photo.filename)}">原照片 {escape(receipt.photo.filename)}</a>'
        f' · <a href="/sheets/{receipt.sheet_id}">试色单 {receipt.sheet_id}</a></p>'
        f'{contact_feedback_html}{sign_feedback_html}'
        '<h2>本轮首执名单（开启时归位快照）</h2>'
        '<table><thead><tr><th>原笔</th><th>状态</th><th>位标</th><th>首执号</th></tr></thead>'
        f'<tbody>{_roster_rows(round_, placements)}</tbody></table>'
        '<h2>转触登记</h2>'
        '<p>供、受方须为不同对象；只传播供方在实触当时已有的沾色，受方沾色后保留。'
        '接口请求号在转触与签册间各自独立。</p>'
        f'{ledger_note}'
        '<table><thead><tr><th>实办序号</th><th>供方</th><th>受方</th><th>请求号</th><th>状态/执号</th></tr></thead>'
        f'<tbody>{_contact_rows(records, placements)}</tbody></table>'
        f'<form id="clean-contact-form" method="post" action="/contacts/{receipt_id}">'
        '<label>请求号 <input name="request_id" value="'
        f'{escape(contact_request_default)}" required></label>'
        f'<label>供方 <select name="donor" required>{"".join(donor_options)}</select></label>'
        f'<label>受方 <select name="recipient" required>{"".join(recipient_options)}</select></label>'
        '<button>登记转触（经编册台办理入口转发接触台）</button></form>'
        '<h2>签洁净册</h2>'
        '<p>勾选拟作洁净对照的首执（可多选，顺序以提交名单为准）；全部在签册依据前缀中洁净才出册。</p>'
        f'<form id="clean-sign-form" method="post" action="/receipts/{receipt_id}/cleanbooks">'
        f'<label>签册请求号 <input name="request_id" value="{escape(sign_request_default)}" required></label>'
        f'<div class="first-id-checks">{checkboxes}</div>'
        '<button>核对并签册</button></form>'
        '<h2>本轮已出洁净册</h2><ul id="clean-book-list">'
        f'{book_links}</ul>'
    )


def render_clean_book(db: sqlite3.Connection, book: CleanBook) -> str:
    receipt = load_receipt(db, book.receipt_id)
    entries = ''.join(
        f'<tr data-kind="clean-book-entry" data-position="{position}" data-first="{entry.first_id}" '
        f'data-mark="{escape(entry.mark)}" data-slot="{escape(entry.slot)}">'
        f'<td>{position}</td><th scope="row">{escape(entry.mark)}</th>'
        f'<td>{escape(entry.slot)}</td><td>{entry.first_id}</td></tr>'
        for position, entry in enumerate(book.entries, start=1)
    )
    basis_rows = ''.join(
        f'<tr data-kind="clean-basis-contact" data-seq="{escape(str(step.get("seq", "")))}" '
        f'data-contact-id="{escape(str(step.get("contact_id", "")))}" '
        f'data-request="{escape(str(step.get("request_id", "")))}">'
        f'<td>{escape(str(step.get("seq", "")))}</td>'
        f'<td>{escape(str(step.get("donor", "")))}</td>'
        f'<td>{escape(str(step.get("recipient", "")))}</td>'
        f'<td>{escape(str(step.get("request_id", "")))}</td></tr>'
        for step in book.basis
    ) or '<tr><td colspan="4">空前缀（cutoff=0），签册前没有已实办转触。</td></tr>'
    return (
        f'<h1 id="clean-book-summary" data-book="{book.book_id}" data-receipt="{book.receipt_id}" '
        f'data-cutoff="{book.cutoff}">洁净册 {book.book_id}</h1>'
        f'<p><a href="/receipts/{book.receipt_id}">原收件 {book.receipt_id}</a> · '
        f'<a href="/receipts/{book.receipt_id}/photo" download="{escape(receipt.photo.filename)}">'
        f'下载原照片 {escape(receipt.photo.filename)}</a> · '
        f'<a href="/sheets/{receipt.sheet_id}">试色单 {receipt.sheet_id}</a></p>'
        f'<p id="clean-cutoff" data-cutoff="{book.cutoff}">接触截点 cutoff = {book.cutoff}'
        '（签册所据的最后一个实办序号；空前缀为 0）。后续转触沾色不改变本已出册。</p>'
        '<h2>入册首执</h2><table><thead><tr><th>序次</th><th>原笔</th><th>位标</th><th>首执号</th></tr></thead>'
        f'<tbody>{entries}</tbody></table>'
        '<h2>签册依据接触截点内的实办序列</h2>'
        '<table><thead><tr><th>实办序号</th><th>供方</th><th>受方</th><th>请求号</th></tr></thead>'
        f'<tbody>{basis_rows}</tbody></table>'
    )
