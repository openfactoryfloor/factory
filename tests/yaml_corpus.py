"""Factory files with merge keys (`<<`) in every shape that matters, and how PyYAML 6.0.3 reads each: the reading
factory/config.py's read_yaml must give whichever release is installed (tests/test_yaml_reading.py checks it).

6.0.4 changed which value wins in some of these, and its answer depends on how long the key is, so every shape is
made with keys of each length from 1 to 20. The readings are kept, as a digest of each, in
tests/fixtures/yaml_6.0.3.json, made by running this file with PyYAML 6.0.3 installed:

    .venv/bin/python tests/yaml_corpus.py          # refuses with any other release

A reading keeps the order of keys as well as the values (a mapping is written as its pairs, in order), and an
error is its kind and first line."""
import hashlib
import itertools
import json
import pathlib
import sys

FIXTURE = pathlib.Path(__file__).resolve().parent / "fixtures" / "yaml_6.0.3.json"
LENGTHS = range(1, 21)

# What `<<` is given. Each line is one `<<` key; most shapes have one, some two or three (the later one wins in 6.0.3).
MERGES = [
    ["*A"], ["*B2"], ["*C"],
    ["[*A, *B]"], ["[*B, *A]"], ["[*A, *B, *C]"], ["[*C, *B, *A]"], ["[*B, *C, *A]"], ["[*A, *A]"],
    ["[*B2, *C]"], ["[*C, *B2]"], ["[*A, *B2]"], ["[*B3]"], ["[*B3, *A]"],
    ["{K0: 4, K2: 4}"], ["[{K1: 6}, *A]"], ["[]"], ["{}"],
    ["*A", "*B"], ["*B", "*A"], ["*A", "[*B, *C]"], ["*B2", "*A"], ["*A", "*B", "*C"],
    ["*S"], ["[*A, *S]"], ["*L"], ["3"],                                         # errors in 6.0.3
]
# The mapping's own keys beside the merge: none, one before the `<<`, one after, or the same key before and after.
OWN = {"none": ([], []), "before": (["K1: 9"], []), "after": ([], ["K1: 9"]), "both": (["K1: 9"], ["K1: 8"])}
# The three merged mappings share keys, or do not.
SETS = {"overlap": (("K0", "K1"), ("K1", "K2"), ("K0", "K2")), "apart": (("K0",), ("K1",), ("K2",))}


def keys(length: int) -> list[str]:
    """Three keys of a length: one letter repeated, so that each length is its own case (CPython shares one-letter
    strings, and 6.0.4's answer turned on that)."""
    return ["p" * length, "q" * length, "r" * length]


def shape(length: int, sets: tuple, merges: list[str], own: tuple) -> str:
    names = keys(length)
    a, b, c = (", ".join(f"{k}: {n}" for k in s) for s, n in zip(sets, (1, 2, 3)))
    lines = [f"a: &A {{{a}}}", f"b: &B {{{b}}}", f"c: &C {{{c}}}", "b2: &B2", "  <<: *A", "  K0: 5",
             "b3: &B3", "  <<: [*B2, *C]", "  K2: 7", "s: &S plain", "l: &L [1, 2]", "t: &T"]
    before, after = own
    lines += [f"  {x}" for x in before] + [f"  <<: {m}" for m in merges] + [f"  {x}" for x in after]
    lines += ["u:", f"  - <<: {merges[0]}", "    K2: 0", "  - *T", "v:", "  <<: *T", "  K1: 10", "w: *T"]
    text = "\n".join(lines) + "\n"
    for i, name in enumerate(names):
        text = text.replace(f"K{i}", name)
    return text


EXTRA = {
    # The example that showed the difference: two templates that both say `level`. 6.0.3 reads `high`.
    "two templates": "high: &high {why: shared reason, level: high}\nlow: &low {why: other reason, level: low}\n"
                     "risk:\n  - area: billing\n    <<: [*high, *low]\n    paths: [api/billing/**]\n",
    "quoted << is a plain key": 'a: &A {x: 1}\nt:\n  "<<": *A\n  x: 2\n',
    "single-quoted << is a plain key": "a: &A {x: 1}\nt:\n  '<<': *A\n",
    "a tagged key is a merge": 'a: &A {x: 1, y: 1}\nt:\n  !!merge "<<": *A\n  y: 2\n',
    "an explicit << key": "a: &A {x: 1}\nt:\n  ? <<\n  : *A\n",
    "flow mapping": "t: {<<: [{x: 1}, {x: 2, y: 2}], y: 3}\n",
    "= as a key": "t:\n  =: 1\n  x: 2\n",
    "bare << as a value": "t: <<\n",
    "a merge of a merge of a merge": "a: &A {x: 1, y: 1, z: 1}\nb: &B {<<: *A, y: 2}\nc: &C {<<: *B, z: 3}\nt: {<<: *C, w: 4}\n",
    "a mapping merging itself": "t: &T {<<: *T, x: 1}\n",
    "merged twice through aliases": "a: &A {x: 1}\nb: &B {<<: *A, y: 2}\nt: [*B, {<<: *B}, {<<: [*B, *A], x: 3}]\n",
    "duplicate own keys": "t:\n  x: 1\n  y: 1\n  x: 2\n",
    "an alias to a mapping and to a list, no merge": "a: &A {x: 1, y: [1, 2]}\nl: &L [3, 4]\nt: {m: *A, s: *L, n: [*A, *L]}\n",
    "an anchor on a scalar": "a: &A one\nt: [*A, *A]\n",
    "<< inside a list item": "a: &A {x: 1}\nt:\n  - <<: *A\n    y: 2\n  - [{<<: *A}]\n",
    "a list merge with a non-mapping first": "a: &A {x: 1}\nt: {<<: [1, *A]}\n",
}


def cases():
    """(name, text) for every case, in a fixed order."""
    for length, (set_name, sets), merges, (own_name, own) in itertools.product(LENGTHS, SETS.items(), MERGES, OWN.items()):
        yield f"len {length}, {set_name}, << {' / '.join(merges)}, own {own_name}", shape(length, sets, merges, own)
    yield from EXTRA.items()


def _plain(value):
    if isinstance(value, dict):
        return {"map": [[_plain(k), _plain(v)] for k, v in value.items()]}
    if isinstance(value, list):
        return {"list": [_plain(v) for v in value]}
    return [type(value).__name__, repr(value)]


def reading(load, text: str) -> str:
    """What `load` makes of the text, as a string that keeps key order and types; an error as its kind and first line."""
    try:
        got = json.dumps(_plain(load(text)), separators=(",", ":"))
    except RecursionError:
        got = "error RecursionError"
    except Exception as e:  # noqa: BLE001
        got = f"error {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}"
    return got


def digest(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:20]


def corpus_digest() -> str:
    return digest("\n\0".join(f"{n}\0{t}" for n, t in cases()))


def main() -> int:
    import yaml
    if yaml.__version__ != "6.0.3":
        print(f"The readings are 6.0.3's; this is PyYAML {yaml.__version__}.", file=sys.stderr)
        return 2
    readings = {name: reading(yaml.safe_load, text) for name, text in cases()}
    FIXTURE.parent.mkdir(exist_ok=True)
    FIXTURE.write_text(json.dumps({
        "pyyaml": yaml.__version__, "made_by": "tests/yaml_corpus.py", "corpus": corpus_digest(), "count": len(readings),
        "extra": {n: readings[n] for n in EXTRA},
        "readings": {n: digest(r) for n, r in readings.items() if n not in EXTRA},
    }, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    errors = sum(r.startswith("error") for r in readings.values())
    print(f"{len(readings)} readings ({errors} of them errors) written to {FIXTURE.relative_to(FIXTURE.parents[2])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
