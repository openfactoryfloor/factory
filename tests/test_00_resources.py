"""NOTHING IS LEFT OPEN. From Python 3.14 an object that holds something to close (an HTTP error's body, a file, a
socket) and is never closed says so when the garbage collector comes to it: a ResourceWarning, written wherever the
run then is, even inside another test's captured output, where it once made a test on main fail. This module, whose
name comes before every other test module's but the offline guard's, puts a watch in place for the whole run:
every ResourceWarning, shown or raised inside a clean-up (as `-W error::ResourceWarning` makes it), is written down
with the test it happened in; and the last module (tests/test_zz_resources.py) fails if there was any.

The tests run with the warning as an error (`python3 -W error::ResourceWarning -m unittest discover -s tests`, in
.github/workflows/tests.yml and the README), so one raised outside a clean-up fails its test at once. Made-up
GitHub answers use tests/made_up_http.py's HTTPError, which holds nothing open; the factory's own client closes
an answer it does not pass on (factory/kept.py)."""
import sys
import warnings

import test_00_offline as offline

LEFT_OPEN = []                   # (what was said, the test it happened in, or None)
_shown, _unraisable = warnings.showwarning, sys.unraisablehook


def _note(what: str) -> None:
    LEFT_OPEN.append((what[:300], offline._now[0]))


def _showwarning(message, category, filename, lineno, file=None, line=None):
    if issubclass(category, ResourceWarning):
        _note(f"{filename}:{lineno}: {message}")
    return _shown(message, category, filename, lineno, file, line)


def _unraisablehook(unraisable):
    if isinstance(unraisable.exc_value, ResourceWarning):
        _note(f"{unraisable.exc_value}")
    return _unraisable(unraisable)


warnings.showwarning = _showwarning
sys.unraisablehook = _unraisablehook
