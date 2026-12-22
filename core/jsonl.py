import json
import os


def _private(path, flags):
    return os.open(path, flags, 0o600)


def append_row(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(row) + '\n').encode()
    with open(path, 'ab+', opener=_private) as f:
        if f.seek(0, os.SEEK_END):
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b'\n':
                line = b'\n' + line
        f.write(line)
