from contextlib import closing

from intake.receipts import load_receipt
from tests.support import WorkbenchTests, emit_scenario, load_layout, observation_case, photo_sample
from workbench.application import connect_workspace


class IntakeTests(WorkbenchTests):
    def setUp(self):
        super().setUp()
        self.sheet = self.issue()

    def assert_rejected(self, lines, photo=None):
        before = self.counts()
        reply = self.upload(self.sheet, lines, photo)
        self.assertEqual(reply.status, 422, reply.body)
        self.assertNotIn('location', reply.headers)
        self.assertEqual(self.counts(), before)

    def test_fixed_mark(self):
        receipt, page = self.receive(self.sheet, 'fixed')
        self.assertEqual(page.placements(), {'X': 'A'})
        self.assertEqual(page.pending(), {})
        self.assertTrue(page.firsts()['X'].isdigit())
        self.assertEqual(page.elements['photo-origin']['href'], f'{receipt}/photo')
        original = self.call('GET', f'{receipt}/photo')
        self.assertEqual(original.status, 200)
        self.assertEqual(original.body, photo_sample())
        self.assertEqual(original.headers['content-disposition'], 'attachment')
        self.assertEqual(self.get_page(receipt).firsts(), page.firsts())

    def test_empty_photo(self):
        self.assert_rejected(['X=A'], b'')

    def test_no_complete_assignment(self):
        self.receive(self.sheet, 'fixed')
        self.assert_rejected(observation_case('no_assignment'))
        self.reopen()
        state = self.counts()
        self.assertEqual((state['photos'], state['original_marks'], state['first_placements']), (1, 1, 1))

    def test_duplicate_mark(self):
        self.assert_rejected(['X=A', 'X=B'])

    def test_no_marks(self):
        self.assert_rejected([])

    def test_no_candidates(self):
        self.assert_rejected(['X='])

    def test_foreign_slot(self):
        other = load_layout()
        other['slots'].append({'name': 'D', 'row': 1, 'column': 1, 'layer': '罩色'})
        other_sheet = self.issue(other)
        self.assertIn('D', [row['data-slot'] for row in self.get_page(other_sheet).rows['slot']])
        self.assert_rejected(['X=D'])

    def test_distinct_origins(self):
        contents = [photo_sample(), photo_sample('wet-b')]
        self.assertNotEqual(*contents)
        replies = [self.upload(self.sheet, ['X=A,A'], content) for content in contents]
        self.assertEqual([reply.status for reply in replies], [201, 201])
        receipts = [reply.headers['location'] for reply in replies]
        self.assertNotEqual(*receipts)
        for path, content in zip(receipts, contents):
            with self.subTest(path=path):
                self.assertEqual(self.call('GET', f'{path}/photo').body, content)
                with closing(connect_workspace(self.path)) as db:
                    saved = load_receipt(db, int(self.receipt_id(path)))
                self.assertEqual(saved.photo.filename, 'wet.png')
                self.assertEqual(saved.photo.content, content)
                self.assertEqual([(row.mark.number, row.slots) for row in saved.observations], [('X', ('A',))])
        _, book = self.seal(self.sheet)
        self.assertEqual(book.pairs('book-entry'), [['X', 'A'], ['X', 'A']])
        self.assertEqual(
            [row['data-receipt'] for row in book.rows['book-entry']],
            [self.receipt_id(path) for path in receipts],
        )

    def test_unknown_receipt(self):
        for path in ('/receipts/999', '/receipts/999/photo'):
            reply = self.call('GET', path)
            self.assertEqual(reply.status, 404)
            self.assertNotIn('photo-origin', reply.page.elements)

    def test_partial_assignment(self):
        receipt, page = self.receive(self.sheet, 'overlap')
        expected = {'placed': {'Z': 'C'}, 'pending': {'X': ['A', 'B'], 'Y': ['A', 'B']}}
        actual = {'placed': page.placements(), 'pending': page.pending()}
        self.assertEqual(actual, expected)
        self.assertEqual(self.counts()['first_placements'], 1)
        current = self.get_page(receipt)
        self.assertEqual(current.placements(), expected['placed'])
        self.assertEqual(current.pending(), expected['pending'])
        _, book = self.seal(self.sheet)
        book_entries = book.pairs('book-entry')
        self.assertEqual(book_entries, [['Z', 'C']])
        self.assertEqual(book.firsts('book-entry'), page.firsts())
        emit_scenario(
            'v6', observation_case('overlap'), expected, actual, [['Z', 'C']], book_entries,
            ['intake/receipts.py', 'placement/assignments.py', 'workbench/receipt_page.py',
             'samplebook/eligibility.py', 'samplebook/seal.py'],
            '手算两个完整解 ABC、BAC，按 X/Y/Z 次序仅第三位一致。',
        )

    def test_constrained_chain(self):
        _, page = self.receive(self.sheet, 'chain')
        self.assertEqual(page.placements(), {'X': 'A', 'Y': 'B', 'Z': 'C'})
        self.assertEqual(page.pending(), {})
        self.assertEqual(self.counts()['first_placements'], 3)
        _, book = self.seal(self.sheet)
        self.assertEqual(book.pairs('book-entry'), [['X', 'A'], ['Z', 'C'], ['Y', 'B']])
