"""Open Factory Floor: run a repository as a software factory. See README.md and spec/."""
import pathlib as _pathlib

VERSION_FILE = _pathlib.Path(__file__).resolve().parent / "version.txt"


def version(path: _pathlib.Path = VERSION_FILE) -> str:
    """The release this copy is. No change sets it: the release's tag (v1.2.3) is the number, and building the image writes
    it beside this file (hosting/aws_floor.py, `image`). A copy no release was built from, such as a checkout, is `dev`."""
    try:
        return path.read_text(encoding="utf-8").strip() or "dev"
    except (OSError, ValueError):
        return "dev"


__version__ = version()
