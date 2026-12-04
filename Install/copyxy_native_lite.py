# -*- coding: utf-8 -*-
"""
Copy XY - Native Lite
ArcGIS Desktop 10.1 / Python 2.7
Version 1.12.1

Design goal:
Keep the tool minimal and responsive.

NO TKINTER.
Only native ArcMap Python Add-In controls and native ArcMap message boxes.

GIS DATA SAFETY
---------------
- arcpy.da.SearchCursor only
- no edit session
- no UpdateCursor
- no delete / calculate / repair
- no save back to feature data
- source polygon data is always read-only
- Show Vertices creates only a temporary point shapefile in Windows TEMP
- Copy operations write only to the Windows clipboard
"""

import arcpy
import pythonaddins
import ctypes
import os
import tempfile
import hashlib
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Session-only toggle. OFF by default.
_include_distances = False



def _message(text, title=u"Copy XY"):
    pythonaddins.MessageBox(text, title, 0)


def _selection_ids_from_desc(desc):
    """
    ArcGIS Desktop 10.1-compatible selection reader.

    IMPORTANT:
    ArcGIS 10.1 arcpy.mapping.Layer does not expose getSelectionSet().
    We therefore read FIDSet directly from the Describe object that we already
    created for the layer. This avoids both:
      - an unsupported method call/exception per polygon layer, and
      - a second Describe call.
    """
    fidset = getattr(desc, "FIDSet", "")
    if fidset is None or str(fidset).strip() == "":
        return []

    return [
        x.strip()
        for x in str(fidset).replace(",", ";").split(";")
        if x.strip()
    ]


def _find_single_selected_polygon():
    """
    Find exactly one selected polygon in the ACTIVE data frame.

    Performance strategy for ArcGIS Desktop 10.1:
    - scan only the active data frame
    - exactly one Describe call per feature layer
    - use that same Describe object's FIDSet for selection
    - no unsupported getSelectionSet() call and therefore no exception fallback

    Returns (layer, oid, geometry, describe).
    """
    mxd = arcpy.mapping.MapDocument("CURRENT")
    df = mxd.activeDataFrame
    selected = []

    for lyr in arcpy.mapping.ListLayers(mxd, "", df):
        try:
            if not lyr.isFeatureLayer:
                continue

            desc = arcpy.Describe(lyr)

            if not hasattr(desc, "shapeType"):
                continue

            if desc.shapeType.lower() != "polygon":
                continue

            selection_ids = _selection_ids_from_desc(desc)
            if selection_ids:
                selected.append((lyr, selection_ids, desc))

        except:
            # Ignore group/broken/non-feature layers.
            pass

    total = sum(len(item[1]) for item in selected)

    if total == 0:
        raise ValueError(
            u"Δεν βρέθηκε επιλεγμένο πολύγωνο.\n\n"
            u"Επιλέξτε ένα polygon με το Select Features."
        )

    if len(selected) != 1 or total != 1:
        raise ValueError(
            u"Πρέπει να είναι επιλεγμένο ακριβώς ένα πολύγωνο.\n\n"
            u"Αυτή τη στιγμή βρέθηκαν {0} επιλεγμένα πολύγωνα.".format(total)
        )

    layer, selection_ids, desc = selected[0]
    oid_field = desc.OIDFieldName

    # READ ONLY. SearchCursor on a feature layer honors its current selection.
    with arcpy.da.SearchCursor(layer, [oid_field, "SHAPE@"]) as cursor:
        rows = list(cursor)

    if len(rows) != 1:
        raise RuntimeError(
            u"Έλεγχος ασφαλείας: το ArcGIS επέστρεψε {0} εγγραφές αντί για 1.".format(
                len(rows)
            )
        )

    oid, geometry = rows[0]
    return layer, oid, geometry, desc


def _extract_vertices(geometry):
    """
    Conservative behavior:
    single-part, single-ring polygons only.
    """
    if geometry is None:
        raise ValueError(u"Η γεωμετρία του πολυγώνου είναι κενή.")

    try:
        if geometry.pointCount == 0:
            raise ValueError(u"Η γεωμετρία του πολυγώνου είναι κενή.")
    except AttributeError:
        pass

    if geometry.partCount != 1:
        raise ValueError(
            u"Το επιλεγμένο πολύγωνο είναι multipart.\n\n"
            u"Για αποφυγή λάθους, αυτή η έκδοση δεν εξάγει multipart πολύγωνα."
        )

    part = geometry.getPart(0)
    vertices = []
    ring_separators = 0

    for pt in part:
        if pt is None:
            ring_separators += 1
        else:
            vertices.append((pt.X, pt.Y))

    if ring_separators > 0:
        raise ValueError(
            u"Το επιλεγμένο πολύγωνο έχει εσωτερικό δακτύλιο (τρύπα) "
            u"ή περισσότερα rings.\n\n"
            u"Για αποφυγή λάθους, αυτή η έκδοση δεν το εξάγει."
        )

    if len(vertices) < 3:
        raise ValueError(u"Δεν βρέθηκαν αρκετές κορυφές.")

    # ArcGIS polygons commonly repeat the first vertex at the end.
    if len(vertices) > 1:
        x0, y0 = vertices[0]
        xn, yn = vertices[-1]

        if abs(x0 - xn) < 1e-9 and abs(y0 - yn) < 1e-9:
            vertices = vertices[:-1]

    return vertices


def _fmt_coord(value):
    # Final version: coordinates are always shown/copied with 2 decimals.
    return ("%.2f" % value).replace(".", ",")


def _fmt_greek_number(value, decimals=2):
    fmt = "%." + str(decimals) + "f"
    raw = fmt % value
    whole, frac = raw.split(".")

    negative = whole.startswith("-")
    if negative:
        whole = whole[1:]

    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]

    groups.insert(0, whole)

    result = ".".join(groups) + "," + frac

    if negative:
        result = "-" + result

    return result




# ---------------------------------------------------------------------------
# Vertex names
#
# The polygon remains the single source of truth for geometry/order.
# Optional display names come only from the editable temporary
# "Copy XY Vertices" layer created by Show Vertices.
# ---------------------------------------------------------------------------

def _source_path(layer):
    try:
        return unicode(layer.dataSource)
    except:
        return unicode(layer.name)


def _default_vertex_names(vertices):
    return [unicode(i) for i in range(1, len(vertices) + 1)]


def _is_copyxy_vertices_layer(lyr):
    """
    Identify Copy XY temporary vertex layers by:
    - POINT_NO + POINT_NAME fields
    - datasource inside Copy XY's dedicated Windows TEMP folder

    Technical SRC fields are intentionally not stored anymore.
    """
    try:
        if not lyr.isFeatureLayer:
            return False
    except:
        return False

    try:
        field_names = set(
            field.name.upper()
            for field in arcpy.ListFields(lyr)
        )
    except:
        return False

    required = set([
        "POINT_NO",
        "POINT_NAME"
    ])

    if not required.issubset(field_names):
        return False

    try:
        ds = unicode(lyr.dataSource).lower().replace("/", "\\")
        temp_root = unicode(COPYXY_VERTICES_TEMP_DIR).lower().replace("/", "\\")
        base_name = os.path.basename(ds)

        return (
            ds.startswith(temp_root + "\\")
            and base_name.startswith("copyxy_v_")
        )
    except:
        return False


def _find_matching_vertex_layer(layer, oid):
    """
    Find the temporary vertex layer for the selected polygon.

    Each source polygon has a deterministic shapefile basename derived from
    source data path + OID. New generations live in isolated TEMP workspaces.

    Therefore no SRC_PATH / SRC_OID fields are needed in the visible table.
    """
    mxd = arcpy.mapping.MapDocument("CURRENT")
    df = mxd.activeDataFrame

    for lyr in arcpy.mapping.ListLayers(mxd, "", df):
        # New layers are inserted at TOP, so this also selects the newest
        # generation if an older layer must remain because it is being edited.
        if _vertex_layer_matches(lyr, layer, oid):
            return lyr

    return None


def _vertex_names_for_polygon(layer, oid, vertices):
    """
    Geometry/order always comes from the selected polygon.

    If its matching temporary Copy XY Vertices layer exists, POINT_NAME is
    read in POINT_NO order. Otherwise names safely fall back to 1,2,3,...

    Blank POINT_NAME values fall back to their point number.
    """
    defaults = _default_vertex_names(vertices)
    vertex_layer = _find_matching_vertex_layer(layer, oid)

    if vertex_layer is None:
        return defaults

    names_by_no = {}

    try:
        with arcpy.da.SearchCursor(
            vertex_layer,
            ["POINT_NO", "POINT_NAME"]
        ) as cursor:
            for point_no, point_name in cursor:
                try:
                    number = int(point_no)
                except:
                    return defaults

                if number < 1 or number > len(vertices):
                    return defaults

                if point_name is None or unicode(point_name).strip() == u"":
                    value = unicode(number)
                else:
                    value = unicode(point_name).strip()

                names_by_no[number] = value

    except:
        raise RuntimeError(
            u"Δεν ήταν δυνατή η ανάγνωση των ονομάτων από το "
            u"αντίστοιχο layer κορυφών.\n\n"
            u"Αν έχετε ενεργό Edit Session, κάντε πρώτα "
            u"Editor > Save Edits και ξαναδοκιμάστε."
        )

    if len(names_by_no) != len(vertices):
        return defaults

    for number in range(1, len(vertices) + 1):
        if number not in names_by_no:
            return defaults

    return [
        names_by_no[number]
        for number in range(1, len(vertices) + 1)
    ]



def _build_all_text(vertices, names, include_distances):
    if include_distances:
        header = u"Σημείο\tX\tY\tΠλευρά\tΜήκος (m)"
        sides = _side_values(vertices, names)
    else:
        header = u"Σημείο\tX\tY"
        sides = None

    lines = [header]

    for index, item in enumerate(zip(names, vertices)):
        name, xy = item
        x, y = xy

        if include_distances:
            side_name, length_text = sides[index]
            lines.append(
                u"{0}\t{1}\t{2}\t{3}\t{4}".format(
                    name,
                    _fmt_coord(x),
                    _fmt_coord(y),
                    side_name,
                    length_text
                )
            )
        else:
            lines.append(
                u"{0}\t{1}\t{2}".format(
                    name,
                    _fmt_coord(x),
                    _fmt_coord(y)
                )
            )

    return u"\r\n".join(lines)


def _set_clipboard_unicode(text):
    if not isinstance(text, unicode):
        text = unicode(text, "utf-8")

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
    kernel32.GlobalFree.restype = wintypes.HANDLE

    data = text + u"\0"
    size = len(data) * ctypes.sizeof(ctypes.c_wchar)

    h_global = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)

    if not h_global:
        raise RuntimeError(
            u"Δεν ήταν δυνατή η δέσμευση μνήμης για το Clipboard."
        )

    locked = kernel32.GlobalLock(h_global)

    if not locked:
        kernel32.GlobalFree(h_global)
        raise RuntimeError(
            u"Δεν ήταν δυνατό το άνοιγμα της μνήμης Clipboard."
        )

    try:
        ctypes.memmove(
            locked,
            ctypes.create_unicode_buffer(data),
            size
        )
    finally:
        kernel32.GlobalUnlock(h_global)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(h_global)
        raise RuntimeError(
            u"Το Clipboard χρησιμοποιείται από άλλη εφαρμογή. Δοκιμάστε ξανά."
        )

    try:
        user32.EmptyClipboard()

        if not user32.SetClipboardData(CF_UNICODETEXT, h_global):
            kernel32.GlobalFree(h_global)
            raise RuntimeError(
                u"Δεν ήταν δυνατή η αντιγραφή στο Clipboard."
            )

        h_global = None

    finally:
        user32.CloseClipboard()




# Windows clipboard / GDI constants for vector table copy.
CF_ENHMETAFILE = 14
TRANSPARENT = 1
PS_SOLID = 0
FW_NORMAL = 400
FW_BOLD = 700
DEFAULT_CHARSET = 1
OUT_DEFAULT_PRECIS = 0
CLIP_DEFAULT_PRECIS = 0
DEFAULT_QUALITY = 0
FF_DONTCARE = 0
WHITE_BRUSH = 0
WHITE_PEN = 6
BLACK_PEN = 7
BLACK_BRUSH = 4
LOGPIXELSX = 88
LOGPIXELSY = 90
NULL_PEN = 8
MM_TEXT = 1
HORZSIZE = 4
VERTSIZE = 6
HORZRES = 8
VERTRES = 10


class SIZE(ctypes.Structure):
    _fields_ = [
        ("cx", ctypes.c_long),
        ("cy", ctypes.c_long)
    ]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long)
    ]


def _side_values(vertices, names):
    """
    Return one (side_label, length_text) pair per vertex.

    Keeping side and numeric length separate gives the vector table a true
    right-aligned numeric distance column.
    """
    result = []
    count = len(vertices)

    for i in range(count):
        x1, y1 = vertices[i]
        x2, y2 = vertices[(i + 1) % count]

        dx = x2 - x1
        dy = y2 - y1
        length = (dx * dx + dy * dy) ** 0.5

        start_name = names[i]
        end_name = names[(i + 1) % count]

        result.append((
            u"{0}-{1}".format(start_name, end_name),
            ("%.2f" % length).replace(".", ",")
        ))

    return result


def _table_rows(vertices, names, include_distances):
    headers = [u"Σημείο", u"X", u"Y"]

    if include_distances:
        headers.extend([u"Πλευρά", u"Μήκος (m)"])
        sides = _side_values(vertices, names)
    else:
        sides = None

    rows = []

    for i, (x, y) in enumerate(vertices):
        row = [
            names[i],
            _fmt_coord(x),
            _fmt_coord(y)
        ]

        if include_distances:
            side_name, length_text = sides[i]
            row.extend([side_name, length_text])

        rows.append(row)

    return headers, rows


def _create_font(gdi32, height_px, bold=False):
    weight = FW_BOLD if bold else FW_NORMAL

    return gdi32.CreateFontW(
        -int(height_px),
        0,
        0,
        0,
        weight,
        0,
        0,
        0,
        DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS,
        CLIP_DEFAULT_PRECIS,
        DEFAULT_QUALITY,
        FF_DONTCARE,
        u"Arial"
    )


def _text_size(hdc, gdi32, text_value):
    size = SIZE()
    text_value = unicode(text_value)

    if not gdi32.GetTextExtentPoint32W(
        hdc,
        text_value,
        len(text_value),
        ctypes.byref(size)
    ):
        return (len(text_value) * 8, 16)

    return (size.cx, size.cy)


def _draw_text_centered(hdc, gdi32, text_value, left, top, right, bottom):
    text_value = unicode(text_value)
    width, height = _text_size(hdc, gdi32, text_value)

    x = left + max(3, int((right - left - width) / 2))
    y = top + max(2, int((bottom - top - height) / 2))

    gdi32.TextOutW(
        hdc,
        x,
        y,
        text_value,
        len(text_value)
    )


def _draw_text_right(hdc, gdi32, text_value, left, top, right, bottom):
    text_value = unicode(text_value)
    width, height = _text_size(hdc, gdi32, text_value)

    x = max(left + 3, right - width - 7)
    y = top + max(2, int((bottom - top - height) / 2))

    gdi32.TextOutW(
        hdc,
        x,
        y,
        text_value,
        len(text_value)
    )


def _draw_text_left(hdc, gdi32, text_value, left, top, right, bottom):
    text_value = unicode(text_value)
    width, height = _text_size(hdc, gdi32, text_value)

    x = left + 7
    y = top + max(2, int((bottom - top - height) / 2))

    gdi32.TextOutW(
        hdc,
        x,
        y,
        text_value,
        len(text_value)
    )


def _fill_vector_box(hdc, gdi32, left, top, right, bottom):
    """Fill a closed vector polygon with the selected brush and NULL_PEN.

    Deliberately avoid Rectangle/EMR_RECTANGLE, including for border strips.
    All grid edges are areas left between cell fills, not edge strokes.
    """
    points = (wintypes.POINT * 4)(
        wintypes.POINT(left, top),
        wintypes.POINT(right, top),
        wintypes.POINT(right, bottom),
        wintypes.POINT(left, bottom)
    )
    if not gdi32.Polygon(hdc, points, len(points)):
        raise RuntimeError(u"Δεν ήταν δυνατή η σχεδίαση του vector πίνακα.")


def _copy_vector_table_to_clipboard(vertices, names, include_distances):
    """
    Create a true bordered vector table as a Windows Enhanced Metafile (EMF)
    and place it on the clipboard.

    ArcMap can paste EMF graphics directly into Layout View. The pasted table
    is a single movable/scalable graphic and no ArcMap layout element is
    created or modified programmatically by this add-in.
    """
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    # Bind handles/pointers explicitly; ArcMap 10.1 itself is 32-bit.
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    gdi32.CreateEnhMetaFileW.argtypes = [
        wintypes.HDC, wintypes.LPCWSTR, ctypes.POINTER(RECT), wintypes.LPCWSTR
    ]
    gdi32.CreateEnhMetaFileW.restype = wintypes.HDC
    gdi32.CloseEnhMetaFile.argtypes = [wintypes.HDC]
    gdi32.CloseEnhMetaFile.restype = wintypes.HANDLE
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetMapMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.GetTextExtentPoint32W.argtypes = [
        wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(SIZE)
    ]
    gdi32.TextOutW.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int
    ]
    gdi32.Polygon.argtypes = [
        wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.c_int
    ]
    gdi32.Polygon.restype = wintypes.BOOL
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteEnhMetaFile.argtypes = [wintypes.HANDLE]

    headers, rows = _table_rows(vertices, names, include_distances)

    # Temporary screen DC is used only to measure text and define EMF scale.
    screen_dc = user32.GetDC(None)
    if not screen_dc:
        raise RuntimeError(u"Δεν ήταν δυνατή η δημιουργία του πίνακα.")

    emf_dc = None
    emf_handle = None
    font = None
    font_bold = None
    old_font = None

    try:
        # Create fonts for measurement.
        font = _create_font(gdi32, 17, False)
        font_bold = _create_font(gdi32, 17, True)
        if not font or not font_bold:
            raise RuntimeError(u"Δεν ήταν δυνατή η δημιουργία γραμματοσειράς.")

        old_font = gdi32.SelectObject(screen_dc, font)

        # Compute practical column widths from the actual content.
        col_widths = []
        padding_x = 18

        for col_idx, header in enumerate(headers):
            gdi32.SelectObject(screen_dc, font_bold)
            max_width, _ = _text_size(screen_dc, gdi32, header)

            gdi32.SelectObject(screen_dc, font)
            for row in rows:
                width, _ = _text_size(screen_dc, gdi32, row[col_idx])
                if width > max_width:
                    max_width = width

            col_widths.append(max_width + padding_x)

        row_height = 30
        total_width = sum(col_widths)
        total_height = row_height * (len(rows) + 1)

        # Retain the existing canvas size. The fix is the vector primitive
        # and full-grid fill construction below, not a larger safety margin.
        canvas_margin = 4
        table_left = canvas_margin
        table_top = canvas_margin
        canvas_width = total_width + (canvas_margin * 2)
        canvas_height = total_height + (canvas_margin * 2)

        # rclFrame is in 0.01 mm; MM_TEXT drawing uses reference-device pixels.
        # Use the SAME device metrics that GDI stores in the EMF header,
        # rather than assuming 96 DPI for an arbitrary screen DC.
        width_mm = gdi32.GetDeviceCaps(screen_dc, HORZSIZE)
        height_mm = gdi32.GetDeviceCaps(screen_dc, VERTSIZE)
        width_px = gdi32.GetDeviceCaps(screen_dc, HORZRES)
        height_px = gdi32.GetDeviceCaps(screen_dc, VERTRES)
        if width_mm > 0 and width_px > 0:
            frame_width = (canvas_width * width_mm * 100 + width_px - 1) // width_px
        else:
            dpi_x = max(1, gdi32.GetDeviceCaps(screen_dc, LOGPIXELSX) or 96)
            frame_width = (canvas_width * 2540 + dpi_x - 1) // dpi_x
        if height_mm > 0 and height_px > 0:
            frame_height = (canvas_height * height_mm * 100 + height_px - 1) // height_px
        else:
            dpi_y = max(1, gdi32.GetDeviceCaps(screen_dc, LOGPIXELSY) or 96)
            frame_height = (canvas_height * 2540 + dpi_y - 1) // dpi_y
        frame = RECT(
            0,
            0,
            frame_width,
            frame_height
        )

        emf_dc = gdi32.CreateEnhMetaFileW(
            screen_dc,
            None,
            ctypes.byref(frame),
            u"Copy XY\0Coordinate Table\0\0"
        )

        if not emf_dc:
            raise RuntimeError(u"Δεν ήταν δυνατή η δημιουργία του vector πίνακα.")

        if not gdi32.SetMapMode(emf_dc, MM_TEXT):
            raise RuntimeError(u"Δεν ήταν δυνατή η ρύθμιση του vector πίνακα.")

        # Filled polygons only: white canvas, black table, white cell interiors.
        # NULL_PEN means no grid line relies on a stroke at a bounding edge.
        white_brush = gdi32.GetStockObject(WHITE_BRUSH)
        black_brush = gdi32.GetStockObject(BLACK_BRUSH)
        null_pen = gdi32.GetStockObject(NULL_PEN)
        gdi32.SelectObject(emf_dc, null_pen)

        gdi32.SelectObject(emf_dc, white_brush)
        _fill_vector_box(
            emf_dc, gdi32, 0, 0, canvas_width, canvas_height
        )

        gdi32.SelectObject(emf_dc, black_brush)
        _fill_vector_box(
            emf_dc, gdi32, table_left, table_top,
            table_left + total_width, table_top + total_height
        )

        # Two-pixel outer border; adjacent one-pixel cell insets leave
        # two-pixel internal separators as well. Text positions are unchanged.
        cell_inset = 1
        outer_inset = 2
        last_col = len(headers) - 1
        gdi32.SelectObject(emf_dc, white_brush)
        for grid_row in range(len(rows) + 1):
            top = table_top + grid_row * row_height
            bottom = top + row_height
            x = table_left
            for col_idx, col_width in enumerate(col_widths):
                right = x + col_width
                _fill_vector_box(
                    emf_dc, gdi32,
                    x + (outer_inset if col_idx == 0 else cell_inset),
                    top + (outer_inset if grid_row == 0 else cell_inset),
                    right - (outer_inset if col_idx == last_col else cell_inset),
                    bottom - (outer_inset if grid_row == len(rows) else cell_inset)
                )
                x = right

        gdi32.SetBkMode(emf_dc, TRANSPARENT)
        gdi32.SetTextColor(emf_dc, 0x000000)

        # Header.
        gdi32.SelectObject(emf_dc, font_bold)
        x = table_left

        for col_idx, header in enumerate(headers):
            left = x
            right = x + col_widths[col_idx]

            header_top = table_top
            header_bottom = table_top + row_height

            _draw_text_centered(
                emf_dc, gdi32, header,
                left, header_top, right, header_bottom
            )

            x = right

        # Data rows.
        gdi32.SelectObject(emf_dc, font)

        for row_idx, row in enumerate(rows):
            top = table_top + (row_height * (row_idx + 1))
            bottom = top + row_height
            x = table_left

            for col_idx, value in enumerate(row):
                left = x
                right = x + col_widths[col_idx]

                if col_idx == 0:
                    _draw_text_centered(
                        emf_dc, gdi32, value,
                        left, top, right, bottom
                    )
                elif col_idx in (1, 2):
                    _draw_text_right(
                        emf_dc, gdi32, value,
                        left, top, right, bottom
                    )
                elif include_distances and col_idx in (3, 4):
                    # Side and Length are visually paired columns.
                    # Centering both is clearer in the compact layout table.
                    _draw_text_centered(
                        emf_dc, gdi32, value,
                        left, top, right, bottom
                    )
                else:
                    _draw_text_left(
                        emf_dc, gdi32, value,
                        left, top, right, bottom
                    )

                x = right

        # Restore measurement DC font before deleting fonts.
        gdi32.SelectObject(screen_dc, old_font)

        emf_handle = gdi32.CloseEnhMetaFile(emf_dc)
        emf_dc = None

        if not emf_handle:
            raise RuntimeError(u"Δεν ήταν δυνατή η ολοκλήρωση του vector πίνακα.")

        # Clipboard takes ownership of the HENHMETAFILE on success.
        if not user32.OpenClipboard(None):
            raise RuntimeError(
                u"Το Clipboard χρησιμοποιείται από άλλη εφαρμογή. Δοκιμάστε ξανά."
            )

        try:
            user32.EmptyClipboard()

            if not user32.SetClipboardData(CF_ENHMETAFILE, emf_handle):
                raise RuntimeError(u"Δεν ήταν δυνατή η αντιγραφή του πίνακα.")

            emf_handle = None

        finally:
            user32.CloseClipboard()

    finally:
        if emf_dc:
            try:
                temp = gdi32.CloseEnhMetaFile(emf_dc)
                if temp:
                    gdi32.DeleteEnhMetaFile(temp)
            except:
                pass

        if emf_handle:
            try:
                gdi32.DeleteEnhMetaFile(emf_handle)
            except:
                pass

        if screen_dc:
            # Also release fonts when recording or clipboard transfer fails.
            if old_font:
                gdi32.SelectObject(screen_dc, old_font)
            if font:
                gdi32.DeleteObject(font)
            if font_bold:
                gdi32.DeleteObject(font_bold)
            user32.ReleaseDC(None, screen_dc)


def _copy_table(include_distances):
    layer, oid, geometry, desc = _find_single_selected_polygon()
    vertices = _extract_vertices(geometry)
    names = _vertex_names_for_polygon(
        layer,
        oid,
        vertices
    )

    _copy_vector_table_to_clipboard(
        vertices,
        names,
        include_distances
    )

    _message(
        u"Ο πίνακας αντιγράφηκε στο Clipboard.",
        u"Copy XY"
    )



COPYXY_VERTICES_LAYER_NAME = "Copy XY Vertices"
COPYXY_VERTICES_TEMP_DIR = os.path.join(tempfile.gettempdir(), "CopyXY_ArcMap")
COPYXY_VERTICES_TEMPLATE = os.path.join(
    os.path.dirname(__file__),
    "Copy XY Vertices.lyr"
)


def _vertex_temp_basename(layer, oid):
    key = (_source_path(layer) + u"|" + unicode(oid)).encode("utf-8")
    digest = hashlib.md5(key).hexdigest()[:12]
    return "copyxy_v_" + digest


def _vertex_temp_path(layer, oid):
    # Legacy flat path, retained for compatibility with earlier builds.
    return os.path.join(
        COPYXY_VERTICES_TEMP_DIR,
        _vertex_temp_basename(layer, oid) + ".shp"
    )


def _vertex_layer_matches(lyr, source_layer, oid):
    """Match old flat paths and isolated workspaces without GIS source edits."""
    if not _is_copyxy_vertices_layer(lyr):
        return False
    try:
        ds = unicode(lyr.dataSource).lower().replace("/", "\\")
        basename = ds.rsplit("\\", 1)[-1]
        expected = _vertex_temp_basename(source_layer, oid).lower() + ".shp"
        return basename == expected
    except:
        return False


def _vertex_display_name(layer, oid, multi):
    if not multi:
        return COPYXY_VERTICES_LAYER_NAME

    try:
        source_name = unicode(layer.name)
    except:
        source_name = u"Polygon"

    return u"{0} - {1} - {2}".format(
        COPYXY_VERTICES_LAYER_NAME,
        source_name,
        oid
    )


def _remove_vertex_layer_and_data(df, lyr):
    data_source = None

    try:
        data_source = unicode(lyr.dataSource)
    except:
        pass

    # Never remove a layer or its data while editing/schema locks may protect
    # it. This is only a lock test; it does not start/stop/save an edit session.
    if data_source:
        try:
            if arcpy.Exists(data_source) and not arcpy.TestSchemaLock(data_source):
                return False
        except:
            return False

    try:
        arcpy.mapping.RemoveLayer(df, lyr)
    except:
        return False

    if data_source:
        try:
            if arcpy.Exists(data_source):
                arcpy.Delete_management(data_source)
        except:
            pass
    return True


def _remove_matching_vertex_layer(mxd, df, source_layer, oid, exclude_path=None):
    """
    Remove only the temporary layer belonging to one source polygon.
    """
    for lyr in list(arcpy.mapping.ListLayers(mxd, "", df)):
        if not _vertex_layer_matches(lyr, source_layer, oid):
            continue

        try:
            ds = unicode(lyr.dataSource).lower().replace("/", "\\")
        except:
            continue

        if exclude_path is not None and ds == exclude_path:
            continue
        _remove_vertex_layer_and_data(df, lyr)


def _create_vertex_layer():
    """
    Prepare a new isolated shapefile BEFORE adding it to the map. Active edit
    sessions cannot intercept AddField on the shared TEMP shapefile workspace.
    Always keep other polygons' vertex layers. Only after success, replace
    older layers for THIS polygon. Do not create a duplicate generation when
    an existing matching layer is locked. Preserve its POINT_NAME values.

    Source polygons remain read-only.
    """
    layer, oid, geometry, desc = _find_single_selected_polygon()
    vertices = _extract_vertices(geometry)
    mxd = arcpy.mapping.MapDocument("CURRENT")
    df = mxd.activeDataFrame

    for existing in arcpy.mapping.ListLayers(mxd, "", df):
        if not _vertex_layer_matches(existing, layer, oid):
            continue
        try:
            can_replace = arcpy.TestSchemaLock(existing.dataSource)
        except:
            can_replace = False
        if not can_replace:
            _message(
                u"Οι κορυφές αυτού του πολυγώνου υπάρχουν ήδη, αλλά το "
                u"layer τους είναι κλειδωμένο.\n\n"
                u"Δεν δημιουργήθηκε δεύτερο layer. Για ανανέωση, "
                u"ολοκληρώστε το editing στο αντίστοιχο layer κορυφών "
                u"ή κλείστε ό,τι το χρησιμοποιεί και ξαναδοκιμάστε.",
                u"Copy XY"
            )
            return

    names = _vertex_names_for_polygon(layer, oid, vertices)

    spatial_ref = getattr(desc, "spatialReference", None)

    if not os.path.isdir(COPYXY_VERTICES_TEMP_DIR):
        os.makedirs(COPYXY_VERTICES_TEMP_DIR)

    fc_basename = _vertex_temp_basename(layer, oid)
    # Every generation gets a different folder, not merely a new filename.
    # Shapefile edit workspaces are folders; a filename change alone would
    # still leave AddField inside a folder participating in the edit session.
    fc_workspace = tempfile.mkdtemp(
        prefix=fc_basename + "_", dir=COPYXY_VERTICES_TEMP_DIR
    )
    fc_path = os.path.join(fc_workspace, fc_basename + ".shp")

    old_add_outputs = None
    try:
        old_add_outputs = arcpy.env.addOutputsToMap
    except:
        pass

    try:
        try:
            arcpy.env.addOutputsToMap = False
        except:
            pass

        arcpy.CreateFeatureclass_management(
            fc_workspace,
            fc_basename + ".shp",
            "POINT",
            "",
            "DISABLED",
            "DISABLED",
            spatial_ref
        )

        arcpy.AddField_management(fc_path, "POINT_NO", "LONG")
        arcpy.AddField_management(
            fc_path, "POINT_NAME", "TEXT", "", "", 40
        )

        # ArcGIS commonly creates an extra user field named "Id" in a new
        # shapefile. It is not used by Copy XY, so remove it to keep the
        # Attribute Table focused on POINT_NO and POINT_NAME.
        try:
            removable = [
                field.name
                for field in arcpy.ListFields(fc_path)
                if field.name.lower() == "id"
                and not getattr(field, "required", False)
            ]

            if removable:
                arcpy.DeleteField_management(fc_path, removable)
        except:
            # This cleanup is cosmetic only. Never fail vertex creation
            # because an ArcMap build refuses to remove Id.
            pass

        cursor = arcpy.da.InsertCursor(
            fc_path,
            [
                "SHAPE@XY",
                "POINT_NO",
                "POINT_NAME"
            ]
        )

        try:
            for point_no, item in enumerate(zip(vertices, names), 1):
                xy, point_name = item
                cursor.insertRow([
                    xy,
                    point_no,
                    point_name
                ])
        finally:
            del cursor

        if not os.path.exists(COPYXY_VERTICES_TEMPLATE):
            raise RuntimeError(
                u"Λείπει το ενσωματωμένο πρότυπο εμφάνισης "
                u"Copy XY Vertices.lyr."
            )

        temp_layer = arcpy.mapping.Layer(COPYXY_VERTICES_TEMPLATE)

        temp_layer.replaceDataSource(
            fc_workspace,
            "SHAPEFILE_WORKSPACE",
            fc_basename,
            True
        )

        temp_layer.name = _vertex_display_name(
            layer,
            oid,
            True
        )

        if temp_layer.isBroken:
            raise RuntimeError(
                u"Δεν ήταν δυνατή η σύνδεση του προσωρινού layer "
                u"με τα σημεία."
            )

        arcpy.mapping.AddLayer(df, temp_layer, "TOP")

    finally:
        if old_add_outputs is not None:
            try:
                arcpy.env.addOutputsToMap = old_add_outputs
            except:
                pass

    added_layer = None
    normalized_fc = unicode(fc_path).lower().replace("/", "\\")

    for lyr in arcpy.mapping.ListLayers(mxd, "", df):
        try:
            ds = unicode(lyr.dataSource).lower().replace("/", "\\")
        except:
            continue

        if ds == normalized_fc:
            added_layer = lyr
            break

    if added_layer is None:
        raise RuntimeError(
            u"Τα σημεία δημιουργήθηκαν αλλά δεν ήταν δυνατή η προσθήκη "
            u"του προσωρινού layer στον χάρτη."
        )

    # Preserve the old layers when any creation/field/insert/map-add step fails.
    # The new layer is now complete and verified; exclude it from cleanup.
    _remove_matching_vertex_layer(
        mxd, df, layer, oid, exclude_path=normalized_fc
    )

    try:
        if added_layer.supports("LABELCLASSES"):
            label_classes = added_layer.labelClasses
            if label_classes:
                label_classes[0].expression = "[POINT_NAME]"
                label_classes[0].showClassLabels = True
    except:
        pass

    try:
        if added_layer.supports("SHOWLABELS"):
            added_layer.showLabels = True
    except:
        pass

    try:
        added_layer.visible = True
    except:
        pass

    arcpy.RefreshTOC()
    arcpy.RefreshActiveView()
    # No success message: the new vertices are visible on the map.




def _show_numbered_vertices():
    _create_vertex_layer()


def _ensure_metric_projected(source_desc):
    """Prevent misleading 'm' values on geographic/foot-based data."""
    spatial_ref = getattr(source_desc, "spatialReference", None)
    if spatial_ref is None:
        raise ValueError(u"Δεν βρέθηκε σύστημα αναφοράς στο πολύγωνο.")

    ref_type = unicode(getattr(spatial_ref, "type", u"Unknown"))
    if ref_type.lower() != "projected":
        raise ValueError(
            u"Τα μήκη πλευρών απαιτούν προβολικό σύστημα σε μέτρα "
            u"(π.χ. ΕΓΣΑ87 / EPSG:2100)."
        )

    try:
        scale = float(spatial_ref.metersPerUnit)
    except:
        scale = None

    if scale is None:
        linear_unit = unicode(getattr(spatial_ref, "linearUnitName", u"")).strip().lower()
        if linear_unit not in ("meter", "metre", "meters", "metres"):
            raise ValueError(
                u"Δεν επιβεβαιώθηκαν μετρικές μονάδες στη γεωμετρία. "
                u"Ελέγξτε το σύστημα αναφοράς."
            )
    elif not abs(scale - 1.0) <= 1.0e-8:
        raise ValueError(
            u"Το σύστημα αναφοράς δεν χρησιμοποιεί μέτρα. "
            u"Δεν δημιουργήθηκαν ετικέτες μηκών."
        )

    return spatial_ref


def _side_midpoint_labels(vertices):
    """Return (side_index, xy_midpoint, display_text) with closure included."""
    count = len(vertices)
    result = []
    # Reuse the exact formatting/calculation path from Copy Table.
    side_values = _side_values(vertices, _default_vertex_names(vertices))
    for idx in range(count):
        x1, y1 = vertices[idx]
        x2, y2 = vertices[(idx + 1) % count]
        length_text = side_values[idx][1]
        center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
        result.append((idx + 1, center, length_text))
    return result



# Side-label datasets are separate from vertex datasets. Every generation
# gets a fresh folder so AddField never targets the current edit workspace.
COPYXY_SIDE_LAYER_PREFIX = u"Copy XY - Μήκη πλευρών"


def _length_temp_basename(source_layer, oid):
    key = (_source_path(source_layer) + u"|" + unicode(oid)).encode("utf-8")
    return "copyxy_len_" + hashlib.md5(key).hexdigest()[:12]


def _is_our_length_layer(candidate):
    try:
        if not candidate.isFeatureLayer:
            return False
        ds = unicode(candidate.dataSource).lower().replace("/", "\\")
        root = unicode(COPYXY_VERTICES_TEMP_DIR).lower().replace("/", "\\")
        name = ds.rsplit("\\", 1)[-1]
        return (ds.startswith(root + "\\") and
                name.startswith("copyxy_len_") and name.endswith(".shp"))
    except:
        return False


def _matching_length_layer(mxd, df, source_layer, oid):
    expected = _length_temp_basename(source_layer, oid).lower() + ".shp"
    for candidate in arcpy.mapping.ListLayers(mxd, "", df):
        if not _is_our_length_layer(candidate):
            continue
        ds = unicode(candidate.dataSource).lower().replace("/", "\\")
        if ds.rsplit("\\", 1)[-1] == expected:
            return candidate
    return None


def _configure_length_labels(layer, visible=True):
    """Hide midpoint features, retaining the template's dynamic text labels.

    ArcMap draws feature geography and dynamic labels separately. Do not turn
    layer.visible off, which would hide labels too. Do not change the shared
    vertex .lyr or its marker; transparency applies ONLY to this overlay.
    """
    if not layer.supports("TRANSPARENCY"):
        raise RuntimeError(u"Δεν υποστηρίζεται απόκρυψη των σημείων μηκών.")
    layer.transparency = 100
    if layer.transparency != 100:
        raise RuntimeError(u"Δεν ήταν δυνατή η απόκρυψη των σημείων μηκών.")
    if not layer.supports("LABELCLASSES") or not layer.supports("SHOWLABELS"):
        raise RuntimeError(u"Δεν υποστηρίζονται ετικέτες στο layer μηκών.")
    classes = layer.labelClasses
    if not classes:
        raise RuntimeError(u"Δεν βρέθηκε η εμφάνιση ετικετών για τα μήκη.")
    for label_class in classes:
        label_class.expression = "[POINT_NAME]"
        label_class.showClassLabels = True
    layer.showLabels = True
    layer.visible = bool(visible)


def _layer_lock_free(layer):
    try:
        return bool(arcpy.TestSchemaLock(layer.dataSource))
    except:
        return False


def _layer_is_visible(layer, default=True):
    if layer is None:
        return default
    try:
        return bool(layer.visible)
    except:
        return default


def _build_label_overlay(mxd, df, source_layer, oid, spatial_ref, basename,
                         prefix, label_rows, extra_fields, old_layer, visible):
    """Create one hidden-marker label overlay and replace old_layer with it.

    label_rows: (POINT_NO, (x, y), label_text, extra_values_tuple).
    extra_fields: [(field_name, field_type), ...] matching extra_values.
    A fresh isolated folder is used every time (never the edit workspace).
    The old overlay is removed only after the new one is in the map.
    """
    if not os.path.isdir(COPYXY_VERTICES_TEMP_DIR):
        os.makedirs(COPYXY_VERTICES_TEMP_DIR)
    workspace = tempfile.mkdtemp(prefix=basename + "_", dir=COPYXY_VERTICES_TEMP_DIR)
    shapefile = os.path.join(workspace, basename + ".shp")
    normalized = unicode(shapefile).lower().replace("/", "\\")
    old_setting = None
    try:
        old_setting = arcpy.env.addOutputsToMap
    except:
        pass

    added_layer = None
    pending_layer = None
    try:
        arcpy.env.addOutputsToMap = False
        arcpy.CreateFeatureclass_management(
            workspace, basename + ".shp", "POINT", "", "DISABLED", "DISABLED", spatial_ref
        )
        arcpy.AddField_management(shapefile, "POINT_NO", "LONG")
        arcpy.AddField_management(shapefile, "POINT_NAME", "TEXT", "", "", 40)
        for field_name, field_type in extra_fields:
            arcpy.AddField_management(shapefile, field_name, field_type)
        fields = ["SHAPE@XY", "POINT_NO", "POINT_NAME"] + [f[0] for f in extra_fields]
        cursor = arcpy.da.InsertCursor(shapefile, fields)
        try:
            for index, xy, label, extra in label_rows:
                cursor.insertRow([xy, index, label] + list(extra))
        finally:
            del cursor

        if not os.path.isfile(COPYXY_VERTICES_TEMPLATE):
            raise RuntimeError(u"Λείπει το αρχείο εμφάνισης Copy XY Vertices.lyr.")
        pending_layer = arcpy.mapping.Layer(COPYXY_VERTICES_TEMPLATE)
        pending_layer.replaceDataSource(workspace, "SHAPEFILE_WORKSPACE", basename, True)
        if pending_layer.isBroken:
            raise RuntimeError(u"Δεν ήταν δυνατή η σύνδεση του layer ετικετών.")
        pending_layer.name = (prefix + u" - " +
                              unicode(source_layer.name) + u" - " + unicode(oid))
        # Configure BEFORE insertion to avoid even a transient visible marker.
        _configure_length_labels(pending_layer, visible)
        arcpy.mapping.AddLayer(df, pending_layer, "TOP")
        for candidate in arcpy.mapping.ListLayers(mxd, "", df):
            try:
                ds = unicode(candidate.dataSource).lower().replace("/", "\\")
            except:
                continue
            if ds == normalized:
                added_layer = candidate
                break
        if added_layer is None:
            raise RuntimeError(u"Το layer ετικετών δεν προστέθηκε στον χάρτη.")
        _configure_length_labels(added_layer, visible)
        if old_layer is not None:
            if not _remove_vertex_layer_and_data(df, old_layer):
                # Never leave two visible overlays for the same polygon.
                old_layer.visible = False

    except:
        # Remove only our new disposable layer/files, never the source or
        # earlier overlays. If a locked layer remains, never delete its data.
        retained = False
        for candidate in list(arcpy.mapping.ListLayers(mxd, "", df)):
            try:
                ds = unicode(candidate.dataSource).lower().replace("/", "\\")
            except:
                continue
            if ds != normalized:
                continue
            try:
                arcpy.mapping.RemoveLayer(df, candidate)
            except:
                retained = True
        if not retained:
            try:
                if arcpy.Exists(shapefile):
                    arcpy.Delete_management(shapefile)
            except:
                pass
        raise
    finally:
        if old_setting is not None:
            arcpy.env.addOutputsToMap = old_setting


def _length_label_rows(vertices):
    return [(index, xy, label, ()) for index, xy, label in _side_midpoint_labels(vertices)]


def _refresh_side_lengths():
    """Show/refresh side lengths AND measurements from the CURRENT geometry.

    Every press rebuilds the overlays (no hide step: the user unchecks a
    layer in the TOC). Each existing layer keeps its checked/unchecked state;
    a first-time side-length layer is visible. Source polygons are read-only.
    """
    source_layer, oid, geometry, desc = _find_single_selected_polygon()
    mxd = arcpy.mapping.MapDocument("CURRENT")
    df = mxd.activeDataFrame
    old_length = _matching_length_layer(mxd, df, source_layer, oid)
    old_measure = _matching_measure_layer(mxd, df, source_layer, oid)

    for old in (old_length, old_measure):
        # Refuse early if old data is locked, so we never leave duplicates.
        if old is not None and not _layer_lock_free(old):
            _message(
                u"Το layer μηκών ή μετρήσεων χρησιμοποιείται ήδη. "
                u"Ολοκληρώστε το editing σε αυτό το layer και ξαναδοκιμάστε.",
                u"Copy XY"
            )
            return

    vertices = _extract_vertices(geometry)
    spatial_ref = _ensure_metric_projected(desc)
    stored = _read_measure_pairs(old_measure) if old_measure is not None else []

    _build_label_overlay(
        mxd, df, source_layer, oid, spatial_ref,
        _length_temp_basename(source_layer, oid), COPYXY_SIDE_LAYER_PREFIX,
        _length_label_rows(vertices), [], old_length,
        _layer_is_visible(old_length, True)
    )

    if old_measure is not None:
        pairs = _resolve_measure_pairs(stored, vertices)
        if pairs:
            _build_label_overlay(
                mxd, df, source_layer, oid, spatial_ref,
                _measure_temp_basename(source_layer, oid), COPYXY_MEASURE_LAYER_PREFIX,
                _measure_label_rows(vertices, pairs), COPYXY_MEASURE_FIELDS,
                old_measure, _layer_is_visible(old_measure, True)
            )
        elif not _remove_vertex_layer_and_data(df, old_measure):
            old_measure.visible = False

    arcpy.RefreshTOC()
    arcpy.RefreshActiveView()
    # No success message: the lengths are visible on the map.


# ---------------------------------------------------------------------------
# Measurements between two vertices of the selected polygon.
# A measurement stores WHICH vertices it joins (0-based indices), the vertex
# count at that time and the last known positions. On refresh, if the count
# is unchanged the indices are used (so a moved vertex updates the value);
# if vertices were added/removed, each end is re-matched to the nearest
# vertex silently. Measurements live in their own layer, separate from the
# side lengths, so either can be unchecked.
# ---------------------------------------------------------------------------

COPYXY_MEASURE_LAYER_PREFIX = u"Copy XY - Μετρήσεις"
COPYXY_MEASURE_FIELDS = [
    ("V1", "LONG"), ("V2", "LONG"),
    ("X1", "DOUBLE"), ("Y1", "DOUBLE"),
    ("X2", "DOUBLE"), ("Y2", "DOUBLE"),
    ("NV", "LONG"),
]


def _measure_temp_basename(source_layer, oid):
    key = (_source_path(source_layer) + u"|" + unicode(oid)).encode("utf-8")
    return "copyxy_msr_" + hashlib.md5(key).hexdigest()[:12]


def _is_our_measure_layer(candidate):
    try:
        if not candidate.isFeatureLayer:
            return False
        ds = unicode(candidate.dataSource).lower().replace("/", "\\")
        root = unicode(COPYXY_VERTICES_TEMP_DIR).lower().replace("/", "\\")
        name = ds.rsplit("\\", 1)[-1]
        return (ds.startswith(root + "\\") and
                name.startswith("copyxy_msr_") and name.endswith(".shp"))
    except:
        return False


def _matching_measure_layer(mxd, df, source_layer, oid):
    expected = _measure_temp_basename(source_layer, oid).lower() + ".shp"
    for candidate in arcpy.mapping.ListLayers(mxd, "", df):
        if not _is_our_measure_layer(candidate):
            continue
        ds = unicode(candidate.dataSource).lower().replace("/", "\\")
        if ds.rsplit("\\", 1)[-1] == expected:
            return candidate
    return None


def _read_measure_pairs(layer):
    """Read stored measurements: [(v1, v2, (x1, y1), (x2, y2), nv), ...]."""
    names = [f[0] for f in COPYXY_MEASURE_FIELDS]
    result = []
    try:
        with arcpy.da.SearchCursor(layer.dataSource, names) as cursor:
            for row in cursor:
                result.append((
                    int(row[0]), int(row[1]),
                    (float(row[2]), float(row[3])),
                    (float(row[4]), float(row[5])),
                    int(row[6])
                ))
    except Exception:
        raise RuntimeError(
            u"Δεν ήταν δυνατή η ανάγνωση των υπαρχουσών μετρήσεων. "
            u"Δεν έγινε καμία αλλαγή."
        )
    return result


def _nearest_vertex(vertices, xy):
    best = None
    best_d2 = None
    for index, (vx, vy) in enumerate(vertices):
        d2 = (vx - xy[0]) * (vx - xy[0]) + (vy - xy[1]) * (vy - xy[1])
        if best_d2 is None or d2 < best_d2:
            best, best_d2 = index, d2
    return best, (best_d2 ** 0.5 if best_d2 is not None else None)


def _resolve_measure_pairs(stored, vertices):
    """Map stored measurements onto the current vertices (silently)."""
    count = len(vertices)
    result = []
    seen = set()
    for v1, v2, p1, p2, nv in stored:
        if nv == count and 0 <= v1 < count and 0 <= v2 < count:
            a, b = v1, v2
        else:
            a = _nearest_vertex(vertices, p1)[0]
            b = _nearest_vertex(vertices, p2)[0]
        if a is None or b is None or a == b:
            continue
        key = (min(a, b), max(a, b))
        if key in seen:
            continue
        seen.add(key)
        result.append(key)
    return result


def _add_measure_pair(pairs, a, b):
    """Add the pair (unordered). Measuring an existing pair keeps it."""
    key = (min(a, b), max(a, b))
    if key in pairs:
        return list(pairs)
    return list(pairs) + [key]


def _remove_measure_pair(pairs, a, b):
    key = (min(a, b), max(a, b))
    return [p for p in pairs if p != key]


def _measure_label_rows(vertices, pairs):
    count = len(vertices)
    rows = []
    for number, (a, b) in enumerate(pairs, 1):
        x1, y1 = vertices[a]
        x2, y2 = vertices[b]
        length = ((x2 - x1) * (x2 - x1) + (y2 - y1) * (y2 - y1)) ** 0.5
        text = u"[" + ("%.2f" % length).replace(".", ",") + u"]"
        center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
        rows.append((number, center, text, (a, b, x1, y1, x2, y2, count)))
    return rows


def _add_or_remove_measurement(source_layer, oid, geometry, desc, a, b, remove=False):
    mxd = arcpy.mapping.MapDocument("CURRENT")
    df = mxd.activeDataFrame
    old_measure = _matching_measure_layer(mxd, df, source_layer, oid)
    if remove and old_measure is None:
        return
    if old_measure is not None and not _layer_lock_free(old_measure):
        _message(
            u"Το layer μετρήσεων χρησιμοποιείται ήδη. Ολοκληρώστε το "
            u"editing σε αυτό το layer και ξαναδοκιμάστε.",
            u"Copy XY"
        )
        return

    vertices = _extract_vertices(geometry)
    spatial_ref = _ensure_metric_projected(desc)
    stored = _read_measure_pairs(old_measure) if old_measure is not None else []
    current = _resolve_measure_pairs(stored, vertices)
    if remove:
        pairs = _remove_measure_pair(current, a, b)
    else:
        pairs = _add_measure_pair(current, a, b)

    if pairs:
        # Measuring is explicit, so the measurement layer is shown.
        _build_label_overlay(
            mxd, df, source_layer, oid, spatial_ref,
            _measure_temp_basename(source_layer, oid), COPYXY_MEASURE_LAYER_PREFIX,
            _measure_label_rows(vertices, pairs), COPYXY_MEASURE_FIELDS,
            old_measure, True
        )
    elif old_measure is not None:
        if not _remove_vertex_layer_and_data(df, old_measure):
            old_measure.visible = False

    arcpy.RefreshTOC()
    arcpy.RefreshActiveView()


class MeasureTool(object):
    """Map tool: click two vertices of the selected polygon to measure.

    Every click snaps to the NEAREST vertex of the selected polygon, with no
    distance limit (only that polygon's vertices are candidates). Measuring
    an existing pair keeps it and refreshes all values. Holding Shift on the
    second click removes that pair. Silent on success.
    """

    def __init__(self):
        self.enabled = True
        self.checked = False
        self.cursor = 3  # crosshair
        self._first = None

    def deactivate(self):
        self._first = None

    def onMouseDownMap(self, x, y, button, shift):
        if button != 1:
            return
        try:
            self._handle_click(x, y, shift)
        except Exception as ex:
            self._first = None
            _message(unicode(ex), u"Copy XY")

    def _handle_click(self, x, y, shift=0):
        source_layer, oid, geometry, desc = _find_single_selected_polygon()
        _ensure_metric_projected(desc)
        vertices = _extract_vertices(geometry)
        index = _nearest_vertex(vertices, (x, y))[0]
        if index is None:
            self._first = None
            return
        key = (_source_path(source_layer), oid)
        if self._first is None or self._first[0] != key:
            self._first = (key, index)
            return
        first_index = self._first[1]
        self._first = None
        if first_index == index:
            return
        try:
            remove = bool(int(shift) & 1)  # Shift held on the second click
        except:
            remove = False
        _add_or_remove_measurement(source_layer, oid, geometry, desc,
                                   first_index, index, remove)


class SideLengthsButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        try:
            _refresh_side_lengths()
        except Exception as ex:
            _message(unicode(ex), u"Copy XY")


# ---------------------------------------------------------------------------
# Pick point: click anywhere on the map and copy its X/Y to the clipboard.
# Read-only. The coordinates are those of the ACTIVE data frame.
# ---------------------------------------------------------------------------

def _pick_point_text(x, y, spatial_ref):
    """Return 'X<TAB>Y' text for a clicked map point.

    Projected systems use the same Greek format as the rest of the add-in
    (2 decimals, decimal comma). Geographic systems (degrees) use a decimal
    point and 6 decimals so the values stay usable in other applications.
    """
    if spatial_ref is None:
        raise ValueError(u"Δεν βρέθηκε σύστημα αναφοράς στο data frame.")

    ref_type = unicode(getattr(spatial_ref, "type", u"Unknown")).lower()
    if ref_type == "projected":
        return u"{0}\t{1}".format(_fmt_coord(x), _fmt_coord(y))
    if ref_type == "geographic":
        return u"{0}\t{1}".format(("%.6f" % x), ("%.6f" % y))
    raise ValueError(
        u"Το data frame δεν έχει ορισμένο σύστημα συντεταγμένων.\n\n"
        u"Ορίστε σύστημα αναφοράς στο data frame (View > Data Frame Properties)."
    )


class PickPointTool(object):
    """Map tool: left click copies the X/Y of the clicked point."""

    def __init__(self):
        self.enabled = True
        self.checked = False
        self.cursor = 3  # crosshair

    def onMouseDownMap(self, x, y, button, shift):
        if button != 1:
            return
        try:
            mxd = arcpy.mapping.MapDocument("CURRENT")
            df = mxd.activeDataFrame
            _set_clipboard_unicode(
                _pick_point_text(x, y, df.spatialReference)
            )
        except Exception as ex:
            _message(unicode(ex), u"Copy XY")



class CopyAllButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        try:
            layer, oid, geometry, desc = _find_single_selected_polygon()
            vertices = _extract_vertices(geometry)
            names = _vertex_names_for_polygon(
                layer,
                oid,
                vertices
            )

            _set_clipboard_unicode(
                _build_all_text(
                    vertices,
                    names,
                    _include_distances
                )
            )

            _message(
                u"Η αντιγραφή ολοκληρώθηκε.",
                u"Copy XY"
            )


        except Exception as ex:
            _message(unicode(ex), u"Copy XY")




class HelpButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        _message(
            u"Πριν ξεκινήσετε, επιλέξτε ένα μόνο πολύγωνο με το Select Features.\n\n"
            u"Κορυφές: Δημιουργεί νέο layer με σημεία και αρίθμηση στις κορυφές.\n"
            u"Τα layers κορυφών των άλλων πολυγώνων διατηρούνται.\n"
            u"Στο ίδιο πολύγωνο ανανεώνει μόνο το δικό του layer,\n"
            u"διατηρώντας τις ονομασίες του όταν το πλήθος κορυφών είναι ίδιο.\n"
            u"Για άλλες ονομασίες, ανοίξτε τον Attribute Table αυτού του layer\n"
            u"και αλλάξτε το POINT_NAME με editing. Οι αντιγραφές XY και πίνακα\n"
            u"χρησιμοποιούν τις ονομασίες του POINT_NAME.\n\n"
            u"Αντιγραφή XY: Αντιγράφει τις ονομασίες και τα X/Y ως κείμενο στο Clipboard.\n"
            u"Επικολλήστε τα με Ctrl+V, π.χ. σε Word ή Excel.\n\n"
            u"Πίνακας: Αντιγράφει πίνακα συντεταγμένων με περιγράμματα.\n"
            u"Περάστε στο Layout View και πατήστε Ctrl+V για επικόλληση.\n\n"
            u"Χωρίς απόσταση / Με απόσταση: Επιλέγει αν οι δύο αντιγραφές θα περιλαμβάνουν και τις πλευρές\n"
            u"με τα μήκη τους. Η τελευταία πλευρά κλείνει στην πρώτη κορυφή.\n\n"
            u"Μήκη πλευρών: Εμφανίζει μόνο τις τιμές των μηκών πάνω στο πολύγωνο.\n"
            u"Πατήστε ξανά για ενημέρωση των μηκών μετά από αλλαγές στο πολύγωνο.\n"
            u"Για απόκρυψη, ξετσεκάρετε το layer στο Table of Contents.\n"
            u"Η επιλογή είναι ανεξάρτητη από τις αποστάσεις στις αντιγραφές.\n\n"
            u"Απόσταση: Ενεργοποιεί εργαλείο. Κάντε κλικ κοντά σε δύο κορυφές του\n"
            u"επιλεγμένου πολυγώνου (πιάνει πάντα την κοντινότερη κορυφή): η απόσταση\n"
            u"εμφανίζεται σε αγκύλες, π.χ. [60,00], στο layer «Μετρήσεις».\n"
            u"Για διαγραφή μιας μέτρησης: κρατήστε Shift στο δεύτερο κλικ.\n"
            u"Για διαγραφή όλων: Remove το layer «Μετρήσεις».\n"
            u"Το «Μήκη πλευρών» ενημερώνει και τις μετρήσεις μετά από αλλαγές.\n\n"
            u"Σημείο XY: Ενεργοποιεί εργαλείο. Κάντε αριστερό κλικ οπουδήποτε στον\n"
            u"χάρτη και οι συντεταγμένες X και Y του σημείου αντιγράφονται στο\n"
            u"Clipboard (σύστημα του ενεργού data frame). Δεν εμφανίζεται μήνυμα.\n\n"
            u"Πληροφορίες: Εμφανίζει layer, OID, πλήθος κορυφών, εμβαδόν σε m²\n"
            u"και περίμετρο σε m για το επιλεγμένο πολύγωνο.\n\n"
            u"Copy XY 1.12.1\n"
            u"D.T. — 2026",
            u"Copy XY - Βοήθεια"
        )


class InfoButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        try:
            layer, oid, geometry, desc = _find_single_selected_polygon()

            # Info does NOT enumerate the polygon's vertices in v0.6.4.
            # pointCount, area and length are read directly from the geometry.
            # This keeps Info lighter, especially for polygons with many points.
            try:
                vertex_count = geometry.pointCount
            except:
                vertex_count = 0

            # This tool is intended for the projected metric GIS layers used here
            # (e.g. EGSA87 / Greek Grid). Show clean metric units in the Info box.
            length_unit = u"m"
            area_unit = u"m²"

            message = (
                u"Layer: {0}\n"
                u"OID: {1}\n"
                u"Κορυφές: {2}\n\n"
                u"Εμβαδόν: {3} {4}\n"
                u"Περίμετρος: {5} {6}"
            ).format(
                layer.name,
                oid,
                vertex_count,
                _fmt_greek_number(abs(geometry.area), 2),
                area_unit,
                _fmt_greek_number(geometry.length, 2),
                length_unit
            )

            _message(
                message,
                u"Copy XY - Πληροφορίες"
            )

        except Exception as ex:
            _message(unicode(ex), u"Copy XY")



class CopyTableButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        try:
            _copy_table(_include_distances)
        except Exception as ex:
            _message(unicode(ex), u"Copy XY")


class DistancesComboBox(object):
    def __init__(self):
        global _include_distances

        self.items = [
            u"Χωρίς απόσταση",
            u"Με απόσταση"
        ]

        # ArcMap 10.1 may render a non-editable Python Add-In ComboBox blank.
        # Keep it technically editable so the current state is always visible,
        # while accepting only the two supported values.
        self.editable = True
        self.enabled = True
        self.dropdownWidth = "WWWWWWWWWWWW"
        self.width = "WWWWWWWWWW"

        self.value = (
            u"Με απόσταση"
            if _include_distances
            else u"Χωρίς απόσταση"
        )

    def _sync_value(self):
        self.value = (
            u"Με απόσταση"
            if _include_distances
            else u"Χωρίς απόσταση"
        )

    def onSelChange(self, selection):
        global _include_distances

        _include_distances = (
            unicode(selection) == u"Με απόσταση"
        )
        self._sync_value()

    def onEditChange(self, text):
        # No action while typing.
        pass

    def onFocus(self, focused):
        if focused:
            self._sync_value()

    def onEnter(self):
        global _include_distances

        typed = unicode(self.value).strip()

        if typed == u"Με απόσταση":
            _include_distances = True
        elif typed == u"Χωρίς απόσταση":
            _include_distances = False
        else:
            self._sync_value()

    def refresh(self):
        pass



class ShowVerticesButton(object):
    def __init__(self):
        self.enabled = True
        self.checked = False

    def onClick(self):
        try:
            _show_numbered_vertices()
        except Exception as ex:
            _message(unicode(ex), u"Copy XY")

