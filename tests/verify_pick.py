"""Offline checks for the Pick Point tool: no ArcMap runtime is executed."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
import verify_editing as fixture

module = fixture.module
ROOT = Path(__file__).resolve().parents[1]


class TestPickPoint(unittest.TestCase):
    def setUp(self):
        self.copied = []
        self.messages = []
        module._set_clipboard_unicode = self.copied.append
        module._message = lambda text, title=u'Copy XY': self.messages.append(text)

    def use_frame(self, ref):
        df = SimpleNamespace(spatialReference=ref)
        mxd = SimpleNamespace(activeDataFrame=df)
        module.arcpy = SimpleNamespace(
            mapping=SimpleNamespace(MapDocument=lambda name: mxd))

    def test_projected_uses_greek_format_tab_separated(self):
        ref = SimpleNamespace(type='Projected')
        self.assertEqual(module._pick_point_text(404321.456, 4412345.6, ref),
                         '404321,46\t4412345,60')

    def test_geographic_uses_decimal_point_six_decimals(self):
        ref = SimpleNamespace(type='Geographic')
        self.assertEqual(module._pick_point_text(22.5, 40.25, ref),
                         '22.500000\t40.250000')

    def test_unknown_or_missing_reference_is_rejected(self):
        for ref in (None, SimpleNamespace(type='Unknown'), SimpleNamespace()):
            with self.assertRaises(ValueError):
                module._pick_point_text(1, 2, ref)

    def test_left_click_copies_and_is_silent(self):
        self.use_frame(SimpleNamespace(type='Projected'))
        tool = module.PickPointTool()
        tool.onMouseDownMap(100.0, 200.5, 1, 0)
        self.assertEqual(self.copied, ['100,00\t200,50'])
        self.assertEqual(self.messages, [])

    def test_other_buttons_do_nothing(self):
        self.use_frame(SimpleNamespace(type='Projected'))
        tool = module.PickPointTool()
        tool.onMouseDownMap(1.0, 2.0, 2, 0)
        self.assertEqual(self.copied, [])
        self.assertEqual(self.messages, [])

    def test_failure_shows_message_and_does_not_copy(self):
        self.use_frame(SimpleNamespace(type='Unknown'))
        module.PickPointTool().onMouseDownMap(1.0, 2.0, 1, 0)
        self.assertEqual(self.copied, [])
        self.assertEqual(len(self.messages), 1)

    def test_tool_is_registered_in_config(self):
        text = (ROOT / 'config.xml').read_text(encoding='utf-8')
        self.assertIn('class="PickPointTool"', text)
        self.assertIn('<Tool refID="copyxy_native_lite.pick_point" />', text)
        self.assertIn('<Version>1.10.0</Version>', text)

    def test_tool_does_not_write_to_data(self):
        source = (ROOT / 'Install/copyxy_native_lite.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'PickPointTool'][0]
        body = ast.dump(cls)
        for forbidden in ('UpdateCursor', 'InsertCursor', 'Delete', 'Calculate'):
            self.assertNotIn(forbidden, body)


if __name__ == '__main__':
    unittest.main(verbosity=2)
