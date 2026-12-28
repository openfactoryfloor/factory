"""The made-up GitHub's error answers: the factory's own quiet HTTP error (factory.review_gate.HTTPError), which is
an `urllib.error.HTTPError` in every way callers use but holds nothing open, and refuses a read once it is closed,
as urllib's does (tests/test_00_resources.py says why nothing may be left for the garbage collector)."""
from factory.review_gate import HTTPError  # noqa: F401
