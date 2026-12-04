"""Offline checks only: no Windows GDI or ArcMap drawing is exercised."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
import verify_editing as fixture

module = fixture.module
ROOT = Path(__file__).resolve().parents[1]


class TestLengths(unittest.TestCase):
    old_layer = fixture.ValidateEditing.old_layer

    def setUp(self):
        fixture.ValidateEditing.setUp(self)
        self.sr = SimpleNamespace(type='Projected', metersPerUnit=1.0)
        module._find_single_selected_polygon = lambda: (
            self.source, self.oid, object(), SimpleNamespace(spatialReference=self.sr)
        )

    def test_midpoints_lengths_closure_numeric_only(self):
        vertices = [(0, 0), (3, 0), (3, 4)]
        self.assertEqual(module._side_midpoint_labels(vertices), [
            (1, (1.5, 0.0), '3,00'),
            (2, (3.0, 2.0), '4,00'),
            (3, (1.5, 2.0), '5,00'),
        ])
        for text in [v[2] for v in module._side_midpoint_labels(vertices)]:
            self.assertNotIn('m', text)
        self.assertEqual(sum(float(v[2].replace(',', '.')) for v in module._side_midpoint_labels(vertices)), 12.0)

    def test_show_then_refresh_replaces_overlay_and_isolated_workspace(self):
        vertex = self.old_layer()
        fake = fixture.FakeArcPy([vertex], edit_workspace=self.temp.name)
        module.arcpy = fake
        original_add = fake.mapping.AddLayer
        checks = []
        messages = []
        module._message = lambda text, title=u'Copy XY': messages.append(text)

        def add_checked(df, layer, position):
            # This is set on the overlay BEFORE it is added to the map.
            self.assertEqual(layer.transparency, 100)
            self.assertTrue(layer.showLabels)
            self.assertTrue(layer.visible)
            self.assertTrue(all(c.expression == '[POINT_NAME]' for c in layer.labelClasses))
            checks.append(layer.dataSource)
            original_add(df, layer, position)

        fake.mapping.AddLayer = add_checked
        module._refresh_side_lengths()
        overlay = fake.layers[0]
        self.assertIn(vertex, fake.layers)
        self.assertNotEqual(Path(overlay.dataSource).parent, Path(self.temp.name))
        self.assertEqual(len(overlay.rows), 3)
        self.assertTrue(module._is_our_length_layer(overlay))
        self.assertFalse(module._is_copyxy_vertices_layer(overlay))
        self.assertFalse(hasattr(vertex, 'transparency'))
        self.assertTrue(fake.env.addOutputsToMap)
        self.assertEqual(messages, [])  # silent on success
        # Second press: no hide step. The overlay is rebuilt and replaced.
        module._refresh_side_lengths()
        self.assertEqual(len(checks), 2)
        self.assertNotEqual(checks[0], checks[1])
        self.assertNotIn(overlay, fake.layers)
        self.assertEqual(len(fake.layers), 2)
        self.assertTrue(fake.layers[0].visible)
        self.assertEqual(messages, [])  # silent on refresh too
        # Third press keeps exactly one overlay too.
        module._refresh_side_lengths()
        self.assertEqual(len(fake.layers), 2)

    def test_refresh_uses_current_geometry(self):
        fake = fixture.FakeArcPy([])
        module.arcpy = fake
        module._message = lambda *args, **kwargs: None
        geometries = [[(0, 0), (3, 0), (3, 4)], [(0, 0), (6, 0), (6, 8), (0, 8)]]
        module._extract_vertices = lambda geometry: geometries[0]
        module._refresh_side_lengths()
        self.assertEqual([row[2] for row in fake.layers[0].rows], ['3,00', '4,00', '5,00'])
        module._extract_vertices = lambda geometry: geometries[1]
        module._refresh_side_lengths()
        self.assertEqual(len(fake.layers), 1)
        self.assertEqual([row[2] for row in fake.layers[0].rows], ['6,00', '8,00', '6,00', '8,00'])

    def test_refresh_keeps_user_unchecked_state(self):
        fake = fixture.FakeArcPy([])
        module.arcpy = fake
        module._message = lambda *args, **kwargs: None
        module._refresh_side_lengths()
        overlay = fake.layers[0]
        overlay.visible = False  # user unchecked it in the TOC
        module._refresh_side_lengths()
        self.assertNotIn(overlay, fake.layers)
        self.assertEqual(len(fake.layers), 1)
        # Refreshed in the background, but it stays unchecked.
        self.assertFalse(fake.layers[0].visible)
        fake.layers[0].visible = True
        module._refresh_side_lengths()
        self.assertTrue(fake.layers[0].visible)

    def test_multiple_polygons_independent_of_copy_distance_option(self):
        fake = fixture.FakeArcPy([])
        module.arcpy = fake
        module._message = lambda *args, **kwargs: None
        module._include_distances = False
        module._refresh_side_lengths()
        first = fake.layers[0]
        self.source = self.other
        module._include_distances = True
        module._refresh_side_lengths()
        second = fake.layers[0]
        self.assertIsNot(first, second)
        self.assertTrue(first.visible)
        self.assertTrue(second.visible)
        # Refreshing the second polygon does not touch the first one's overlay.
        module._refresh_side_lengths()
        self.assertIn(first, fake.layers)
        self.assertTrue(first.visible)
        self.assertEqual(len(fake.layers), 2)
        self.assertTrue(module._include_distances)

    def test_locked_overlay_is_kept_and_cannot_duplicate(self):
        fake = fixture.FakeArcPy([])
        module.arcpy = fake
        messages = []
        module._message = lambda text, title=u'Copy XY': messages.append(text)
        module._refresh_side_lengths()
        overlay = fake.layers[0]
        fake.edit_workspace = str(Path(overlay.dataSource).parent)
        before = list(fake.calls)
        module._refresh_side_lengths()
        self.assertEqual(fake.layers, [overlay])
        self.assertTrue(overlay.visible)
        self.assertEqual(len(messages), 1)  # only the lock message
        self.assertIn(u'χρησιμοποιείται ήδη', messages[-1])
        self.assertFalse(any(kind in ('Create', 'Delete', 'RemoveLayer') for kind, _ in fake.calls[len(before):]))

    def test_legacy_flat_overlay_recognized_and_replaced(self):
        path = str(Path(self.temp.name) / (module._length_temp_basename(self.source, self.oid) + '.shp'))
        old = fixture.FakeLayer(path)
        old.visible = True
        fake = fixture.FakeArcPy([old])
        module.arcpy = fake
        module._message = lambda *args, **kwargs: None
        self.assertIs(module._matching_length_layer(None, None, self.source, self.oid), old)
        module._refresh_side_lengths()
        self.assertNotIn(old, fake.layers)
        self.assertEqual(len(fake.layers), 1)

    def test_reject_non_metric_before_creating_output(self):
        for sr in (SimpleNamespace(type='Geographic', metersPerUnit=1.0),
                   SimpleNamespace(type='Projected', metersPerUnit=0.3048),
                   SimpleNamespace(type='Projected', metersPerUnit=float('nan')),
                   SimpleNamespace(type='Projected', linearUnitName='Kilometer'),
                   SimpleNamespace(type='Unknown')):
            self.sr = sr
            fake = fixture.FakeArcPy([])
            module.arcpy = fake
            with self.assertRaises(ValueError):
                module._refresh_side_lengths()
            self.assertFalse(fake.calls)

    def test_failures_preserve_old_layers_and_environment(self):
        for failure in ('field', 'insert', 'add'):
            vertex = self.old_layer()
            fake = fixture.FakeArcPy([vertex], failure=failure)
            module.arcpy = fake
            with self.assertRaises(RuntimeError):
                module._refresh_side_lengths()
            self.assertEqual(fake.layers, [vertex])
            self.assertTrue(fake.env.addOutputsToMap)
            for kind, path in fake.calls:
                if kind == 'Delete':
                    self.assertTrue(path.startswith(self.temp.name))
                    self.assertIn('copyxy_len_', path)

    def test_missing_transparency_support_fails_without_visible_points(self):
        fake = fixture.FakeArcPy([])
        module.arcpy = fake
        fake.mapping.Layer = lambda path: SimpleNamespace(
            replaceDataSource=lambda *args: None, isBroken=False,
            supports=lambda key: key != 'TRANSPARENCY'
        )
        with self.assertRaises(RuntimeError):
            module._refresh_side_lengths()
        self.assertFalse(any(kind == 'AddLayer' for kind, _ in fake.calls))
        self.assertFalse(fake.layers)

    def test_stable_functions_preserved(self):
        definitions = lambda s: {n.name: ast.dump(n) for n in ast.parse(s).body if isinstance(n, (ast.ClassDef, ast.FunctionDef))}
        before = definitions((ROOT / 'tests/baselines/baseline_stable_v1.8.0.py').read_text())
        after = definitions((ROOT / 'Install/copyxy_native_lite.py').read_text())
        self.assertEqual([name for name in before if before[name] != after[name]], ['_create_vertex_layer', 'HelpButton'])
        self.assertFalse(set(before) - set(after))


if __name__ == '__main__':
    unittest.main(verbosity=2)
