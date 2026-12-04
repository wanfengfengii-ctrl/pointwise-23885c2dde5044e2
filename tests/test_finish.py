from contextlib import closing

from intake.receipts import load_receipt
from placement.ledger import load_confirmation, load_first_placements
from samplebook.read import read_book
from tests.support import FORM_TYPE, WorkbenchTests, emit_scenario, load_layout, observation_case, photo_sample
from workbench.application import connect_workspace


class FinishTests(WorkbenchTests):
    def setUp(self):
        super().setUp()
        self.sheet = self.issue()

    def open_tabs(self):
        path, initial = self.receive(self.sheet, 'overlap')
        first = self.get_page(path).forms['confirm-X']
        second = self.get_page(path).forms['confirm-Y']
        return path, initial, first, second

    def test_conflicting_old_form(self):
        path, initial, first, second = self.open_tabs()
        accepted = self.confirm(first, 'B')
        self.assertEqual(accepted.status, 200)
        added = accepted.page.pairs('added')
        self.assertEqual(added, [['X', 'B'], ['Y', 'A']])
        self.assertEqual(accepted.page.firsts()['Z'], initial.firsts()['Z'])
        _, book_before = self.seal(self.sheet)
        before = self.counts()
        refused = self.confirm(second, 'B')
        self.assertEqual(refused.status, 409)
        page = refused.page
        self.assertEqual(page.elements['confirmation-result']['data-state'], 'conflict')
        self.assertEqual(page.elements['receipt-link']['href'], path)
        self.assertEqual(page.elements['photo-origin']['href'], f'{path}/photo')
        self.assertEqual(self.call('GET', page.elements['photo-origin']['href']).body, photo_sample())
        self.assertEqual(page.placements(), {'X': 'B', 'Y': 'A', 'Z': 'C'})
        self.assertEqual(page.firsts(), accepted.page.firsts())
        self.assertEqual(page.forms, {})
        self.assertEqual(self.counts(), before)
        _, book_after = self.seal(self.sheet)
        self.assertEqual(book_before.rows['book-entry'], book_after.rows['book-entry'])
        self.assertEqual(book_after.pairs('book-entry'), [['Y', 'A'], ['Z', 'C'], ['X', 'B']])
        actual = {
            'added': added, 'old_status': refused.status, 'same_receipt': page.elements['receipt-link']['href'] == path,
            'current': page.placements(),
        }
        emit_scenario(
            'v7', {'observed': observation_case('overlap'), 'forms': [['X', 'B'], ['Y', 'B']]},
            {'added': [['X', 'B'], ['Y', 'A']], 'old_status': 409, 'same_receipt': True,
             'current': {'X': 'B', 'Y': 'A', 'Z': 'C'}}, actual,
            [['Y', 'A'], ['Z', 'C'], ['X', 'B']], book_after.pairs('book-entry'),
            ['placement/confirmations.py', 'placement/ledger.py', 'workbench/receipt_page.py',
             'workbench/application.py', 'samplebook/order.py'],
            '手算 X 取 B 后，Y 只能取 A，Z 仍在 C。旧 Y→B 会与 X 重格。',
        )

    def test_compatible_old_form(self):
        layout = load_layout()
        layout['slots'].append({'name': 'D', 'row': 1, 'column': 1, 'layer': '罩色'})
        sheet = self.issue(layout)
        path, initial = self.receive(sheet, 'compatible_old_page')
        self.assertEqual(initial.pending(), {'X': ['A', 'B'], 'Y': ['A', 'B', 'C'], 'Z': ['C', 'D']})
        first = self.get_page(path).forms['confirm-X']
        second = self.get_page(path).forms['confirm-Y']
        first_result = self.confirm(first, 'B')
        self.assertEqual(first_result.status, 200)
        self.assertEqual(first_result.page.pairs('added'), [['X', 'B']])
        self.assertEqual(first_result.page.pending(), {'Y': ['A', 'C'], 'Z': ['C', 'D']})
        before_conflict = self.counts()
        conflict = self.confirm(second, 'B')
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.page.pending(), {'Y': ['A', 'C'], 'Z': ['C', 'D']})
        self.assertEqual(conflict.page.forms['confirm-Y'].action, second.action)
        self.assertEqual(self.counts(), before_conflict)
        second_result = self.confirm(second, 'C')
        self.assertEqual(second_result.status, 200)
        self.assertEqual(second_result.page.pairs('added'), [['Y', 'C'], ['Z', 'D']])
        self.assertEqual(second_result.page.placements(), {'X': 'B', 'Y': 'C', 'Z': 'D'})
        self.assertEqual(second_result.page.firsts()['X'], first_result.page.firsts()['X'])
        before_replay = self.counts()
        replay = self.confirm(first, 'B')
        self.assertEqual(replay.status, 200)
        self.assertEqual(replay.page.rows['added'], first_result.page.rows['added'])
        self.assertEqual(replay.page.placements(), second_result.page.placements())
        self.assertEqual(self.counts(), before_replay)
        with closing(connect_workspace(self.path)) as db:
            original = load_receipt(db, int(self.receipt_id(path)))
        self.assertEqual(original.observations[1].slots, ('A', 'B', 'C'))

    def test_frozen_book_reload(self):
        path, initial, first, second = self.open_tabs()
        receipt_id = self.receipt_id(path)
        old_path, old = self.seal(self.sheet)
        self.assertEqual(initial.pending(), {'X': ['A', 'B'], 'Y': ['A', 'B']})
        self.assertEqual(old.pairs('book-entry'), [['Z', 'C']])
        self.assertEqual(old.layers, ['底色', '罩色'])
        self.assertEqual(old.firsts('book-entry'), initial.firsts())
        accepted = self.confirm(first, 'B')
        self.assertEqual(accepted.status, 200)
        self.assertEqual(accepted.page.pairs('added'), [['X', 'B'], ['Y', 'A']])
        refused = self.confirm(second, 'B')
        self.assertEqual(refused.status, 409)
        self.assertEqual(refused.page.elements['receipt-link']['href'], path)
        new_path, new = self.seal(self.sheet)
        self.assertNotEqual(new_path, old_path)
        self.assertEqual(new.layers, ['底色', '罩色'])
        self.assertEqual(new.pairs('book-entry'), [['Y', 'A'], ['Z', 'C'], ['X', 'B']])
        self.assertEqual([row['data-position'] for row in new.rows['book-entry']], ['1', '2', '3'])
        self.assertEqual([row['data-receipt'] for row in new.rows['book-entry']], [receipt_id] * 3)
        self.assertEqual(new.firsts('book-entry')['Z'], old.firsts('book-entry')['Z'])
        before = self.counts()
        self.reopen()
        old_read = self.get_page(old_path)
        new_read = self.get_page(new_path)
        self.assertEqual(old_read.rows['book-entry'], old.rows['book-entry'])
        self.assertEqual(new_read.rows['book-entry'], new.rows['book-entry'])
        self.assertEqual((old_read.layers, new_read.layers), (old.layers, new.layers))
        self.assertEqual(self.call('GET', f'{path}/photo').body, photo_sample())
        self.assertEqual(self.get_page(path).firsts(), new_read.firsts('book-entry'))
        replay = self.confirm(first, 'B')
        self.assertEqual(replay.status, 200)
        self.assertEqual(replay.page.rows['added'], accepted.page.rows['added'])
        self.assertEqual(self.counts(), before)
        expected = {'initial': {'Z': 'C'}, 'added': [['X', 'B'], ['Y', 'A']], 'conflict': 409}
        actual = {'initial': initial.placements(), 'added': accepted.page.pairs('added'), 'conflict': refused.status}
        self.assertEqual(actual, expected)
        downstream_expected = {'old': [['Z', 'C']], 'new': [['Y', 'A'], ['Z', 'C'], ['X', 'B']],
                               'one_origin': True, 'same_z_first': True, 'photo_restored': True}
        downstream_actual = {
            'old': old_read.pairs('book-entry'), 'new': new_read.pairs('book-entry'),
            'one_origin': {row['data-receipt'] for row in new_read.rows['book-entry']} == {receipt_id},
            'same_z_first': new_read.firsts('book-entry')['Z'] == initial.firsts()['Z'],
            'photo_restored': self.call('GET', f'{path}/photo').body == photo_sample(),
        }
        self.assertEqual(downstream_actual, downstream_expected)
        emit_scenario(
            'v8', {'observed': observation_case('overlap'), 'confirmed': ['X', 'B'], 'old_form': ['Y', 'B']},
            expected, actual, downstream_expected, downstream_actual,
            ['intake/receipts.py', 'placement/confirmations.py', 'workbench/receipt_page.py',
             'samplebook/seal.py', 'samplebook/order.py', 'samplebook/snapshots.py', 'samplebook/read.py'],
            '手算先只有 Z→C 可入册，补辨后按底色 A、底色 C、罩色 B 取样。首册取其首次条目。',
        )

    def test_confirmation_replay(self):
        path, initial, first, _ = self.open_tabs()
        response = self.confirm(first, 'B')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.page.pairs('added'), [['X', 'B'], ['Y', 'A']])
        self.reopen()
        before = self.counts()
        replay = self.confirm(first, 'B')
        self.assertEqual(replay.status, 200)
        self.assertEqual(replay.page.elements['confirmation-result']['data-state'], 'replayed')
        self.assertEqual(replay.page.rows['added'], response.page.rows['added'])
        self.assertEqual(replay.page.firsts()['Z'], initial.firsts()['Z'])
        self.assertEqual(self.counts(), before)
        with closing(connect_workspace(self.path)) as db:
            record = load_confirmation(db, int(self.receipt_id(path)), first.inputs['token'])
        self.assertEqual([(row.mark, row.slot) for row in record.added], [('X', 'B'), ('Y', 'A')])

    def test_confirmation_token_conflict(self):
        path, _, first, _ = self.open_tabs()
        self.assertEqual(self.confirm(first, 'B').status, 200)
        before = self.counts()
        altered = self.post_form(first, mark='Y', slot='A')
        self.assertEqual(altered.status, 409)
        self.assertEqual(altered.page.elements['receipt-link']['href'], path)
        self.assertEqual(altered.page.placements(), {'X': 'B', 'Y': 'A', 'Z': 'C'})
        self.assertEqual(self.counts(), before)

    def test_confirm_already_placed(self):
        path, initial = self.receive(self.sheet, 'fixed')
        payload = b'mark=X&slot=A&token=read-fixed-x'
        result = self.call('POST', f'{path}/confirm', payload, FORM_TYPE)
        self.assertEqual(result.status, 200)
        self.assertEqual(result.page.pairs('added'), [])
        self.assertEqual(result.page.firsts(), initial.firsts())
        before = self.counts()
        self.assertEqual(self.call('POST', f'{path}/confirm', payload, FORM_TYPE).status, 200)
        self.assertEqual(self.counts(), before)

    def test_no_eligible(self):
        self.receive(self.sheet, 'all_pending')
        before = self.counts()
        failed = self.post_form(self.get_page(self.sheet).forms['seal-form'])
        self.assertEqual(failed.status, 422)
        self.assertEqual(self.counts(), before)
        self.receive(self.sheet, 'fixed')
        _, book = self.seal(self.sheet)
        self.assertEqual(book.pairs('book-entry'), [['X', 'A']])
        _, _, first, _ = self.open_tabs()
        old_path, old_book = self.seal(self.sheet)
        self.assertEqual(old_book.pairs('book-entry'), [['X', 'A'], ['Z', 'C']])
        self.assertEqual(self.confirm(first, 'B').status, 200)
        _, new_book = self.seal(self.sheet)
        self.assertEqual(new_book.pairs('book-entry'), [['X', 'A'], ['Y', 'A'], ['Z', 'C'], ['X', 'B']])
        self.reopen()
        self.assertEqual(self.get_page(old_path).rows['book-entry'], old_book.rows['book-entry'])

    def test_unknown_sheet(self):
        before = self.counts()
        self.assertEqual(self.call('POST', '/sheets/999/books').status, 404)
        self.assertEqual(self.counts(), before)

    def test_unknown_book(self):
        reply = self.call('GET', '/books/999')
        self.assertEqual(reply.status, 404)
        self.assertNotIn('book-summary', reply.page.elements)

    def test_storage_reopen(self):
        receipt, _, first, _ = self.open_tabs()
        book, initial = self.seal(self.sheet)
        self.assertEqual(self.confirm(first, 'B').status, 200)
        second_book, new_snapshot = self.seal(self.sheet)
        revised_layout = load_layout()
        revised_layout['title'] = '第二张定版纸样'
        revised_layout['slots'][0]['name'] = 'A2'
        new_sheet = self.issue(revised_layout)
        before = self.counts()
        for _ in range(2):
            self.reopen()
            self.assertEqual(self.counts(), before)
            self.assertEqual([row['data-slot'] for row in self.get_page(new_sheet).rows['slot']], ['A2', 'B', 'C'])
            self.assertEqual([row['data-slot'] for row in self.get_page(self.sheet).rows['slot']], ['A', 'B', 'C'])
            self.assertEqual(self.get_page(book).rows['book-entry'], initial.rows['book-entry'])
            self.assertEqual(self.get_page(second_book).rows['book-entry'], new_snapshot.rows['book-entry'])
        with closing(connect_workspace(self.path)) as db:
            receipt_id = int(self.receipt_id(receipt))
            original = load_receipt(db, receipt_id)
            fixed = load_first_placements(db, receipt_id)
            frozen = read_book(db, int(self.receipt_id(book)))
        self.assertEqual(original.sheet_id, int(self.receipt_id(self.sheet)))
        self.assertEqual([(row.mark, row.slot) for row in fixed], [('Z', 'C'), ('X', 'B'), ('Y', 'A')])
        self.assertEqual([(row.mark, row.slot, row.receipt_id) for row in frozen.entries], [('Z', 'C', receipt_id)])
        replay = self.confirm(first, 'B')
        self.assertEqual(replay.status, 200)
        self.assertEqual(replay.page.pairs('added'), [['X', 'B'], ['Y', 'A']])
        self.assertEqual(self.counts(), before)
