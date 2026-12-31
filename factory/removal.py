"""Which projects of each account have anything in the feed or a stored copy, so that taking them away does not rest on one message.

GitHub's delivery that the App was taken off an account is one message. GitHub does not send it again by itself, it may name
only some of the repositories, and the receiver may be cut off before it has deleted what it names. So the floor writes down,
before it keeps anything, that this account's project has something here. The receiver goes by that: one uninstall marks all an
account's projects as going, in one write, before it deletes any, and whatever is then left undone is done by a later run.

WHAT IS KEPT, in the feed's table (feed.py), for the accounts on the feed's list and no others:

    account/A    {"of": {number: project's name}, "going": [numbers], "after": number}: what GitHub's account A has here, which
                 of it is to be deleted, and where the looking had got to
    accounts     {"seen": {A: when all of it was last looked at}}

The names are the ones `fed/N` holds already. Both end by themselves, later than anything they speak of.

NOTHING IS DELETED HERE, and nothing here is ever shown or decided from. `Feed.look` writes it, and the receiver reads it
(github_events.Door), which does the deleting. An error of the store's is raised: whoever asked keeps nothing, or tries again.
"""

from __future__ import annotations

from . import store as stores
from .fields import DAYS

DAY = 86_400
MOST = 2_000                     # projects of one account: past these a project has no feed, and its copy its fourteen days
ACCOUNTS = 5_000
SOME = 50                        # projects one run looks at, or deletes
TRIES = 8
LASTS = (DAYS + 30) * DAY        # both are written again when less than this is left to them: a project's own things end DAYS after a look, which asks
ENDS = LASTS + 30 * DAY


def _number(value) -> bool:
    return type(value) is int and value > 0


def _read(value) -> tuple[dict, set, int]:
    """({number: name}, what is going, where the looking had got to). What is not of its form is not there."""
    value = value if isinstance(value, dict) else {}
    of, going, after = value.get("of"), value.get("going"), value.get("after")
    of = {int(n): name for n, name in of.items() if n.isdecimal() and n.isascii() and len(n) < 20 and isinstance(name, str)} if isinstance(of, dict) else {}
    return of, {n for n in going if _number(n)} & set(of) if isinstance(going, list) else set(), after if _number(after) else 0


def _accounts(value) -> dict:
    seen = value.get("seen") if isinstance(value, dict) else None
    return {int(a): at for a, at in seen.items() if a.isdecimal() and a.isascii() and len(a) < 20 and type(at) in (int, float)} if isinstance(seen, dict) else {}


def _seen(seen: dict) -> dict:
    return {"seen": {str(a): at for a, at in seen.items()}}


def _alter(store, name: str, how, now: float):
    """Change one item by compare-and-set: `how(its value)` gives (the new value, or None for no change; what to answer)."""
    for _ in range(TRIES):
        item = _get(store, name)
        value, answer = how(item.value if item else None)
        if value is None:
            return answer
        until = now + ENDS
        if (store.put(name, value, until=until) if item is False else store.put_new(name, value, until=until) if item is None else store.put_if(name, value, item.version, until=until)) is not None:
            return answer
    raise stores.Unreachable("The store was too busy to take a change.")


def _get(store, name: str):
    """The item, None when there is none, and False when what is there cannot be a value of ours."""
    try:
        return store.get(name)
    except stores.Unreachable as e:
        if not e.unusable:
            raise
        return False


def _all(of: dict, going: set, after: int) -> dict:
    return {"of": {str(n): name for n, name in sorted(of.items())}, "going": sorted(going), "after": after}


def account(number: int) -> str:
    return f"account/{number}"


def begin(store, owner: int, number: int, project: str, now: float) -> bool:
    """This project of this account is about to have something here. -> may it? Written before anything of it is."""
    item, known = _get(store, account(owner)), _get(store, "accounts")
    of, going, _ = _read(item.value if item else None)
    if of.get(number) == project.lower() and number not in going and owner in _accounts(known.value if known else None) and min(item.until or 0, known.until or 0) > now + LASTS:
        return True

    def one(value):
        of, going, after = _read(value)
        if number not in of and len(of) >= MOST:
            return None, False
        return _all({**of, number: project.lower()}, going - {number}, after), True

    def every(value):
        seen = _accounts(value)
        if owner not in seen and len(seen) >= ACCOUNTS:
            return None, False
        return _seen({owner: now, **seen}), True
    return _alter(store, "accounts", every, now) and _alter(store, account(owner), one, now)


def stands(store, owner: int, number: int) -> bool:
    """Is this project written down here, and not going?"""
    item = _get(store, account(owner))
    of, going, _ = _read(item.value if item else None)
    return number in of and number not in going


def _soon(store, owner: int, now: float) -> None:
    """Have the next run look at this account first."""
    def how(value):
        seen = _accounts(value)
        return (_seen({**seen, owner: 0}), None) if seen.get(owner) else (None, None)
    _alter(store, "accounts", how, now)


def take(store, owner: int, numbers, now: float) -> list:
    """These were taken away (None: everything of the account's). -> which of them have anything here: marked as going, all in one write."""
    def how(value):
        of, going, after = _read(value)
        more = set(of) if numbers is None else set(of) & set(numbers)
        return (_all(of, going | more, after) if more - going else None), sorted(more)
    found = _alter(store, account(owner), how, now)
    if found:
        _soon(store, owner, now)
    return found


def gone(store, owner: int, numbers, now: float) -> None:
    """Nothing of these is left. One that somebody has looked at meanwhile (`begin`) is no longer going, and stays written down."""
    def how(value):
        of, going, after = _read(value)
        done = going & set(numbers)
        return (_all({n: name for n, name in of.items() if n not in done}, going - done, after) if done else None), None
    _alter(store, account(owner), how, now)


def due(store, served, accounts, now: float) -> tuple[int, list] | None:
    """One run's worth of what is to be deleted: (the account, the numbers); None for nothing. It looks at one account, the one longest
    not looked at, and at SOME of its projects, and goes on from there the next time: all of every account is looked at once a day.

    A project goes when it was marked as going and that was not finished, or when the floor serves it no longer: `served(name,
    number)` is False, and it raises when that cannot be told. `accounts`: the feed's list; everything of one that has left it
    goes (None: the feed is off, and the list says nothing)."""
    item = _get(store, "accounts")
    seen = _accounts(item.value if item else None)
    if not seen:
        return None
    owner = min(seen, key=lambda a: (seen[a], a))
    if 0 <= now - seen[owner] < DAY:
        return None
    if accounts is not None and owner not in accounts:
        take(store, owner, None, now)
    item = _get(store, account(owner))
    of, going, after = _read(item.value if item else None)
    if not going:
        some = sorted(n for n in of if n > after)[:SOME]
        going = set(take(store, owner, [n for n in some if served(of[n], n) is False], now)) if some else set()
        rest = some and some[-1] < max(of)

        def on(value):
            now_of, now_going, _ = _read(value)
            return _all(now_of, now_going, some[-1] if rest else 0), None
        if some and (rest or after):
            _alter(store, account(owner), on, now)
        if not rest and not going:
            _alter(store, "accounts", lambda value: (_seen({**_accounts(value), owner: now}), None), now)
    return (owner, sorted(going)[:SOME]) if going else None
