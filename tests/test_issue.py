from tests.support import WorkbenchTests, load_layout


class IssueTests(WorkbenchTests):
    def test_issue_page(self):
        path = self.issue()
        page = self.get_page(path)
        self.assertEqual(page.elements['sheet-summary']['data-sheet'], self.receipt_id(path))
        self.assertEqual(page.layers, ['底色', '罩色'])
        self.assertEqual(
            [(row['data-slot'], row['data-grid-row'], row['data-grid-column'], row['data-layer'])
             for row in page.rows['slot']],
            [('A', '0', '0', '底色'), ('B', '0', '1', '罩色'), ('C', '1', '0', '底色')],
        )
        self.assertEqual(page.forms['intake-form'].action, f'{path}/photos')
        self.assertEqual(page.forms['seal-form'].action, f'{path}/books')

    def test_duplicate_slot(self):
        issued = self.issue()
        before = self.counts()
        for duplicate in (
            {'name': 'D', 'row': 0, 'column': 0, 'layer': '底色'},
            {'name': 'A', 'row': 1, 'column': 1, 'layer': '罩色'},
        ):
            with self.subTest(duplicate=duplicate):
                layout = load_layout()
                layout['slots'].append(duplicate)
                result = self.issue_json(layout)
                self.assertEqual(result.status, 422)
                self.assertNotIn('location', result.headers)
                self.assertEqual(self.counts(), before)
        self.assertEqual(self.get_page(issued).layers, ['底色', '罩色'])

    def test_layer_cycle(self):
        layout = load_layout()
        layout['before'].append(['罩色', '底色'])
        before = self.counts()
        reply = self.issue_json(layout)
        self.assertEqual(reply.status, 422)
        self.assertIn('存在环', reply.body.decode('utf-8'))
        self.assertEqual(self.counts(), before)

    def test_layer_ties_follow_declaration(self):
        layout = load_layout()
        layout['layers'] = ['罩色', '隔离', '底色', '修补']
        layout['before'] = [['底色', '罩色'], ['底色', '罩色']]
        sheet = self.issue(layout)
        self.assertEqual(self.get_page(sheet).layers, ['隔离', '底色', '罩色', '修补'])

    def test_invalid_layout_references(self):
        before = self.counts()
        for field in ('layer', 'before', 'coordinate', 'integer'):
            with self.subTest(field=field):
                layout = load_layout()
                if field == 'layer':
                    layout['slots'][0]['layer'] = '未知'
                elif field == 'before':
                    layout['before'].append(['未知', '底色'])
                elif field == 'coordinate':
                    layout['slots'][0]['row'] = 2
                else:
                    layout['slots'][0]['column'] = False
                self.assertEqual(self.issue_json(layout).status, 422)
                self.assertEqual(self.counts(), before)

    def test_unknown_sheet(self):
        reply = self.call('GET', '/sheets/999')
        self.assertEqual(reply.status, 404)
        self.assertNotIn('intake-form', reply.page.forms)
