"""How the reader's kept answers (DOCS_DIR/.layout) lie on disk: gzipped since 2026-12-27, plain JSON before, and both
are read. Outside textextract.py on purpose: that file's hash is in the reader's version, and storage is not reading."""
import contextlib
import gzip
import json
import os
import threading
import zlib
from pathlib import Path

# textextract.py's hash after an edit that reads every PDF exactly as before -> the hash whose version it keeps, so
# prod's documents are not due again (tests/test_layouts_compressed.py fails until an edit is listed or accepted)
_READ_WITH = "ef83995f754163080c624d23319867faf1a6ad56d86d38291979bc934437acec"
SAME_READING = {
    "9acb15710a338f42cd0d3f0b55c9e0134b2479f27247c282adcbf3f6e6e54a2f": _READ_WITH,  # 2026-12-27: layouts kept by this file
}
LEVEL = 6


def read_json(path):
    """The kept answer at path (x.json), gzipped or not; OSError or ValueError when there is none or it is damaged."""
    try:
        return json.loads(gzip.decompress(_zipped(path).read_bytes()))
    except FileNotFoundError:
        return json.loads(path.read_text())
    except (EOFError, zlib.error) as exc:
        raise ValueError(str(exc)) from exc


def write_json(path, value):
    if _write(_zipped(path), gzip.compress(json.dumps(value).encode(), LEVEL, mtime=0)):
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def compress(go_on):
    """Gzip the layouts kept before, one at a time while go_on(). Each is read back before its original goes; one that
    fails stays as it was. {'done', 'left', 'saved_mb'}."""
    folder = os.environ.get("DOCS_DIR")
    plain = []
    if folder:
        with contextlib.suppress(FileNotFoundError):
            plain = [e.path for e in os.scandir(Path(folder) / ".layout") if e.name.endswith(".json")]
    done, saved = 0, 0
    for name in plain:
        if not go_on():
            break
        path = Path(name)
        try:
            body = path.read_bytes()
            small = gzip.compress(body, LEVEL, mtime=0)
            if gzip.decompress(small) != body or not _write(_zipped(path), small):
                continue
            path.unlink()
        except (OSError, EOFError, zlib.error):
            continue
        done, saved = done + 1, saved + len(body) - len(small)
    return {"done": done, "left": len(plain) - done, "saved_mb": round(saved / 1e6)}


def _zipped(path):
    return path.with_name(path.name + ".gz")


def _write(path, body):
    """To a side file, then renamed: a reader never sees half a file, and a failed write leaves the earlier one."""
    part = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.part")
    try:
        path.parent.mkdir(exist_ok=True)
        part.write_bytes(body)
        part.replace(path)
        return True
    except OSError:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        return False
