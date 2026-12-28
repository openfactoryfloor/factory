"""An HTTP error answer with nothing to clean up.

`urllib.error.HTTPError` wraps its body in a temporary-file closer, and from Python 3.14 one that is never closed
says so (a ResourceWarning) whenever the garbage collector comes to it, wherever that is: inside another test's
captured output, say. This one is an `urllib.error.HTTPError` in every way callers use (its type, `code`, `reason`,
`headers`, `read()`, and how it prints), but it holds its body in memory, so it is never left open. The tests'
made-up GitHub answers with it (tests/test_00_resources.py says why)."""
from __future__ import annotations

import io
import urllib.error


class HTTPError(urllib.error.HTTPError):
    def __init__(self, url, code, msg, hdrs, fp=None):        # noqa: D107  (the same arguments as urllib's)
        body = b""
        if fp is not None:
            try:
                body = fp.read() or b""
            finally:
                try:
                    fp.close()
                except Exception:                              # noqa: BLE001
                    pass
        # urllib.error.HTTPError's own __init__ is not called: it is what makes the temporary-file closer.
        self.code, self.msg, self.hdrs, self.url, self.filename = code, msg, hdrs, url, url
        self._body, self.fp = body, None
        self.args = (msg,)

    def read(self, amt: int | None = None) -> bytes:
        if amt is None or amt < 0:
            out, self._body = self._body, b""
            return out
        out, self._body = self._body[:amt], self._body[amt:]
        return out

    def close(self) -> None:                                    # nothing is held open
        pass

    def __getattr__(self, name):                                # (urllib's wrapper would hand this to the file it wraps)
        raise AttributeError(name)

    def info(self):
        return self.hdrs

    def getcode(self):
        return self.code

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def quiet(e: urllib.error.HTTPError) -> HTTPError:
    """The same answer as `e`, its body read and `e` closed."""
    try:
        return HTTPError(e.url, e.code, e.msg, e.hdrs, io.BytesIO(e.read() or b""))
    finally:
        e.close()
