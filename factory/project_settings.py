"""Changing a project's settings from the page (docs/APP.md, "Project settings"): who merges, how many changes the builder
makes at once, and the builder's own check.

The settings are lines of the factory file on a branch people are kept from pushing to, so a save is ONE OPEN CHANGE that
touches that file alone, made with the person's own GitHub access and in their name, reviewed and merged like any other.
Nothing here merges anything, and nothing here is a new rule: the factory file is always high risk (risk.py), and who
merges it is what the project's own `merge_by_itself` says now (docs/MERGING.md).

    read(gh)              what the file says now, and what an open change of ours would make it
    save(gh, want, was)   open that change, or add to the one already open

ONLY THE VALUES ASKED FOR ARE TOUCHED. Each is replaced where it stands in the text; comments, order and every other line
stay. The result is read again and must be the same file with those values alone different, or nothing is sent.

NOTHING IS OVERWRITTEN UNSEEN. `was` is what the page showed: where the file says something else by now, nothing is sent
(Moved). An open change is added to only while it is exactly this page's own edit: with anybody's other edits on it,
nothing is sent.
"""
from __future__ import annotations

import base64
import copy
import json
import re
import urllib.request

import yaml

from . import config, decide, hoppers, release_gate

BRANCH = "open-factory-floor/settings-"       # and the first characters of its first commit: a new branch for each change
TITLE = "Change project settings"
BODY = ("Changed on Open Factory Floor's Project settings page, by the person who opened this. It changes values in the factory file and nothing else: "
        "the diff is the whole of it.")
WHERE = {"merge_by_itself": ("merge_by_itself",), "at_once": ("builder", "at_once"), "check": ("builder", "check", "run")}      # all that can be changed here
PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ./_=&|-]*")
OPEN_READ = 300                  # open changes looked through for ours
UNREAD = "GitHub could not be read just now, so nothing was saved. Try again in a moment."
UNUSABLE = "The project's settings on GitHub cannot be read as they stand, so nothing was saved. They have to be put right there first."
MIXED = "The settings change already open, #{}, has other edits on it. Merge or reject it first, then change this."
UNSURE = "GitHub did not say whether this was saved. Look under Changes before trying again."


class Moved(decide.Refused):
    """The file says something else than the page showed."""


def values(cfg: dict) -> dict:
    """What the file says of each, as the page shows it. `check` is None where the builder has none of its own, `at_once` where there is no builder."""
    raw = cfg.get("raw") or {}
    try:
        builder = (hoppers.settings(cfg) or {}).get("builder") if isinstance(raw.get("builder"), dict) else None
    except hoppers.HopperError:
        builder = None
    return {"merge_by_itself": config.merge_by_itself(cfg), "at_once": builder["at_once"] if builder else None, "check": ((builder or {}).get("check") or {}).get("run")}


def _node(root, path):
    """(the key's node, its value's node, the mapping it is in) at `path`, each None from where the file does not go that far."""
    key = value = None
    inside = root
    for name in path:
        if not isinstance(inside, yaml.MappingNode):
            return None, None, None
        key, value = next(((k, v) for k, v in inside.value if getattr(k, "value", None) == name), (None, None))
        if key is None:
            return None, None, inside
        inside, within = value, inside
    return key, value, within


def _written(value) -> str:
    return str(value) if isinstance(value, int) or PLAIN.fullmatch(value) and yaml.safe_load(value) == value else json.dumps(value, ensure_ascii=False)


def _after(text: str, node, line: str) -> str:
    """`line` put on a line of its own under the one `node` ends on."""
    nl = "\r\n" if "\r\n" in text else "\n"
    at = text.find("\n", node.end_mark.index) + 1
    return text[:at] + line + nl + text[at:] if at else text + nl + line + nl


def put(text: str, what: str, value) -> str:
    """The file's text with this one value changed. decide.Refused where that cannot be done for sure."""
    path, before = WHERE[what], config.parse(text)
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        raise decide.Refused(UNUSABLE) from e
    key, node, inside = _node(root, path)
    if isinstance(node, yaml.ScalarNode) and node.style not in ("|", ">") and node.start_mark.line == node.end_mark.line and node.start_mark.index < node.end_mark.index:
        made = text[:node.start_mark.index] + _written(value) + text[node.end_mark.index:]
    elif key is None and what == "merge_by_itself" and inside is root and not root.flow_style:
        last = next((v for name in ("branch", "spec") for k, v in root.value if k.value == name and isinstance(v, yaml.ScalarNode)), None)
        made = _after(text, last, f"merge_by_itself: {value}") if last is not None else ""
    elif key is None and what == "at_once" and isinstance(inside, yaml.MappingNode) and inside is not root and not inside.flow_style:
        made = _after(text, _node(root, ("builder",))[0], " " * inside.start_mark.column + f"at_once: {value}")
    else:
        made = ""
    want = copy.deepcopy(before["raw"])
    spot = want
    for name in path[:-1]:
        spot = spot[name] if isinstance(spot, dict) and isinstance(spot.get(name), dict) else {}
    spot[path[-1]] = value
    try:
        after = config.parse(made) if made else None
        hoppers.settings(after or {})
    except (config.ConfigError, hoppers.HopperError):
        after = None
    if after is None or after["raw"] != want:             # (an alias shared with another line, a shape this does not know)
        raise decide.Refused("This setting is written in a way this page cannot change for sure, so nothing was saved.")
    return made


def checked(want: dict) -> dict:
    """What was asked for, held to what each setting may be."""
    if not isinstance(want, dict) or not want or set(want) - set(WHERE):
        raise decide.Refused("Which setting is not known.")
    if "merge_by_itself" in want and want["merge_by_itself"] not in config.MERGE_BY_ITSELF:
        raise decide.Refused("What may merge by itself is one of the three choices.")
    if "at_once" in want and not (type(want["at_once"]) is int and 1 <= want["at_once"] <= 10):
        raise decide.Refused("Changes at once is a whole number from 1 to 10.")
    if "check" in want:
        check = want["check"]
        if not isinstance(check, str) or not check.strip() or len(check) > 1000 or not check.isprintable():
            raise decide.Refused("The check is one command, on one line, of at most 1,000 characters.")
        want = {**want, "check": check.strip()}
    return want


def _sha(found) -> str:
    sha = found.get("sha") if isinstance(found, dict) else None
    if not isinstance(sha, str) or not release_gate.SHA.fullmatch(sha):
        raise ValueError("no commit")
    return sha


def _text(gh, sha: str) -> str:
    """The file at a commit, every byte as it is there."""
    found = gh.get(f"contents/{config.FILE}?ref={sha}")
    if not isinstance(found, dict) or found.get("type") != "file" or found.get("encoding") != "base64":
        raise ValueError("no file")
    return base64.b64decode(found["content"]).decode("utf-8")


def _open(gh, main: str) -> dict | None:
    """The settings change already open, or None: {"number", "branch", "head", "base" (where it left the main branch),
    "values" (what it changes)}; `values` is None where it is not exactly this page's own edit."""
    ours = [p for p in gh.pages(f"pulls?state=open&base={main}", OPEN_READ) if isinstance(p, dict)
            and str((p.get("head") or {}).get("ref") or "").startswith(BRANCH)
            and str(((p.get("head") or {}).get("repo") or {}).get("full_name") or "").lower() == gh.repo.lower()]
    if not ours:
        return None
    pr = min(ours, key=lambda p: p["number"])
    head = _sha(pr["head"])
    between = gh.get(f"compare/{main}...{head}")
    base = _sha(between.get("merge_base_commit"))
    found = {"number": pr["number"], "branch": pr["head"]["ref"], "head": head, "base": base, "values": None}
    if [f.get("filename") for f in between.get("files") or []] != [config.FILE]:
        return found
    try:
        was, now = _text(gh, base), _text(gh, head)
        old, new = values(config.parse(was)), values(config.parse(now))
        changed = {k: new[k] for k in WHERE if new[k] != old[k] and new[k] is not None}
        made = was
        for what, value in changed.items():
            made = put(made, what, value)
    except (config.ConfigError, decide.Refused, UnicodeDecodeError):
        return found
    return {**found, "values": changed} if changed and made == now else found


def read(gh) -> dict:
    """What the settings say now and what an open change would make them: {"values", "change": {"number", "values"} or None,
    "skips": the paths whose changes get no review, "merger": False where the project has no workflow that merges}."""
    main = gh.get("")["default_branch"]
    cfg = config.parse(_text(gh, _sha(gh.get(f"git/ref/heads/{main}").get("object"))))
    change = _open(gh, main)
    listed = gh.get("contents/.github/workflows")
    return {"values": values(cfg), "change": {"number": change["number"], "values": change["values"]} if change else None,
            "skips": list((cfg.get("review") or {}).get("skip_when_only") or []),
            "merger": any("merger" in str(f.get("name") or "") for f in listed if isinstance(f, dict)) if isinstance(listed, list) else True}


def save(gh, want, was, opener=urllib.request.urlopen) -> dict:
    """Save `want` ({setting: value}) as a change, as the person: a new one, or the one already open. `was`: what the page
    showed for each. Returns {"did", "change", "values": all that change would change, "by_itself": whether the project's
    setting, as it is now, has such a change merge by itself}."""
    want = checked(want)
    try:
        main = gh.get("")["default_branch"]
        tip = _sha(gh.get(f"git/ref/heads/{main}").get("object"))
        text = _text(gh, tip)
        try:
            cfg = config.parse(text)
            if hoppers.settings(cfg) is None and set(want) - {"merge_by_itself"}:
                raise decide.Refused("This project has no builder.")
        except (config.ConfigError, hoppers.HopperError) as e:
            raise decide.Refused(UNUSABLE) from e
        now = values(cfg)
        for what in want:
            if not isinstance(was, dict) or what not in was or was[what] != now[what]:
                raise Moved("This setting was changed by somebody else since the page read it, so nothing was saved. It is shown here as it is now: look again, then save.")
            if now[what] is None:
                raise decide.Refused("This is not set for this project's builder, so there is nothing here to change.")
        change = _open(gh, main)
        if change and change["values"] is None:
            raise decide.Refused(MIXED.format(change["number"]))
        tree = _sha(gh.get(f"git/commits/{tip}").get("tree"))
    except decide.Refused:
        raise
    except Exception as e:  # noqa: BLE001  nothing has been sent: said in words
        raise decide.Refused(UNREAD) from e
    held = change["values"] if change else {}
    all_ = {k: v for k, v in {**held, **want}.items() if v != now[k]}
    said = {"did": "settings", "values": all_, "by_itself": now["merge_by_itself"] == "everything"}
    if change and all_ == held:                           # (pressed twice: it is there already)
        return {**said, "change": change["number"]}
    if not all_:
        if not change:
            raise decide.Refused("That is what it says already.")
        decide.send(gh, f"pulls/{change['number']}", {"state": "closed"}, opener, method="PATCH")      # everything in it was taken back
        return {**said, "change": None, "closed": change["number"]}
    for what, value in all_.items():
        text = put(text, what, value)

    def sent(path: str, body: dict, method: str = "POST") -> dict:
        try:
            return json.loads(decide.send(gh, path, body, opener, method=method))
        except (decide.NotKnown, ValueError, TypeError) as e:
            raise decide.NotKnown(UNSURE) from e

    try:
        made = _sha(sent("git/trees", {"base_tree": tree, "tree": [{"path": config.FILE, "mode": "100644", "type": "blob", "content": text}]}))
        # Made on the main branch as it is now, whatever the open change was made on: its diff is always these values alone.
        commit = _sha(sent("git/commits", {"message": TITLE, "tree": made, "parents": [tip] if not change else [change["head"]] if change["base"] == tip else [change["head"], tip]}))
        if change:
            sent(f"git/refs/heads/{change['branch']}", {"sha": commit, "force": False}, "PATCH")
            return {**said, "change": change["number"]}
        branch = BRANCH + commit[:10]
        sent("git/refs", {"ref": f"refs/heads/{branch}", "sha": commit})
        number = sent("pulls", {"title": TITLE, "head": branch, "base": main, "body": BODY}).get("number")
        if type(number) is not int:
            raise ValueError("no number")
    except ValueError as e:
        raise decide.NotKnown(UNSURE) from e
    return {**said, "change": number}
