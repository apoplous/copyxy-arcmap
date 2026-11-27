# -*- coding: utf-8 -*-
"""Package the project as .esriaddin with Python 2.7 or Python 3; no ArcGIS required.

The version is read from config.xml so the file name never drifts from it.
Output goes to dist/ (ignored by git).
"""
import os
import re
import zipfile


def read_version(root):
    with open(os.path.join(root, 'config.xml'), 'rb') as handle:
        text = handle.read().decode('utf-8')
    match = re.search(r'<Version>\s*([^<\s]+)\s*</Version>', text)
    if not match:
        raise RuntimeError('No <Version> found in config.xml')
    return match.group(1)


def build():
    root = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(root, 'dist')
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    output = os.path.join(out_dir, 'CopyXY_v%s_GR.esriaddin' % read_version(root))
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('config.xml', 'README.txt'):
            archive.write(os.path.join(root, name), name)
        for folder in ('Install', 'Images'):
            for directory, dirs, files in os.walk(os.path.join(root, folder)):
                dirs.sort()
                for name in sorted(files):
                    if name.endswith(('.pyc', '.pyo')):
                        continue
                    path = os.path.join(directory, name)
                    relative = os.path.relpath(path, root).replace(os.sep, '/')
                    archive.write(path, relative)
    return output


if __name__ == '__main__':
    print(build())
