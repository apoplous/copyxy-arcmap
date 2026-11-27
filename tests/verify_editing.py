"""Model ArcMap workspace/schema locks; no ArcMap runtime is executed."""
import ast
import copy
import ntpath
import os
from pathlib import Path
import tempfile
from types import ModuleType, SimpleNamespace
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Install/copyxy_native_lite.py'
sys.modules['arcpy'] = ModuleType('arcpy')
sys.modules['pythonaddins'] = ModuleType('pythonaddins')
module = ModuleType('copyxy_edit_test')
module.__file__ = str(SOURCE)
module.unicode = str
exec(compile(SOURCE.read_text(), str(SOURCE), 'exec'), module.__dict__)


class PathProxy:
    # Emulate Windows basename semantics while using real scratch directories.
    basename = staticmethod(ntpath.basename)

    def __getattr__(self, name):
        return getattr(os.path, name)


class FakeLayer:
    def __init__(self, path, rows=None):
        self.dataSource = path
        self.rows = rows or []
        self.isFeatureLayer = True
        self.isBroken = False
        self.name = 'Copy XY Vertices'
        self.labelClasses = [SimpleNamespace()]

    def replaceDataSource(self, folder, kind, basename, validate):
        assert kind == 'SHAPEFILE_WORKSPACE'
        self.dataSource = os.path.join(folder, basename + '.shp')

    def supports(self, name):
        return True


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def insertRow(self, row):
        self.rows.append(row)

    def __enter__(self):
        return iter(self.rows)

    def __exit__(self, *args):
        pass


class FakeArcPy:
    def __init__(self, layers, edit_workspace=None, failure=None):
        self.layers = layers
        self.edit_workspace = edit_workspace
        self.failure = failure
        self.calls = []
        self.datasets = {}
        self.env = SimpleNamespace(addOutputsToMap=True)
        self.df = object()
        self.mapping = SimpleNamespace(
            MapDocument=lambda current: SimpleNamespace(activeDataFrame=self.df),
            ListLayers=lambda *args: list(self.layers),
            Layer=lambda path: FakeLayer(path),
            AddLayer=self.add_layer,
            RemoveLayer=self.remove_layer,
        )
        self.da = SimpleNamespace(InsertCursor=self.insert_cursor, SearchCursor=self.search_cursor)

    def Exists(self, path):
        return path in self.datasets or any(l.dataSource == path for l in self.layers)

    def ListFields(self, layer):
        return [SimpleNamespace(name=n, required=False) for n in ('Id', 'POINT_NO', 'POINT_NAME')]

    def TestSchemaLock(self, path):
        self.calls.append(('TestSchemaLock', path))
        return os.path.dirname(path) != self.edit_workspace

    def CreateFeatureclass_management(self, folder, name, *args):
        path = os.path.join(folder, name)
        self.calls.append(('Create', path))
        self.datasets[path] = []

    def AddField_management(self, path, field, *args):
        self.calls.append(('AddField', path))
        if os.path.dirname(path) == self.edit_workspace:
            raise RuntimeError('ERROR 000496: table is being edited (AddField)')
        if self.failure == 'field':
            raise RuntimeError('simulated field failure')

    def DeleteField_management(self, path, fields):
        self.calls.append(('DeleteField', path))

    def insert_cursor(self, path, fields):
        self.calls.append(('InsertCursor', path))
        if self.failure == 'insert':
            raise RuntimeError('simulated insert failure')
        return Cursor(self.datasets[path])

    def search_cursor(self, layer, fields):
        return Cursor([(row[1], row[2]) if len(row) == 3 else row for row in layer.rows])

    def add_layer(self, df, layer, position):
        if self.failure == 'add':
            raise RuntimeError('simulated AddLayer failure')
        assert position == 'TOP'
        layer.rows = self.datasets[layer.dataSource]
        self.calls.append(('AddLayer', layer.dataSource))
        self.layers.insert(0, layer)

    def remove_layer(self, df, layer):
        self.calls.append(('RemoveLayer', layer.dataSource))
        self.layers.remove(layer)

    def Delete_management(self, path):
        self.calls.append(('Delete', path))
        self.datasets.pop(path, None)

    def RefreshTOC(self):
        pass

    def RefreshActiveView(self):
        pass


class ValidateEditing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        module.COPYXY_VERTICES_TEMP_DIR = self.temp.name
        module.os = SimpleNamespace(path=PathProxy(), makedirs=os.makedirs)
        module.pythonaddins = SimpleNamespace(MessageBox=lambda *args: None)
        self.source = SimpleNamespace(dataSource='C:/data/polygons.shp', name='polygons')
        self.other = SimpleNamespace(dataSource='C:/data/other.shp', name='other')
        self.vertices = [(0, 0), (10, 0), (0, 10)]
        self.names = ['1', '2', '3']
        self.oid = 5
        module._find_single_selected_polygon = lambda: (self.source, self.oid, object(), SimpleNamespace(spatialReference=object()))
        module._extract_vertices = lambda geometry: self.vertices

    def old_layer(self, source=None, isolated=False):
        source = source or self.source
        folder = self.temp.name
        if isolated:
            folder = tempfile.mkdtemp(dir=self.temp.name)
        return FakeLayer(os.path.join(folder, module._vertex_temp_basename(source, self.oid) + '.shp'))

    def test_reproduces_000496_in_old_workspace(self):
        fake = FakeArcPy([], edit_workspace=self.temp.name)
        with self.assertRaisesRegex(RuntimeError, '000496'):
            fake.AddField_management(os.path.join(self.temp.name, 'old.shp'), 'POINT_NO')

    def test_new_workspace_under_editing_preserves_locked_layers(self):
        for isolated in (False, True):
            old = self.old_layer(self.other, isolated=isolated)
            other = FakeLayer('C:/external/keep.shp')
            old.rows = [(1, 'Α'), (2, 'Β'), (3, 'Γ')]
            snapshot = copy.deepcopy(old.rows)
            fake = FakeArcPy([old, other], edit_workspace=os.path.dirname(old.dataSource))
            module.arcpy = fake
            module._create_vertex_layer()
            new = fake.layers[0]
            self.assertNotEqual(os.path.dirname(new.dataSource), fake.edit_workspace)
            self.assertNotEqual(os.path.dirname(new.dataSource), self.temp.name)
            self.assertIn(old, fake.layers)
            self.assertIn(other, fake.layers)
            self.assertEqual(old.rows, snapshot)
            self.assertEqual(len(new.rows), 3)
            self.assertTrue(all(path != old.dataSource for kind, path in fake.calls if kind in ('Delete', 'RemoveLayer')))
            self.assertTrue(fake.env.addOutputsToMap)
            self.assertIs(module._find_matching_vertex_layer(self.source, self.oid), new)
            new.rows = [(1, 'Α'), (2, 'Β'), (3, 'Γ')]
            self.assertEqual(module._vertex_names_for_polygon(self.source, self.oid, self.vertices), ['Α', 'Β', 'Γ'])

    def test_regeneration_and_legacy_names_without_editing(self):
        old = self.old_layer()
        other = self.old_layer(self.other)
        fake = FakeArcPy([old, other])
        module.arcpy = fake
        self.assertIs(module._find_matching_vertex_layer(self.source, self.oid), old)
        module._create_vertex_layer()
        first_workspace = os.path.dirname(fake.layers[0].dataSource)
        self.assertNotIn(old, fake.layers)
        self.assertIn(other, fake.layers)
        first_add = next(i for i, (kind, _) in enumerate(fake.calls) if kind == 'AddLayer')
        first_remove = next(i for i, (kind, _) in enumerate(fake.calls) if kind == 'RemoveLayer')
        self.assertLess(first_add, first_remove)
        module._create_vertex_layer()
        self.assertNotEqual(os.path.dirname(fake.layers[0].dataSource), first_workspace)
        self.assertEqual(len(fake.layers), 2)

    def test_vertices_keeps_locked_others(self):
        old = self.old_layer(self.other)
        fake = FakeArcPy([old], edit_workspace=self.temp.name)
        module.arcpy = fake
        module._create_vertex_layer()
        self.assertIn(old, fake.layers)
        self.assertEqual(len(fake.layers), 2)

    def test_creation_failure_preserves_previous_layers_and_environment(self):
        for failure in ('field', 'insert', 'add'):
            old = self.old_layer()
            fake = FakeArcPy([old], failure=failure)
            module.arcpy = fake
            with self.assertRaises(RuntimeError):
                module._create_vertex_layer()
            self.assertEqual(fake.layers, [old])
            self.assertTrue(fake.env.addOutputsToMap)
            self.assertFalse(any(kind in ('Delete', 'RemoveLayer') for kind, _ in fake.calls))

    def test_same_polygon_locked_does_not_create_duplicate(self):
        old = self.old_layer()
        old.rows = [(1, 'Α'), (2, 'Β'), (3, 'Γ')]
        fake = FakeArcPy([old], edit_workspace=self.temp.name)
        module.arcpy = fake
        module._create_vertex_layer()
        self.assertEqual(fake.layers, [old])
        self.assertFalse(any(kind in ('Create', 'AddField', 'InsertCursor', 'RemoveLayer', 'Delete') for kind, _ in fake.calls))
        self.assertEqual(old.rows, [(1, 'Α'), (2, 'Β'), (3, 'Γ')])

    def test_same_polygon_refresh_preserves_names_and_other_layers(self):
        old = self.old_layer()
        old.rows = [(1, 'Α'), (2, 'Β'), (3, 'Γ')]
        other = self.old_layer(self.other)
        fake = FakeArcPy([old, other])
        module.arcpy = fake
        module._create_vertex_layer()
        self.assertEqual(len(fake.layers), 2)
        self.assertNotIn(old, fake.layers)
        self.assertIn(other, fake.layers)
        self.assertEqual([row[2] for row in fake.layers[0].rows], ['Α', 'Β', 'Γ'])
        module._create_vertex_layer()
        self.assertEqual(len(fake.layers), 2)
        self.assertEqual([row[2] for row in fake.layers[0].rows], ['Α', 'Β', 'Γ'])

    def test_vertex_count_change_uses_default_names(self):
        old = self.old_layer()
        old.rows = [(1, 'Α'), (2, 'Β'), (3, 'Γ')]
        fake = FakeArcPy([old])
        module.arcpy = fake
        self.vertices = [(0, 0), (10, 0), (10, 10), (0, 10)]
        module._create_vertex_layer()
        self.assertEqual([row[2] for row in fake.layers[0].rows], ['1', '2', '3', '4'])

    def test_emf_renderer_and_source_reading_unchanged(self):
        before = ast.parse((ROOT / 'tests/baselines/baseline_v1.7.6.py').read_text())
        after = ast.parse(SOURCE.read_text())
        definitions = lambda tree: {n.name: ast.dump(n) for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        old, new = definitions(before), definitions(after)
        for name in ('_copy_vector_table_to_clipboard', '_fill_vector_box', '_find_single_selected_polygon', '_extract_vertices', '_vertex_names_for_polygon', '_table_rows', 'DistancesComboBox'):
            self.assertEqual(old[name], new[name], name)
        self.assertNotIn('stopEditing(', SOURCE.read_text())
        self.assertNotIn('startEditing(', SOURCE.read_text())
        self.assertNotIn('UpdateCursor(', SOURCE.read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
