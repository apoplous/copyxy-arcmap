"""Offline checks for the Measure tool and two-layer refresh (no ArcMap runtime)."""
from pathlib import Path
from types import SimpleNamespace
import unittest
import verify_editing as fixture

module = fixture.module
ROOT = Path(__file__).resolve().parents[1]


class TestMeasure(unittest.TestCase):
    def setUp(self):
        fixture.ValidateEditing.setUp(self)
        self.sr = SimpleNamespace(type='Projected', metersPerUnit=1.0)
        module._find_single_selected_polygon = lambda: (
            self.source, self.oid, object(), SimpleNamespace(spatialReference=self.sr))
        # Square 0..40 with a midpoint vertex on the bottom side.
        self.vertices = [(0, 0), (20, 0), (40, 0), (40, 30), (0, 30)]
        module._extract_vertices = lambda geometry: self.vertices
        self.messages = []
        module._message = lambda text, title=u'Copy XY': self.messages.append(text)
        self.fake = fixture.FakeArcPy([])
        self.fake.df = SimpleNamespace(scale=1000.0)  # snap ~3.2 m
        original = self.fake.da.SearchCursor

        def search(target, fields):
            if isinstance(target, str) and target in self.fake.datasets:
                return fixture.Cursor([tuple(r[3:10]) for r in self.fake.datasets[target]])
            return original(target, fields)

        self.fake.da.SearchCursor = search
        module.arcpy = self.fake
        self.tool = module.MeasureTool()

    def click(self, x, y):
        self.tool.onMouseDownMap(x, y, 1, 0)

    def measure_layer(self):
        found = [l for l in self.fake.layers if module._is_our_measure_layer(l)]
        self.assertLessEqual(len(found), 1)
        return found[0] if found else None

    def length_layer(self):
        found = [l for l in self.fake.layers if module._is_our_length_layer(l)]
        self.assertLessEqual(len(found), 1)
        return found[0] if found else None

    def labels(self, layer):
        return [row[2] for row in layer.rows]

    # pure helpers -------------------------------------------------------
    def test_resolve_uses_indices_when_count_unchanged(self):
        stored = [(0, 2, (0, 0), (40, 0), 5)]
        moved = [(-10, 0), (20, 0), (40, 0), (40, 30), (0, 30)]
        self.assertEqual(module._resolve_measure_pairs(stored, moved), [(0, 2)])

    def test_resolve_rematches_nearest_when_count_changes(self):
        stored = [(0, 2, (0, 0), (40, 0), 5)]
        fewer = [(0, 0), (40, 0), (40, 30), (0, 30)]  # midpoint removed
        self.assertEqual(module._resolve_measure_pairs(stored, fewer), [(0, 1)])

    def test_resolve_drops_collapsed_and_duplicate_pairs(self):
        stored = [(0, 1, (0, 0), (1, 0), 9), (0, 2, (0, 0), (40, 0), 5), (2, 0, (40, 0), (0, 0), 5)]
        self.assertEqual(module._resolve_measure_pairs(stored, self.vertices), [(0, 2)])

    def test_add_remove_and_label_text(self):
        self.assertEqual(module._add_measure_pair([], 2, 0), [(0, 2)])
        self.assertEqual(module._add_measure_pair([(0, 2)], 0, 2), [(0, 2)])  # kept
        self.assertEqual(module._remove_measure_pair([(0, 2), (1, 3)], 2, 0), [(1, 3)])
        rows = module._measure_label_rows(self.vertices, [(0, 2), (2, 4)])
        self.assertEqual([r[2] for r in rows], ['[40,00]', '[50,00]'])
        self.assertEqual(rows[0][1], (20.0, 0.0))
        self.assertEqual(rows[0][3], (0, 2, 0, 0, 40, 0, 5))

    # tool ---------------------------------------------------------------
    def test_two_clicks_snap_and_create_separate_visible_layer(self):
        self.click(0.8, -0.5)   # near vertex 0
        self.assertEqual(self.fake.layers, [])  # first click creates nothing
        self.click(39.0, 1.0)   # near vertex 2
        layer = self.measure_layer()
        self.assertIsNotNone(layer)
        self.assertEqual(self.labels(layer), ['[40,00]'])  # exact vertices, not clicks
        self.assertTrue(layer.visible)
        self.assertEqual(layer.transparency, 100)
        self.assertIsNone(self.length_layer())
        self.assertFalse(module._is_our_length_layer(layer))
        self.assertFalse(module._is_copyxy_vertices_layer(layer))
        self.assertEqual(self.messages, [])
        self.assertTrue(layer.name.startswith(u'Copy XY - Μετρήσεις'))

    def test_far_clicks_still_snap_to_nearest_vertex(self):
        self.click(-8, -9)      # well outside, nearest is vertex 0
        self.click(33, 7)       # nearest is vertex 2 (40,0)
        self.assertEqual(self.labels(self.measure_layer()), ['[40,00]'])
        self.assertEqual(self.messages, [])

    def test_remeasuring_keeps_measurement(self):
        self.click(0, 0); self.click(40, 0)
        self.click(40, 0); self.click(40, 30)
        self.assertEqual(self.labels(self.measure_layer()), ['[40,00]', '[30,00]'])
        self.click(40, 0); self.click(0, 0)  # same pair again, reverse order
        self.assertEqual(self.labels(self.measure_layer()), ['[40,00]', '[30,00]'])
        self.click(40, 30); self.click(40, 0)
        self.assertEqual(self.labels(self.measure_layer()), ['[40,00]', '[30,00]'])

    def test_remeasuring_refreshes_values_from_current_geometry(self):
        self.click(0, 0); self.click(40, 0)
        self.vertices = [(-20, 0), (20, 0), (40, 0), (40, 30), (0, 30)]
        self.click(40, 0); self.click(40, 30)
        self.assertEqual(self.labels(self.measure_layer()), ['[60,00]', '[30,00]'])

    def test_shift_on_second_click_removes(self):
        self.click(0, 0); self.click(40, 0)
        self.click(40, 0); self.click(40, 30)
        self.click(40, 0); self.tool.onMouseDownMap(0, 0, 1, 1)
        self.assertEqual(self.labels(self.measure_layer()), ['[30,00]'])
        self.click(40, 30); self.tool.onMouseDownMap(40, 0, 1, 1)
        self.assertIsNone(self.measure_layer())
        # Shift-removing a pair that does not exist creates nothing.
        self.click(0, 0); self.tool.onMouseDownMap(40, 30, 1, 1)
        self.assertIsNone(self.measure_layer())
        self.assertEqual(self.messages, [])

    def test_same_vertex_twice_and_right_click_do_nothing(self):
        self.click(0, 0); self.click(0.5, 0.5)
        self.tool.onMouseDownMap(40, 0, 2, 0)
        self.assertEqual(self.fake.layers, [])
        self.assertEqual(self.messages, [])

    def test_deactivate_clears_first_click(self):
        self.click(0, 0)
        self.tool.deactivate()
        self.click(40, 0)
        self.assertIsNone(self.measure_layer())

    def test_measure_rejects_non_metric(self):
        self.sr = SimpleNamespace(type='Geographic', metersPerUnit=1.0)
        self.click(0, 0)
        self.assertEqual(len(self.messages), 1)
        self.assertFalse(self.fake.calls)

    # refresh ------------------------------------------------------------
    def test_refresh_updates_measure_after_vertex_move(self):
        module._refresh_side_lengths()
        self.click(0, 0); self.click(40, 0)
        self.assertEqual(self.labels(self.measure_layer()), ['[40,00]'])
        self.vertices = [(-20, 0), (20, 0), (40, 0), (40, 30), (0, 30)]  # A moved
        module._refresh_side_lengths()
        self.assertEqual(self.labels(self.measure_layer()), ['[60,00]'])
        self.assertIn('40,00', self.labels(self.length_layer()))
        self.assertEqual(len(self.fake.layers), 2)
        self.assertEqual(self.messages, [])

    def test_refresh_keeps_each_layer_checked_state(self):
        module._refresh_side_lengths()
        self.click(0, 0); self.click(40, 30)
        self.length_layer().visible = False
        module._refresh_side_lengths()
        self.assertFalse(self.length_layer().visible)
        self.assertTrue(self.measure_layer().visible)
        self.length_layer().visible = True
        self.measure_layer().visible = False
        module._refresh_side_lengths()
        self.assertTrue(self.length_layer().visible)
        self.assertFalse(self.measure_layer().visible)
        # Measuring again is explicit, so it shows the measurement layer.
        self.click(0, 0); self.click(40, 0)
        self.assertTrue(self.measure_layer().visible)

    def test_refresh_after_vertex_removed_rematches_silently(self):
        self.click(0, 0); self.click(40, 0)
        self.vertices = [(0, 0), (45, 0), (45, 30), (0, 30)]  # midpoint gone, corner moved
        module._refresh_side_lengths()
        self.assertEqual(self.labels(self.measure_layer()), ['[45,00]'])
        self.assertEqual(self.messages, [])

    def test_refresh_without_measurements_does_not_create_layer(self):
        module._refresh_side_lengths()
        self.assertIsNone(self.measure_layer())
        self.assertIsNotNone(self.length_layer())

    def test_locked_measure_layer_blocks_without_duplicates(self):
        self.click(0, 0); self.click(40, 0)
        layer = self.measure_layer()
        self.fake.edit_workspace = str(Path(layer.dataSource).parent)
        before = len(self.fake.calls)
        self.click(40, 0); self.click(40, 30)
        self.assertEqual(self.measure_layer(), layer)
        self.assertIn(u'χρησιμοποιείται ήδη', self.messages[-1])
        module._refresh_side_lengths()
        self.assertFalse(any(kind in ('Create', 'Delete', 'RemoveLayer')
                             for kind, _ in self.fake.calls[before:]))

    def test_registered_in_config(self):
        text = (ROOT / 'config.xml').read_text(encoding='utf-8')
        self.assertIn('class="MeasureTool"', text)
        self.assertIn('<Tool refID="copyxy_native_lite.measure" />', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
