import sqlite3
from html import escape

from layout.catalog import load_sheet
from workbench.intake_form import render_intake_form


def view_sheet(db: sqlite3.Connection, sheet_id: int) -> str:
    sheet = load_sheet(db, sheet_id)
    spec = sheet.spec
    materials = ''.join(f'<li data-layer="{escape(name)}">{escape(name)}</li>' for name in spec.layers.names)
    slots = ''.join(
        f'<tr data-kind="slot" data-slot="{escape(slot.name)}" data-grid-row="{slot.row}" '
        f'data-grid-column="{slot.column}" data-layer="{escape(slot.layer)}">'
        f'<th scope="row">{escape(slot.name)}</th><td>{slot.row}</td><td>{slot.column}</td>'
        f'<td>{escape(slot.layer)}</td></tr>'
        for slot in spec.slots
    )
    return (
        f'<h1 id="sheet-summary" data-sheet="{sheet_id}">{escape(spec.title)}</h1>'
        f'<p>试色单 {sheet_id} · {spec.rows} 行 × {spec.columns} 列</p>'
        f'<h2>材料顺序</h2><ol id="materials">{materials}</ol>'
        '<h2>试色位</h2><table><thead><tr><th>位标</th><th>行</th><th>列</th>'
        f'<th>材料</th></tr></thead><tbody>{slots}</tbody></table>'
        f'<h2>交样</h2>{render_intake_form(sheet)}'
        f'<form id="seal-form" action="/sheets/{sheet_id}/books" method="post">'
        '<button>封存当前成样册</button></form>'
    )
