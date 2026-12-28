"""The factory's paragraph for a project's coding agents (docs/SETUP.md, step 7; docs/T3_CODE.md): what to do after
opening a pull request. Its one source is starter/AGENTS.md, between BEGIN and END, markers included. The hosted
service's setup writes it into a project's AGENTS.md from the factory version it pins; a person setting up by hand
pastes the same block.

    from factory import agent_notes
    agent_notes.block()                     # the block, markers included, exactly as starter/AGENTS.md has it
    agent_notes.written_into(text)          # a file's text with the block in it: put in once, or replaced in place

The markers never change: they are how the block is found again, so that it is replaced and never written twice.
What lies between them is written again each time: a project's own notes go outside them.
The standard library alone.
"""
from __future__ import annotations

import pathlib

BEGIN = "<!-- open-factory-floor:agents:begin -->"
END = "<!-- open-factory-floor:agents:end -->"
SOURCE = pathlib.Path(__file__).resolve().parent.parent / "starter" / "AGENTS.md"


def block(path: pathlib.Path = SOURCE) -> str:
    """The block, from BEGIN to END inclusive, as the file holds it (no newline after END)."""
    text = path.read_text(encoding="utf-8")
    start, end = text.find(BEGIN), text.find(END)
    if text.count(BEGIN) != 1 or text.count(END) != 1 or start > end:
        raise ValueError(f"{path.name} must hold exactly one block, {BEGIN} then {END}")
    return text[start:end + len(END)]


def written_into(existing: str, path: pathlib.Path = SOURCE) -> str:
    """`existing` (a file's text, perhaps empty) with the block in it, in the file's own line endings (a file with CRLF
    gets a CRLF block). A marker counts only as a whole line of its own. Where the markers are there once each, in
    order, those lines and what lies between them are replaced by the block; where neither is there, the block is
    added at the end, after a blank line. Anything else raises ValueError and leaves the file for a person: one marker
    without the other, either twice, END before BEGIN, or a marker anywhere other than on a line of its own (in a
    sentence or a code span, say), since the block cannot then be told apart from a person's words."""
    newline = "\r\n" if "\r\n" in existing else "\n"
    new = block(path).replace("\r\n", "\n").replace("\n", newline)
    lines = existing.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if existing.count(BEGIN) != len(begins) or existing.count(END) != len(ends):
        raise ValueError("an Open Factory Floor marker is in the file other than on a line of its own: a person must put it right")
    if not begins and not ends:
        body = existing.rstrip("\r\n")
        return (body + newline * 2 if body else "") + new + newline
    if len(begins) != 1 or len(ends) != 1 or begins[0] > ends[0]:
        raise ValueError("the file's Open Factory Floor block is not one pair of markers in order: a person must put it right")
    last = lines[ends[0]]
    return "".join(lines[:begins[0]]) + new + last[len(last.rstrip("\r\n")):] + "".join(lines[ends[0] + 1:])
