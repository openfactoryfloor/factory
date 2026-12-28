"""The factory's paragraph for a project's coding agents (docs/SETUP.md, step 7; docs/T3_CODE.md): what to do after
opening a pull request. Its one source is starter/AGENTS.md, between BEGIN and END, markers included. The hosted
service's setup writes it into a project's AGENTS.md from the factory version it pins; a person setting up by hand
pastes the same block.

    from factory import agent_notes
    agent_notes.block()                     # the block, markers included, exactly as starter/AGENTS.md has it
    agent_notes.written_into(text)          # a file's text with the block in it: put in once, or replaced in place

The markers never change: they are how the block is found again, so that it is replaced and never written twice.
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
    """`existing` (a file's text, perhaps empty) with the block in it. Where the markers are there once each, in order,
    what lies between them, markers included, is replaced by the block; where neither is there, the block is added
    at the end, after a blank line. Anything else (one marker without the other, either twice, END before BEGIN)
    raises ValueError: the file is left for a person, never given a second block."""
    new = block(path)
    starts, ends = existing.count(BEGIN), existing.count(END)
    if starts == 0 and ends == 0:
        body = existing.rstrip("\n")
        return (body + "\n\n" if body else "") + new + "\n"
    start, end = existing.find(BEGIN), existing.find(END)
    if starts != 1 or ends != 1 or start > end:
        raise ValueError("the file's Open Factory Floor block is not one pair of markers in order: a person must put it right")
    return existing[:start] + new + existing[end + len(END):]
