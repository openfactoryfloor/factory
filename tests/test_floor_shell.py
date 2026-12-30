"""The floor's menu down the left and its one working area (from 0.137.0).

What it promises:
- six sections, each with its own address (#OWNER/REPO/SECTION), the back button working, and only known sections accepted;
- what the pop-up windows did is still reachable from a section, through the same functions and so the same checks:
  Request is the Requests section (showAsk), Cost is Numbers and cost (showCost, asked only when opened), Merge is
  Changes (each open change opens openChange, where the deciding buttons and their checks live), the gates are Releases
  (openGate);
- Project settings is read only: nothing in it writes, and it is made from the factory file's shape as text;
- no section asks GitHub anything new: the sections block calls no api() and no send();
- on a phone the menu folds behind a Menu button;
- run under Node where there is one: the sections render, an unknown section falls back to the floor, and a section is
  not drawn before the floor has been read (not set up, signed out, GitHub refusing: nothing to draw from, no error).
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

from factory import app, config, describe

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
NODE = shutil.which("node")
BLOCK = PAGE[PAGE.index("/* ── the sections ─"):PAGE.index("</script>", PAGE.index("/* ── the sections ─"))]


def function(name):
    found = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", PAGE, re.M)
    return PAGE[found.start():PAGE.index("\n}\n", found.start()) + 2]


class Sections(unittest.TestCase):
    def test_six_sections_in_order_each_from_a_closed_list(self):
        self.assertIn('const SECTION_IDS = ["floor", "requests", "changes", "releases", "numbers", "settings"];', PAGE)
        labels = re.findall(r'\{id: "(\w+)", label: "([^"]+)", show: (\w+)\}', BLOCK)
        self.assertEqual(labels, [("floor", "Floor", "sectionFloor"), ("requests", "Requests", "sectionRequests"), ("changes", "Changes", "sectionChanges"),
                                  ("releases", "Releases", "sectionReleases"), ("numbers", "Numbers and cost", "sectionNumbers"), ("settings", "Project settings", "sectionSettings")])
        self.assertIn("SECTION_IDS.includes(bits[2])", function("hashParts"))          # an address names only a known section

    def test_the_old_windows_actions_are_reached_through_the_same_functions(self):
        self.assertIn("return showAsk();", function("sectionRequests"))
        self.assertIn("showCost(numberRows())", function("sectionNumbers"))
        self.assertIn("open: () => openChange(c)", function("sectionChanges"))
        self.assertIn('WINDOWS.merge("factory")', function("sectionChanges"))
        self.assertIn("open: () => openGate(line, st)", function("sectionReleases"))
        self.assertIn('() => goSection("requests")', PAGE)                               # the old Request button
        self.assertIn('() => goSection("numbers")', PAGE)                                # the old Cost button
        # The deciding buttons are where they were, in openChange and openGate, untouched by the sections.
        for decides in ("/accept", "/send-back", "/release", "/merge"):
            self.assertNotIn(decides, BLOCK, decides)

    def test_the_sections_ask_github_nothing_new_and_write_nothing(self):
        self.assertNotIn("api(", BLOCK)
        self.assertNotIn("send(", BLOCK)
        self.assertNotIn("fetch(", BLOCK)
        self.assertNotIn("<form", function("sectionSettings"))
        self.assertNotIn('el("input"', function("sectionSettings"))
        self.assertNotIn('el("button"', function("sectionSettings"))

    def test_their_words_are_set_as_text(self):
        self.assertNotIn("innerHTML", PAGE)
        self.assertNotIn("outerHTML", PAGE)
        self.assertNotIn("insertAdjacentHTML", PAGE)

    def test_each_section_has_its_own_address_and_the_back_button_works(self):
        self.assertIn("history.pushState(null, \"\", address(s))", function("goSection"))
        self.assertIn('window.addEventListener("popstate"', PAGE)
        self.assertIn('a.href = address(s.id)', function("listSections"))

    def test_on_a_phone_the_menu_folds_behind_a_button(self):
        self.assertIn('<button id="menu" type="button" aria-controls="rail" aria-expanded="false">Menu</button>', PAGE)
        self.assertRegex(PAGE, r"@media \(max-width: ?760px\)[^@]*#rail \{[^}]*transform")
        self.assertIn("body.menu-open #rail", PAGE)


class Shape(unittest.TestCase):
    def test_merging_by_itself_is_told_only_as_one_of_its_three_words(self):
        base = "spec: factory/0.1\nfactory: example\nbuilding: example/shop\nbranch: main\nintake: []\n"
        for word in ("everything", "ordinary", "nothing"):
            self.assertEqual(describe.describe(config.parse(base + "merge_by_itself: " + word + "\n"), "example/shop")["merge_by_itself"], word)
        self.assertEqual(describe.describe(config.parse(base), "example/shop")["merge_by_itself"], "nothing")      # unnamed: a person merges


HARNESS = r"""
const SECTION_IDS = ["floor", "requests", "changes", "releases", "numbers", "settings"];
let section = "floor", sectionHost = null, project = given.project, state = given.state, shape = given.shape;
const FLOOR = /^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$/;
const location = {hash: given.hash || ""};
const pushed = [];
const history = {pushState: (a, b, url) => { pushed.push(url); location.hash = url; }, replaceState: () => {}};
const window = {scrollTo: () => {}, addEventListener: () => {}};
const node = tag => ({tag, children: [], attrs: {}, classList: {set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, toggle(c) { if (this.set.has(c)) { this.set.delete(c); return false; } this.set.add(c); return true; }, contains(c) { return this.set.has(c); }},
  dataset: {}, hidden: false, append(...k) { this.children.push(...k); }, replaceChildren(...k) { this.children = k; }, setAttribute(k, v) { this.attrs[k] = v; }, addEventListener(t, f) { this["on" + t] = f; }});
const els = {panel: node("div"), sections: node("ul"), menu: node("button"), cost: node("button"), ask: node("button")};
els.cost.hidden = !!given.costHidden; els.ask.hidden = !!given.askHidden;
const document = {body: node("body"), getElementById: id => els[id], addEventListener: () => {}};
if (given.ready) document.body.classList.add("ready");
const el = (tag, cls, text) => { const n = node(tag); n.className = cls; n.textContent = text; return n; };
const add = (p, ...k) => { p.append(...k.filter(Boolean)); return p; };
const drawn = [];
function drawer(title, rows, url, list) { const d = {title, rows, list}; drawn.push(d); if (sectionHost) sectionHost.replaceChildren(d); return d; }
function closeAll() {}
function showAsk() { return drawer("Request a change", []); }
function showCost(rows) { return drawer("Numbers and cost", rows); }
function numberRows() { return [["Merged in these days", "2 changes"]]; }
function lineNow(id) { return "nothing held on " + id; }
const opened = [];
function openChange(c) { opened.push(["change", c.number]); }
function openGate(line, st) { opened.push(["gate", line.id]); }
const short = (s, n) => String(s).slice(0, n);
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
const WINDOWS = {merge: () => [["What it is", "Where a change is accepted."]]};
"""


def run_node(driver, **given):
    hash_parts = function("hashParts")
    script = HARNESS + hash_parts + BLOCK + "\n(() => {\n" + driver + "\n})();"
    done = subprocess.run([NODE, "-e", "const given = " + json.dumps(given) + ";\n" + script], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout)


SHAPE = {"branch": "main", "merge_by_itself": "ordinary", "risk_areas": [{"area": "payments", "why": "moves money"}],
         "lines": [{"id": "web", "unattended": True, "stations": [{"id": "gate", "kind": "gate"}]}],
         "hoppers": [{"id": "requests", "label": "request", "pick_up": "agent"}], "builder": {"at_once": 1, "go": "go", "check": {"run": "make check"}, "show": None}}
STATE = {"open": [{"number": 12, "title": "Add a <b>thing</b>", "stands": "waiting"}, {"number": 13, "title": "Ready one", "stands": "ready"}]}


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Runs(unittest.TestCase):
    def test_every_section_renders_from_a_reading(self):
        out = run_node("""const seen = {};
for (const s of SECTION_IDS) { showSection(s); seen[s] = els.panel.children.map(d => d.title); }
console.log(JSON.stringify({seen, section: document.body.dataset.section, links: els.sections.children.length}));""",
                       project="example/shop", state=STATE, shape=SHAPE, ready=True)
        self.assertEqual(out["seen"], {"floor": [], "requests": ["Request a change"], "changes": ["Changes"], "releases": ["Releases"],
                                       "numbers": ["Numbers and cost"], "settings": ["Project settings"]})
        self.assertEqual(out["links"], 6)

    def test_changes_lists_ready_first_and_each_opens_the_change_window(self):
        out = run_node("""showSection("changes"); const list = els.panel.children[0].list;
for (const i of list.items) i.open();
showSection("releases"); for (const i of els.panel.children[0].list.items) i.open();
console.log(JSON.stringify({titles: list.items.map(i => i.title), opened}));""", project="example/shop", state=STATE, shape=SHAPE, ready=True)
        self.assertEqual(out["titles"], ["Ready one", "Add a <b>thing</b>"])               # passed on as data; the drawer sets it as text
        self.assertEqual(out["opened"], [["change", 13], ["change", 12], ["gate", "web"]])

    def test_an_address_names_a_project_and_only_a_known_section(self):
        out = run_node("""const read = h => { location.hash = h; return hashParts(); };
console.log(JSON.stringify([read("#example/shop"), read("#example/shop/changes"), read("#example/shop/admin"), read("#example/shop/changes/x"), read("#%E0%A4%A")]));""")
        self.assertEqual(out, [{"name": "example/shop", "section": ""}, {"name": "example/shop", "section": "changes"},
                               {"name": "", "section": ""}, {"name": "", "section": ""}, {"name": "", "section": ""}])

    def test_going_to_a_section_gives_it_an_address_and_closes_the_menu(self):
        out = run_node("""els.menu.onclick(); const open = document.body.classList.contains("menu-open");
goSection("settings"); goSection("settings"); goSection("nonsense");
console.log(JSON.stringify({open, shut: document.body.classList.contains("menu-open"), expanded: els.menu.attrs["aria-expanded"], pushed, section}));""",
                       project="example/shop", state=STATE, shape=SHAPE, ready=True)
        self.assertTrue(out["open"])
        self.assertFalse(out["shut"])
        self.assertEqual(out["expanded"], "false")
        self.assertEqual(out["pushed"][:1], ["#example/shop/settings"])                    # once: pressing it again adds no step to go back through
        self.assertEqual(out["section"], "floor")                                          # an unknown name shows the floor

    def test_nothing_is_drawn_before_the_floor_is_read(self):
        # Not set up, signed out, or GitHub refusing: the page is never "ready", so a section has nothing to draw from.
        out = run_node("""for (const s of SECTION_IDS) showSection(s); console.log(JSON.stringify({drawn: drawn.length, panel: els.panel.children.length}));""",
                       project="example/shop", state=None, shape=None, ready=False)
        self.assertEqual(out, {"drawn": 0, "panel": 0})

    def test_settings_and_releases_say_so_when_the_factory_file_names_nothing(self):
        out = run_node("""showSection("settings"); const s = els.panel.children[0].rows.map(r => r[0]);
showSection("releases"); const r = els.panel.children[0].rows;
showSection("requests"); const q = els.panel.children[0];
console.log(JSON.stringify({s, r, q: [q.title, q.rows[0][0]]}));""", project="example/shop", state={"open": []}, shape={"branch": "main"}, ready=True, askHidden=True)
        self.assertIn("How changes merge", out["s"])
        self.assertEqual(out["r"], [["The release lines", "This factory names no release lines yet."]])
        self.assertEqual(out["q"], ["Requests", "Not here"])


if __name__ == "__main__":
    unittest.main()
