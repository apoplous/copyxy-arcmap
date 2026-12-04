"""Offline validation only. This is NOT a Windows GDI or ArcMap test."""
import ast
import ctypes
from pathlib import Path
import sys
import types
import unittest
from lib2to3 import pygram, pytree
from lib2to3.pgen2 import driver
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / 'tests/baselines/baseline_stable_v1.8.0.py'
SOURCE = ROOT / 'Install/copyxy_native_lite.py'
source = SOURCE.read_text()
sys.modules['arcpy'] = types.ModuleType('arcpy')
sys.modules['pythonaddins'] = types.ModuleType('pythonaddins')
module = types.ModuleType('copyxy_test')
module.__file__ = str(SOURCE)
module.unicode = str
exec(compile(source, str(SOURCE), 'exec'), module.__dict__)


class NativeFunction:
    def __init__(self, call):
        self.call = call

    def __call__(self, *args):
        return self.call(*args)


class FakeWindows:
    """Records intended drawing calls; never pretends to generate an EMF."""
    def __init__(self, caps=None, failure=None):
        self.caps = caps or {4: 508, 6: 286, 8: 1920, 10: 1080, 88: 96, 90: 96}
        self.failure = failure
        self.calls = []
        self.polygons = []
        self.texts = []
        self.fonts = set()
        self.selected = {}
        self.brush = None
        self.pen = None
        self.frame = None
        self.clipboard_handle = None
        self.polygon_number = 0
        self.user32 = self
        self.gdi32 = self

    def __getattr__(self, name):
        function = NativeFunction(lambda *args: self.call(name, args))
        setattr(self, name, function)
        return function

    def call(self, name, args):
        self.calls.append((name, args))
        if name == 'GetDC':
            return 0 if self.failure == 'dc' else 10
        if name == 'CreateFontW':
            if self.failure == 'font' and len(self.fonts) == 1:
                return 0
            handle = 1000 + len(self.fonts)
            self.fonts.add(handle)
            return handle
        if name == 'SelectObject':
            hdc, handle = args
            if handle == 208:
                self.pen = handle
            elif handle in (200, 204):
                self.brush = handle
            old = self.selected.get(hdc, 999)
            self.selected[hdc] = handle
            return old
        if name == 'GetStockObject':
            return 200 + args[0]
        if name == 'GetTextExtentPoint32W':
            args[3]._obj.cx = len(args[1]) * 9
            args[3]._obj.cy = 17
            return 1
        if name == 'GetDeviceCaps':
            return self.caps.get(args[1], 0)
        if name == 'CreateEnhMetaFileW':
            r = args[2]._obj
            self.frame = (r.left, r.top, r.right, r.bottom)
            return 0 if self.failure == 'emf' else 20
        if name == 'SetMapMode' and self.failure == 'map':
            return 0
        if name == 'Polygon':
            self.polygon_number += 1
            if self.failure == 'polygon' and self.polygon_number == 2:
                return 0
            points = [(p.x, p.y) for p in args[1]]
            assert self.pen == 208
            self.polygons.append((self.brush, points))
            return 1
        if name == 'TextOutW':
            self.texts.append((args[1], args[2], args[3]))
        if name == 'CloseEnhMetaFile':
            return 0 if self.failure == 'close_emf' else 30
        if name == 'OpenClipboard':
            return 0 if self.failure == 'busy' else 1
        if name == 'SetClipboardData':
            if self.failure == 'clipboard':
                return 0
            assert args[0] == 14
            self.clipboard_handle = args[1]
            return args[1]
        return 1


def render(vertices, names, distances, caps=None, failure=None):
    win = FakeWindows(caps, failure)
    previous = getattr(ctypes, 'windll', None)
    ctypes.windll = win
    try:
        module._copy_vector_table_to_clipboard(vertices, names, distances)
    finally:
        if previous is None:
            del ctypes.windll
        else:
            ctypes.windll = previous
    return win


class Validate(unittest.TestCase):
    def test_source_scope_and_syntax(self):
        old = ast.parse(BASELINE.read_text())
        new = ast.parse(source)
        definitions = lambda tree: {
            node.name: ast.dump(node, include_attributes=False)
            for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
        }
        before, after = definitions(old), definitions(new)
        removed = set(before) - set(after)
        self.assertFalse(removed)
        changed = [name for name in before if name in after and before[name] != after[name]]
        self.assertEqual(set(changed), {'HelpButton', '_create_vertex_layer'})
        self.assertEqual(set(after) - set(before), {'_ensure_metric_projected', '_side_midpoint_labels', '_length_temp_basename', '_is_our_length_layer', '_matching_length_layer', '_configure_length_labels', '_refresh_side_lengths', 'SideLengthsButton', '_pick_point_text', 'PickPointTool', '_layer_lock_free', '_layer_is_visible', '_build_label_overlay', '_length_label_rows', '_measure_temp_basename', '_is_our_measure_layer', '_matching_measure_layer', '_read_measure_pairs', '_nearest_vertex', '_resolve_measure_pairs', '_add_measure_pair', '_remove_measure_pair', '_measure_label_rows', '_add_or_remove_measurement', 'MeasureTool'})
        driver.Driver(pygram.python_grammar, convert=pytree.convert).parse_string(source)
        prohibited = (ast.JoinedStr, ast.AnnAssign, ast.AsyncFunctionDef, ast.NamedExpr)
        self.assertFalse(any(isinstance(n, prohibited) for n in ast.walk(new)))
        self.assertNotIn('gdi32.Rectangle(', source)
        self.assertNotIn('gdi32.LineTo(', source)
        self.assertNotIn('UpdateCursor(', source)
        self.assertNotIn('StartEditing(', source)
        for node in ast.walk(new):
            if isinstance(node, (ast.FunctionDef, ast.Lambda)):
                self.assertIsNone(node.args.kwarg and node.args.kwarg.annotation)
                self.assertFalse(node.args.kwonlyargs)
        print('Preserved definitions from stable 1.8.0:', len(before) - len(changed) - len(removed))

    def test_grid_geometry_text_and_scale(self):
        cases = 0
        for count in (3, 8, 40):
            vertices = [(376800.0 + i * 3.5, 4433250.0 + i * 2.25) for i in range(count)]
            for custom in (False, True):
                names = ['Κορυφή Α' + str(i) if custom else str(i + 1) for i in range(count)]
                for distances in (False, True):
                    for caps in (
                        {4: 508, 6: 286, 8: 1920, 10: 1080, 88: 96, 90: 96},
                        {4: 340, 6: 190, 8: 2560, 10: 1440, 88: 144, 90: 144},
                        {4: 0, 6: 0, 8: 0, 10: 0, 88: 120, 90: 144},
                    ):
                        win = render(vertices, names, distances, caps)
                        cases += 1
                        headers, rows = module._table_rows(vertices, names, distances)
                        self.assertEqual([t[2] for t in win.texts], headers + sum(rows, []))
                        self.assertEqual(len(win.polygons), 2 + (count + 1) * len(headers))
                        self.assertEqual(win.clipboard_handle, 30)
                        self.assertFalse(any(n in ('Rectangle', 'LineTo') for n, _ in win.calls))
                        canvas = win.polygons[0][1]
                        cw, ch = canvas[2]
                        image = Image.new('RGB', (cw, ch), 'white')
                        draw = ImageDraw.Draw(image)
                        for brush, points in win.polygons:
                            left, top = points[0]
                            right, bottom = points[2]
                            self.assertLess(left, right)
                            self.assertLess(top, bottom)
                            draw.rectangle((left, top, right - 1, bottom - 1), fill='black' if brush == 204 else 'white')
                        black = (0, 0, 0)
                        left, top = win.polygons[1][1][0]
                        right, bottom = win.polygons[1][1][2]
                        for y in range(top, bottom):
                            for x in (left, left + 1, right - 2, right - 1):
                                self.assertEqual(image.getpixel((x, y)), black)
                        for x in range(left, right):
                            for y in (top, top + 1, bottom - 2, bottom - 1):
                                self.assertEqual(image.getpixel((x, y)), black)
                        for y in range(top + 30, bottom, 30):
                            self.assertTrue(all(image.getpixel((x, y)) == black for x in range(left, right)))
                        # Expected column boundaries computed from measured contents.
                        boundary = left
                        for col in range(len(headers) - 1):
                            boundary += max(len(headers[col]), max(len(row[col]) for row in rows)) * 9 + 18
                            self.assertTrue(all(image.getpixel((boundary, y)) == black for y in range(top, bottom)))
                        self.assertTrue(all(left + 2 <= points[0][0] and points[2][0] <= right - 2
                                            and top + 2 <= points[0][1] and points[2][1] <= bottom - 2
                                            for _, points in win.polygons[2:]))
                        fx = (cw * caps[4] * 100 + caps[8] - 1) // caps[8] if caps[4] else (cw * 2540 + caps[88] - 1) // caps[88]
                        fy = (ch * caps[6] * 100 + caps[10] - 1) // caps[10] if caps[6] else (ch * 2540 + caps[90] - 1) // caps[90]
                        self.assertEqual(win.frame, (0, 0, fx, fy))
                        self.assertEqual(sum(n == 'DeleteObject' for n, _ in win.calls), 2)
                        self.assertFalse(any(n == 'DeleteEnhMetaFile' for n, _ in win.calls))
        print('Mocked geometry/text/scale scenarios:', cases)

    def test_failure_cleanup(self):
        vertices = [(0, 0), (10, 0), (0, 10)]
        for failure in ('dc', 'font', 'emf', 'map', 'polygon', 'close_emf', 'busy', 'clipboard'):
            win = FakeWindows(failure=failure)
            previous = getattr(ctypes, 'windll', None)
            ctypes.windll = win
            try:
                with self.assertRaises(RuntimeError):
                    module._copy_vector_table_to_clipboard(vertices, ['1', '2', '3'], False)
            finally:
                if previous is None:
                    del ctypes.windll
                else:
                    ctypes.windll = previous
            deleted = {args[0] for name, args in win.calls if name == 'DeleteObject'}
            self.assertEqual(deleted, win.fonts)
            self.assertIsNone(win.clipboard_handle)
            if failure != 'dc':
                self.assertTrue(any(n == 'ReleaseDC' for n, _ in win.calls))
            if failure in ('map', 'polygon', 'busy', 'clipboard'):
                self.assertTrue(any(n == 'DeleteEnhMetaFile' for n, _ in win.calls))
            if failure == 'clipboard':
                self.assertTrue(any(n == 'CloseClipboard' for n, _ in win.calls))


if __name__ == '__main__':
    unittest.main(verbosity=2)
