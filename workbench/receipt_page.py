import sqlite3
from html import escape

from intake.receipts import PhotoReceipt, load_receipt
from placement.confirmations import ConfirmationOutcome
from placement.results import MarkPlacement, PlacementView, read_placement
from workbench.confirmation_form import render_confirmation_form


def view_receipt(db: sqlite3.Connection, receipt_id: int) -> str:
    receipt = load_receipt(db, receipt_id)
    return render_receipt(receipt, read_placement(db, receipt_id, receipt.candidates))


def _mark_row(receipt_id: int, row: MarkPlacement) -> str:
    mark = escape(row.mark)
    prefix = f'<tr data-kind="placement" data-mark="{mark}"'
    if row.first is not None:
        slot = escape(row.first.slot)
        first = row.first.first_id
        return (
            f'{prefix} data-state="placed" data-slot="{slot}" data-first="{first}">'
            f'<th scope="row">{mark}</th><td>已归位</td><td>{slot}</td><td>首执 {first}</td></tr>'
        )
    choices = '、'.join(escape(slot) for slot in row.options)
    return (
        f'{prefix} data-state="pending"><th scope="row">{mark}</th><td>待辨</td>'
        f'<td>{choices}</td><td>{render_confirmation_form(receipt_id, row)}</td></tr>'
    )


def _feedback(outcome: ConfirmationOutcome) -> str:
    if outcome.conflict is not None:
        return f'<p id="confirmation-result" data-state="conflict">{escape(outcome.conflict)}</p>'
    record = outcome.record
    if record is None:
        raise ValueError('成功办理须有首次结果')
    items = ''.join(
        f'<li data-kind="added" data-mark="{escape(first.mark)}" data-slot="{escape(first.slot)}" '
        f'data-first="{first.first_id}">{escape(first.mark)} → {escape(first.slot)}，'
        f'首执 {first.first_id}</li>'
        for first in record.added
    )
    state = 'replayed' if outcome.replayed else 'accepted'
    title = '原确认办理结果' if outcome.replayed else '现场确认已办理'
    result = f'<ul>{items}</ul>' if items else '<p>本次无需新增首执。</p>'
    return (
        f'<section id="confirmation-result" data-state="{state}"><h2>{title}</h2>'
        f'<p>{escape(record.mark)} → {escape(record.slot)}</p>{result}</section>'
    )


def render_receipt(
    receipt: PhotoReceipt, view: PlacementView, outcome: ConfirmationOutcome | None = None
) -> str:
    receipt_id = receipt.receipt_id
    filename = escape(receipt.photo.filename)
    rows = ''.join(_mark_row(receipt_id, row) for row in view.marks)
    feedback = _feedback(outcome) if outcome is not None else ''
    return (
        f'<h1 id="receipt-summary" data-receipt="{receipt_id}">照片收件 {receipt_id}</h1>'
        f'<p><a id="photo-origin" href="/receipts/{receipt_id}/photo" download="{filename}">{filename}</a>'
        f' · <a id="receipt-link" href="/receipts/{receipt_id}">当前收件</a>'
        f' · <a id="clean-entry" href="/receipts/{receipt_id}/clean">洁净核对</a>'
        f' · <a href="/sheets/{receipt.sheet_id}">试色单 {receipt.sheet_id}</a></p>{feedback}'
        '<h2>当前逐笔结果</h2><table><thead><tr><th>原笔</th><th>状态</th><th>位标</th>'
        f'<th>首执或操作</th></tr></thead><tbody>{rows}</tbody></table>'
    )
