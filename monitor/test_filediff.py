"""核对左右两侧的行号、内容、归属以及 HTTP 访问范围。"""
import unittest
import filediff
import test_server


class DiffTests(unittest.TestCase):
    def compare(self, before, after, path='engineering/design/x.sv'):
        data = filediff.render(dict(name=path.split('/')[-1], path=path, round=1,
                                    before=before, after=after, change='修改'))
        for side, key, value in [('left','old',before), ('right','new',after)]:
            rows = [row for row in data['rows'] if row[side] is not None]
            self.assertEqual([row[side] for row in rows], list(range(1,len(rows)+1)))
            self.assertEqual([row['text'] if 'text' in row else ''.join(row[key]) for row in rows],
                             (value or '').splitlines())
        return data

    def test_insertion_alignment_and_intraline(self):
        d = self.compare('module a;\nassign bit0 = bus[2];\nendmodule\n',
                         'module a;\n// 新增\nassign bit0 = bus[3];\nendmodule\n')
        self.assertEqual((d['added'], d['removed']), (2,1))
        self.assertEqual(d['rows'][2]['old'][1], '2')
        self.assertEqual(d['rows'][2]['new'][1], '3')
        self.assertIsNone(d['rows'][1]['left'])

    def test_whitespace_newlines_and_escaping(self):
        text = '  <script>敏感文本</script>\n\n'
        self.assertEqual(self.compare(None,text)['added'],2)
        self.assertEqual(self.compare(text,None)['removed'],2)
        self.assertEqual(self.compare('',None)['rows'],[])
        eol = self.compare('A\r\nB\n', 'A\nB')['rows']
        self.assertEqual(eol[0]['left_end'],'CRLF')
        self.assertEqual(eol[1]['right_end'],'末尾无换行')

    def test_repetition_and_long_line(self):
        text = 'a\n'*800+'a'*4000
        d = self.compare(text+'41',text+'61')
        self.assertEqual(d['rows'][-1]['new'][1],'6')
        with self.assertRaisesRegex(ValueError, '16,000'):
            self.compare('x\n'*16001,'')

    def test_report_metadata_and_real_changes(self):
        def report(n, status='PASS', seed=1):
            return f'''# 执行结果报告
## 版本与执行范围
```json
{{
  "attempt": {n},
  "basis_hash": "{str(n)*64}",
  "source_fingerprint": "{str(n)*64}"
}}
```
## 启动和结束状态
```json
{{
  "status": "{status}",
  "at": "2026-12-22T15:26:4{n}.064801+00:00",
  "collected_tool_count": 1
}}
```
## 现有证据清单
```json
{{
  "evidence/raw/3.4-a{n}/simulate-default-{seed}/result.json": "{str(n)*64}",
  "evidence/regression.json": "{str(n)*64}"
}}
```
'''
        path = 'documents/执行结果报告.md'
        d = self.compare(report(1), report(2), path)
        self.assertEqual((d['metadata'], d['added'], d['removed']), (6,6,6))
        mixed = self.compare(report(1), report(2, 'FAIL', 3), path)
        self.assertEqual(mixed['metadata'], 5)
        visible = [''.join(row['new']) for row in mixed['rows'] if 'new' in row and 'metadata' not in row]
        self.assertEqual(len(visible), 2)
        self.assertIn('FAIL', visible[0])
        self.assertIn('simulate-default-3', visible[1])
        for other in ('engineering/design/x.sv', 'documents/验证修复记录.md'):
            self.assertEqual(self.compare(report(1), report(2), other)['metadata'], 0)
        self.assertEqual(self.compare(None, report(2), path)['metadata'], 0)

    def test_filter_requires_whole_fields_in_generated_sections(self):
        path = 'documents/构建与接口检查记录.md'
        def doc(n):
            return f'''## 工程版本与配置
  "attempt": {n}
```json
{{
  "attempt": {n}, "coverage": {n}
}}
```
## 构建结果
```json
{{
  "attempt": {n},
  "evidence_prefix": "evidence/raw/3.3-a{n}/build/"
}}
```
'''
        d = self.compare(doc(1), doc(2), path)
        self.assertEqual(d['metadata'], 1)
        self.assertEqual([r['metadata'] for r in d['rows'] if 'metadata' in r], ['证据路径'])
        self.assertEqual(self.compare(doc(1), doc(2).replace('build/', 'selftest/'), path)['metadata'],0)


class DiffServerTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    request = test_server.MonitorTests.request
    get = test_server.MonitorTests.get

    def test_uses_only_versioned_comparison_ids(self):
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        self.controller.run(100)
        path = '/api/diffs/'
        for key in ('../state/state.json','0'*64,self.get()['files'][0]['id']):
            self.assertEqual(self.request(path+key)[0],404)
        item, = self.get('/api/comparisons')['items']
        key = next(f['id'] for f in item['files'] if f['name']=='dut.sv')
        view = self.get(path+key)
        self.assertEqual(view['round'],1)
        self.assertGreater(view['added'],0)
        self.assertGreater(view['removed'],0)
        self.assertNotIn('before',view)
        self.assertNotIn('after',view)
