"""Exit 0 if this interpreter can run VOX-1 (Python 3.10+ with omnivoice 0.2+).

Used by find_python.bat to pick a working interpreter."""
import sys

try:
    from importlib.metadata import version

    ov = tuple(int(x) for x in version("omnivoice").split(".")[:2])
except Exception:
    sys.exit(1)
sys.exit(0 if sys.version_info >= (3, 10) and ov >= (0, 2) else 1)
