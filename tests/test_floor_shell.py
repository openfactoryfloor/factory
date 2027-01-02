"""The floor's menu down the left and its one working area (from 0.138.0).

What it promises:
- six sections, each with its own address (#OWNER/REPO/SECTION), the back button working, and only known sections accepted;
- each section laid out for its job (the approved picture), from what the floor already reads;
- what the pop-up windows did is still reachable from a section, through the same functions and so the same checks:
  Requests is today's request window (showAsk) in two columns; Changes opens each change's window (openChange), where
  the deciding buttons and their checks live; Releases opens the gate's window (openGate) to release; Numbers and cost
  asks for the cost report (showCost) only when it is opened;
- Project settings shows the factory file's shape as text. What a person who may write can change there is saved as a
  change that waits like any other (tests/test_project_settings.py); to anybody else there is nothing to press;
- no section asks GitHub anything new: the sections block calls no api(), no send() and no fetch();
- on a phone the menu folds behind a Menu button;
- run under Node where there is one: every section renders, the menu counts what waits, an unknown section falls back
  to the floor, and a section is not drawn before the floor has been read (not set up, signed out, GitHub refusing).
"""
import json
import pathlib
import re
import shutil
import subprocess
import unittest

from factory import app, builder, config, describe, events, hoppers

PAGE = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
NODE = shutil.which("node")
START = PAGE.index("/* ── the sections ─")
BLOCK = PAGE[START:PAGE.index("</script>", START)]


def function(name, text=PAGE):
    found = re.search(r"^(?:async )?function " + re.escape(name) + r"\(", text, re.M)
    return text[found.start():text.index("\n}\n", found.start()) + 2]


class Sections(unittest.TestCase):
    def test_six_sections_in_order_each_from_a_closed_list(self):
        self.assertIn('const SECTION_IDS = ["floor", "requests", "changes", "releases", "numbers", "settings"];', PAGE)
        labels = re.findall(r'\{id: "(\w+)", label: "([^"]+)", show: (\w+)\}', BLOCK)
        self.assertEqual(labels, [("home", "All projects", "sectionHome"), ("people", "People and roles", "sectionOrg"), ("billing", "Plan and billing", "sectionOrg"), ("floor", "Floor", "sectionFloor"), ("requests", "Requests", "sectionRequests"), ("changes", "Changes", "sectionChanges"),
                                  ("releases", "Releases", "sectionReleases"), ("numbers", "Numbers and cost", "sectionNumbers"), ("settings", "Project settings", "sectionSettings"),
                                  ("setup", "Add factory", "sectionSetup")])      # (0.144.0) a repository with no factory: its one entry, never in an address's section
        self.assertIn("SECTION_IDS.includes(bits[2])", function("hashParts"))          # an address names only a known section

    def test_the_old_windows_actions_are_reached_through_the_same_functions(self):
        self.assertIn("d = showAsk();", function("sectionRequests"))
        self.assertIn("showCost()", function("sectionNumbers"))
        self.assertIn("() => openChange(x)", function("sectionChanges"))
        self.assertIn("() => openGate(line, gate)", function("sectionReleases"))
        self.assertIn('() => goSection("requests")', PAGE)                               # the old Request button
        self.assertIn('() => goSection("numbers")', PAGE)                                # the old Cost button
        # The deciding buttons are where they were, in openChange and openGate, untouched by the sections.
        for decides in ("/accept", "/send-back", "/release", "/merge", "/bin", "/go-ahead"):
            self.assertNotIn(decides, BLOCK, decides)

    def test_a_merge_button_is_offered_only_where_the_change_window_would_offer_merging(self):
        # changeStands says "Merge" for exactly the changes openChange calls `waits`: passed, no draft, no clash,
        # tests passed where the project tests; one set to merge by itself is shown, not offered.
        stands = function("changeStands")
        for need in ('if (c.draft) return', 'if (c.clashes) return', 'tested() && c.tests !== "passed"', 'c.merges_by_itself === true ? ["go", "Merging by itself", "See"] : ["go", "Ready to merge", "Merge"]'):
            self.assertIn(need, stands)
        self.assertIn('waits = c.stands === "ready" && !c.draft && !c.clashes && (!tested || c.tests === "passed")', function("openChange"))

    def test_the_sections_ask_github_nothing_new_and_write_nothing(self):
        self.assertNotIn("api(", BLOCK)
        self.assertNotIn("send(", BLOCK)
        self.assertNotIn("fetch(", BLOCK)
        settings = function("sectionSettings")
        for never in ("<form", 'el("input"', 'el("button"', 'el("select"', "smallButton("):
            self.assertNotIn(never, settings, never)

    def test_their_words_are_set_as_text(self):
        for never in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(never, PAGE, never)

    def test_each_section_has_its_own_address_and_the_back_button_works(self):
        self.assertIn("history.pushState(null, \"\", address(s))", function("goSection"))
        self.assertIn('window.addEventListener("popstate"', PAGE)
        self.assertIn('a.href = address(s.id)', function("listSections"))

    def test_on_a_phone_the_menu_folds_behind_a_button(self):
        self.assertIn('<button id="menu" type="button" aria-controls="rail" aria-expanded="false">Menu</button>', PAGE)
        self.assertRegex(PAGE, r"@media \(max-width: ?760px\)[^@]*#rail \{[^}]*transform")
        self.assertIn("body.menu-open #rail", PAGE)

    def test_a_request_row_has_its_title_and_stage_on_one_line_and_accept_is_the_filled_button(self):
        ask = function("showAsk")
        self.assertIn('add(el("p", "asked-t"), el("b", null, r.title || "#" + r.number), document.createTextNode(" "), el("span", "st " + askTone(r)', ask)
        self.assertIn('const yes = el("button", "go", "Accept");', ask)                    # the same button, with the same confirmation, as before
        self.assertIn(":is(#wins, #panel) .win .asked button.go { background: var(--accent);", PAGE)
        self.assertIn('if (yes.dataset.sure !== "yes")', ask)                              # pressed once, it asks "Yes, merge it" first

    def test_the_pickers_are_the_pages_own_listbox_not_the_systems_select(self):
        pick = function("picker")
        for need in ('button.setAttribute("aria-haspopup", "listbox")', 'list.setAttribute("role", "listbox")', 'o.setAttribute("role", "option")', 'o.setAttribute("aria-selected"',
                     '"ArrowDown"', '"ArrowUp"', '"Home"', '"End"', '"Enter"', '"Escape"', 'close(true)'):
            self.assertIn(need, pick, need)
        self.assertIn('document.addEventListener("click", closePickers);', PAGE)            # a click elsewhere closes it
        self.assertIn('picker(Object.assign(document.getElementById("project-pick"), {hidden: false}), "Project"', function("drawProjectPicker"))
        self.assertIn("pick.hidden = true; label.hidden = true;", function("listFloors"))      # the native chooser is never shown

    def test_the_account_and_the_reading_are_at_the_foot_of_the_menu_and_no_bar_crosses_the_page(self):
        self.assertNotIn("<header>", PAGE)
        foot = PAGE[PAGE.index('<div id="railfoot">'):PAGE.index("</nav>")]
        for part in ('id="reading-line"', 'id="asof"', 'id="auto-on"', 'id="refresh"', 'id="badge"', 'id="login"', 'id="who"', 'id="acct"', 'id="acct-pop" hidden', 'id="signout-place"', 'id="foot-out"'):
            self.assertIn(part, foot, part)
        self.assertIn('document.getElementById("signout-place").append(out);', PAGE)

    def test_a_new_reading_redraws_in_place_and_keeps_a_request_being_written(self):
        fresh = function("freshSection")
        self.assertIn('if (section === "requests" || section === "numbers") { listSections(); return; }', fresh)
        self.assertNotIn("closeAll", function("drawSection"))              # a window open over a section stays open
        self.assertIn("document.body.classList.add(\"ready\"); freshSection();", PAGE)


class Words(unittest.TestCase):
    def test_merging_by_itself_is_told_only_as_one_of_its_three_words(self):
        base = "spec: factory/0.1\nfactory: example\nbuilding: example/shop\nbranch: main\nintake: []\n"
        for word in ("everything", "ordinary", "nothing"):
            self.assertEqual(describe.describe(config.parse(base + "merge_by_itself: " + word + "\n"), "example/shop")["merge_by_itself"], word)
        self.assertEqual(describe.describe(config.parse(base), "example/shop")["merge_by_itself"], "nothing")      # unnamed: a person merges

    @unittest.skipUnless(NODE, "no node here to run the page's own functions")
    def test_the_merge_window_says_what_is_true_for_the_project(self):
        at = PAGE.index("const WINDOWS = {")
        script = "let shape;\n" + PAGE[at:PAGE.index("\n};\n", at) + 4] + """
const out = []; for (const m of [undefined, "nothing", "ordinary", "everything"]) { shape = m ? {merge_by_itself: m} : {}; out.push(WINDOWS.mergesItself()); } shape = null; out.push(WINDOWS.mergesItself());
console.log(JSON.stringify(out));"""
        got = json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout)
        self.assertEqual(got[0], "A person merges.")
        self.assertEqual(got[1], got[0])
        self.assertEqual(got[4], got[0])
        self.assertIn("Ordinary changes are set to merge by themselves", got[2])        # set to: it follows the factory file
        self.assertIn("Every change that passes is set to merge by itself", got[3])


class TheBuildersMark(unittest.TestCase):
    """"The builder" is shown only where the factory can show it: the present version carries the mark the builder's
    record job sets with the workflow's own token (events.pushed_mark, as builder.pushed_by_builder decides it), read
    from the statuses the reading reads for the gate anyway. Not by who opened the pull request."""

    @staticmethod
    def mark(by="github-actions[bot]", ident=41898282, state="success", kind=None, context=builder.PUSHED_CONTEXT):
        return {"id": 9, "created_at": "2026-01-15T12:10:00Z", "state": state, "description": builder.PUSHED_SAID, "context": context,
                "creator": {"login": by, "type": kind or ("Bot" if by.endswith("[bot]") else "User"), "id": ident}}

    def test_it_is_the_builders_own_test(self):
        self.assertEqual(events.PUSHED_CONTEXT, builder.PUSHED_CONTEXT)
        self.assertEqual(events.OWN_ACCOUNT_ID, hoppers.OWN_ACCOUNT_ID)
        self.assertTrue(events.pushed_mark([self.mark()]))
        self.assertTrue(events.pushed_mark([self.mark(), self.mark(state="failure")]))                  # the newest counts
        for imitation in ([self.mark(by="edd", ident=5)], [self.mark(kind="User")], [self.mark(ident=1)], [self.mark(state="failure"), self.mark()],
                          [self.mark(context="factory-builder/pushed-too")], []):
            self.assertFalse(events.pushed_mark(imitation), imitation)

    def test_a_reading_carries_it_and_asks_nothing_more_for_it(self):
        import datetime
        from test_events import A, B, pull
        from test_status import Hub, PASS
        from test_events import status as gate_status
        rules = config.parse("""
spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
""")
        on_branch = lambda n, head, by: {**pull(n, head=head), "user": {"login": by, "type": "User"},                     # noqa: E731
                                          "head": {"sha": head, "ref": f"factory/item-{n + 100}", "repo": {"full_name": "example/shop"}},
                                          "body": "Built for you.\n" + hoppers.REQUESTER_MARK.format(who="edd")}
        # #12: built by the builder, opened with a person's token given to it: its mark is on its head.
        # #13: a branch made by hand that copies the builder's branch name and description: a mark set by a person.
        gh = Hub([on_branch(12, A, "edd"), on_branch(13, B, "edd")],
                 statuses={A: [self.mark(), gate_status("2026-01-15T12:20:00Z", "success", PASS)],
                           B: [self.mark(by="edd", ident=5), gate_status("2026-01-15T12:20:00Z", "success", PASS, ident=2)]})
        from factory import status as report
        found = {c["number"]: c for c in report.gather(gh, rules, 7, datetime.datetime(2026, 1, 16, 12, 0, tzinfo=datetime.timezone.utc))["open"]}
        self.assertEqual((found[12]["item"], found[12]["builder_pushed"]), (112, True))
        self.assertEqual((found[13]["item"], found[13]["builder_pushed"]), (113, False))
        self.assertEqual(sum(1 for p in gh.asked if p.startswith(f"commits/{A}/statuses")), 1)             # the gate's own read, once


class Summaries(unittest.TestCase):
    """All projects (0.140.0): beside each project of a person's own listing, what the reading the server already holds
    says is waiting. Nothing is asked of GitHub for it, and a project not in the listing gets nothing."""

    REPORT = {"as_of": "2026-01-16T12:00:00Z", "open": [
        {"number": 1, "stands": "ready", "tests": "passed", "last": "2026-01-16T10:00:00Z"}, {"number": 2, "stands": "ready", "tests": "failed"},
        {"number": 3, "stands": "ready", "merges_by_itself": True}, {"number": 4, "stands": "ready", "clashes": True}, {"number": 5, "stands": "ready", "draft": True},
        {"number": 6, "stands": "person"}, {"number": 7, "stands": "waiting", "item": 30}],
        "accepted": [{"number": 9, "ended": "2026-01-16T11:30:00Z"}], "lines": [{"line": "web", "now": {"what": "held"}}, {"line": "api", "now": {"what": "released"}}]}

    def test_it_counts_as_the_changes_section_does(self):
        self.assertEqual(app.summary_of(self.REPORT), {"as_of": "2026-01-16T12:00:00Z", "merge": 1, "review": 1, "held": 1, "building": 1, "last": "2026-01-16T11:30:00Z"})
        self.assertIsNone(app.summary_of(None))

    def test_only_the_listings_own_projects_get_one_and_nothing_is_asked(self):
        class Asked(Exception):
            pass

        class Floor:                                     # what a project's floor holds already; asking it anything fails
            def __init__(self, report): self.kept, self.room = ({("o/a", "report"): (1.0, report)} if report else {}), None
            def __getattr__(self, name): raise Asked(name)
        people = app.Floors.__new__(app.Floors)
        people.floors = {"o/a": Floor(self.REPORT), "o/b": Floor(None), "o/secret": Floor(self.REPORT)}
        listed = app.with_summaries(people, {"projects": [{"id": "o/a"}, {"id": "o/b"}, {"id": "o/c"}]})
        self.assertEqual([p.get("summary") and p["summary"]["merge"] for p in listed["projects"]], [1, None, None])
        self.assertEqual(listed["projects"][1], {"id": "o/b"})                                 # nothing held: the item as it was
        self.assertNotIn("o/secret", [p["id"] for p in listed["projects"]])                # what is not theirs is not added


HARNESS = r"""
class Node { constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.hidden = false; this.parent = null; this.className = "";
    const me = this; this.classList = {add(c) { const s = new Set(me.className.split(" ").filter(Boolean)); s.add(c); me.className = [...s].join(" "); }, remove(c) { me.className = me.className.split(" ").filter(x => x && x !== c).join(" "); },
      toggle(c) { if (this.contains(c)) { this.remove(c); return false; } this.add(c); return true; }, contains(c) { return me.className.split(" ").includes(c); }}; }
  append(...k) { for (const n of k) { if (typeof n === "string") continue; if (n.parent) n.parent.children = n.parent.children.filter(x => x !== n); n.parent = this; this.children.push(n); } }
  replaceChildren(...k) { for (const n of this.children) n.parent = null; this.children = []; this.append(...k); }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener(t, f) { this["on" + t] = f; }
  get lastElementChild() { return this.children[this.children.length - 1]; }
  all() { return [this, ...this.children.flatMap(c => c.all())]; }
  querySelector(sel) { return this.all().slice(1).find(n => sel.startsWith(".") ? n.className.split(" ").includes(sel.slice(1)) : n.tag === sel) || null; }
  replaceWith(n) { const p = this.parent, i = p.children.indexOf(this); if (n.parent) n.parent.children = n.parent.children.filter(x => x !== n); n.parent = p; p.children[i] = n; this.parent = null; }
  after(n) { const p = this.parent, i = p.children.indexOf(this); if (n.parent) n.parent.children = n.parent.children.filter(x => x !== n); n.parent = p; p.children.splice(p.children.indexOf(this) + 1, 0, n); }
  closest(sel) { for (let n = this; n; n = n.parent) if (sel === "#" + n.id) return n; return null; }
  text() { return [this.textContent || "", ...this.children.map(c => c.text())].join(" ").replace(/\s+/g, " ").trim(); }
  click() { if (this.onclick) this.onclick({preventDefault() {}, stopPropagation() {}}); }
  focus() { document.activeElement = this; } contains(n) { return this.all().includes(n); } }
const SECTION_IDS = ["floor", "requests", "changes", "releases", "numbers", "settings"];
const ORG_SECTIONS = ["home", "people", "billing"], orgWide = s => ORG_SECTIONS.includes(s);
let section = "floor", sectionHost = null, org = null, project = given.project, state = given.state, shape = given.shape, past = {changes: {}};
let floors = given.floors || [], me = given.me || null, access = given.access || null, repos = given.repos || null, bare = given.bare || null, reposWhy = given.reposWhy || "";
const GUIDE = "https://guide.example/#"; const LOOK_AGAIN_MS = 60000; let lookedAgain = given.lookedAgain || 0; const lookAgainPressed = []; function lookAgain() { lookAgainPressed.push(1); } const gone = []; function goToFloor(id) { gone.push(id); }
const agoWords = s => s < 90 ? "a moment" : Math.round(s / 60) + " minutes";
const FLOOR = /^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$/;
const location = {hash: given.hash || ""};
const pushed = [];
const history = {pushState: (a, b, url) => { pushed.push(url); location.hash = url; }, replaceState: () => {}};
const winOn = {}, window = {scrollTo: () => {}, addEventListener: (t, f) => { winOn[t] = f; }};
const els = {}; for (const id of ["panel", "sections", "menu", "cost", "ask", "floorhead", "waiting", "where", "org-pick", "org-box", "project-pick"]) { els[id] = new Node("div"); els[id].id = id; }
els.cost.hidden = !!given.costHidden; els.ask.hidden = !!given.askHidden;
const document = {body: new Node("body"), getElementById: id => els[id], addEventListener: () => {}, createTextNode: t => { const n = new Node("#text"); n.textContent = t; return n; }};
if (given.ready) document.body.classList.add("ready");
const el = (tag, cls, text) => { const n = new Node(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const add = (p, ...k) => { for (const x of k) if (x) p.append(x); return p; };
let deeper = false, asksAgain = null; const asked = [];
function drawer(title, rows) { const d = el(sectionHost && !deeper ? "section" : "aside", "win"); d.append(el("h3", null, title)); if (sectionHost && !deeper) sectionHost.append(d); return d; }
function closeAll() {}
let pickerSeq = 0;
const S = (tag, attrs) => { const n = new Node(tag); n.attrs = {...attrs}; return n; };
function showAsk() { asked.push("my-requests"); const d = drawer("Request a change", []); d.append(el("div", "ask-top"), el("div", "act"), el("div", "talk"), el("div", "list", "Your requests")); return d; }
function showCost() { asked.push("cost"); return drawer("What this factory cost to run", []); }
function lineNow(id) { return "nothing held on " + id; }
const opened = [], sent = [], watched = [], mayDecide = () => !!(access && access.may && access.may.includes("decide"));
globalThis.api = async path => { asked.push(path); if (!given.settings) throw new Error("made up: not asked here"); return given.settings; };
globalThis.send = async (path, body) => { sent.push([path, body]); if (given.refused) throw new Error(given.refused); return given.done; };
const watchFor = what => watched.push(what), notice = () => {};
class Option extends Node { constructor(t, v) { super("option"); this.textContent = t; this.value = v; } }
function openChange(c) { opened.push(["change", c.number]); }
function openGate(line, st) { opened.push(["gate", line.id]); }
const short = (s, n) => String(s).slice(0, n);
const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
"""


def run_node(driver, **given):
    shared = PAGE[PAGE.index("const OWNER = "):PAGE.index("\n", PAGE.index("const OWNER = "))] + "\n" \
        + PAGE[PAGE.index("const orgNow = "):PAGE.index("function waitingOf(")] + function("waitingOf") \
        + PAGE[PAGE.index("const waitingTotal = "):PAGE.index("\n", PAGE.index("const waitingTotal = "))] + "\n"
    shared += PAGE[PAGE.index("const canWrite = "):PAGE.index("\n", PAGE.index("const canWrite = "))] + "\n"
    shared += PAGE[PAGE.index("const waitsForReview = "):PAGE.index("function openChange(")]
    shared += PAGE[PAGE.index("/* ── a project's settings, changed here"):PAGE.index("/* ── a person's own settings ─")]
    pickers = function("picker") + "function closePickers() {}\n" + function("drawProjectPicker")
    start = PAGE.index('window.addEventListener("popstate"')
    pickers += PAGE[start:PAGE.index("});", start) + 3] + "\n"                 # the page's own back and forward
    script = HARNESS + shared + pickers + function("hashParts") + BLOCK + "\n(() => {\n" + driver + "\n})();"
    done = subprocess.run([NODE, "-e", "const given = " + json.dumps(given) + ";\n" + script], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout)


SHAPE = {"branch": "main", "merge_by_itself": "ordinary", "risk_areas": [{"area": "payments", "why": "moves money"}],
         "front_door": [{"id": "testing", "kind": "checks"}, {"id": "qa", "kind": "review"}],
         "lines": [{"id": "web", "workflow": "release.yml", "unattended": True, "stations": [{"id": "gate", "kind": "gate"}]}],
         "hoppers": [{"id": "requests", "label": "request", "pick_up": "agent"}],
         "builder": {"at_once": 1, "go": "go", "check": {"run": "npm test"}, "show": {"pages": ["/", "/checkout"]}, "only": None, "keep_off": ["api/billing/**"]}}
OPEN = [{"number": 12, "title": "Add a <b>thing</b>", "author": "alice", "stands": "waiting", "tests": None},
        {"number": 13, "title": "Ready one", "author": "edd", "item": 30, "requester": "priya#key", "builder_pushed": True, "stands": "ready", "tests": "passed", "clashes": False},
        {"number": 14, "title": "Risky one", "author": "sam", "stands": "person", "tests": "passed"},
        {"number": 15, "title": "Merging alone", "author": "sam", "stands": "ready", "tests": "passed", "merges_by_itself": True},
        {"number": 16, "title": "Failing", "author": "github-actions[bot]", "item": 31, "requester": "lee", "builder_pushed": False, "stands": "waiting", "tests": "failed"},
        {"number": 17, "title": "Clashes", "author": "sam", "stands": "ready", "tests": "passed", "clashes": True},
        {"number": 18, "title": "Ready, untested", "author": "sam", "stands": "ready", "tests": None}]
HELD = {"what": "held", "when": "2026-01-16T10:00:00Z", "ago": "2 hours", "carries": [9], "why": "#9 touches payments"}
STATE = {"open": OPEN, "accepted": [{"number": 9, "title": "Tidy the footer"}],
         "lines": [{"line": "web", "now": HELD, "stopped_by": [], "recent": [HELD, {"what": "released", "when": "2026-01-15T10:00:00Z", "ago": "1 day", "carries": [7, 8]},
                                                                           {"what": "undone", "when": "2026-01-14T10:00:00Z", "ago": "2 days", "carries": [6]}]}],
         "numbers": {"merged": 23, "minutes": {"value": 11, "untied_minutes": 38}, "send_backs": {"value": 0.4}, "undone": {"value": 0.04, "undone": [1], "changes": 23},
                     "builder_alone": {"value": None, "why": "no change the builder built was merged in these days"}}}
EVERY = dict(project="example/shop", state=STATE, shape=SHAPE, ready=True)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Runs(unittest.TestCase):
    def test_every_section_renders_with_its_heading_from_a_reading(self):
        out = run_node("""const seen = {};
for (const s of SECTION_IDS) { showSection(s); const host = s === "floor" ? els.floorhead : els.panel; const h = host.all().find(n => n.className === "s-head");
  seen[s] = h ? h.children.map(n => n.textContent) : null; }
console.log(JSON.stringify({seen, links: els.sections.children.length, asked}));""", **EVERY)
        self.assertEqual(out["seen"]["changes"], ["Changes"])
        self.assertEqual({k: v[0] for k, v in out["seen"].items()}, {"floor": "Floor", "requests": "Requests", "changes": "Changes", "releases": "Releases",
                                                                     "numbers": "Numbers and cost", "settings": "Project settings"})
        self.assertEqual(out["links"], 9)                                  # the organisation's heading and its one, the project's heading and its six
        self.assertEqual(out["asked"], ["my-requests", "projects/example/shop/settings"])                    # the person's requests, when Requests opens; never the cost

    def test_changes_are_a_table_with_who_made_each_its_pill_and_the_action_that_fits(self):
        out = run_node("""showSection("changes"); const rows = els.panel.all().filter(n => n.tag === "tr").slice(1);
const table = rows.map(r => [r.children[0].text(), r.children[1].text(), r.children[2].children[0].className, r.children[2].text(), r.children[3].text()]);
for (const r of rows) r.children[3].children[0].click();
console.log(JSON.stringify({table, opened}));""", **EVERY)
        self.assertEqual(out["table"], [
            ["Ready one #13", "The builder, for priya", "pill go", "Ready to merge", "Merge"],                 # opened with a person's token, the builder's mark on it
            ["Risky one #14", "sam", "pill wait", "Needs a person's review", "Review"],
            ["Ready, untested #18", "sam", "pill idle", "Passed review; no test result", "See"],        # weeks old, its checks never reported: not "being tested"
            ["Clashes #17", "sam", "pill stop", "Doesn't fit: bring it up to date", "See"],
            ["Failing #16", "Built for lee", "pill stop", "Sent back: tests fail", "See"],                  # the marks without the builder's own: only whom for
            ["Merging alone #15", "sam", "pill go", "Merging by itself", "See"],
            ["Add a <b>thing</b> #12", "alice", "pill idle", "Waiting for review", "See"]])     # their words passed on as text; the report's word, not "being tested"
        self.assertEqual(out["opened"], [["change", n] for n in (13, 14, 18, 17, 16, 15, 12)])

    def test_who_is_looking_coming_late_redraws_what_was_said_without_it(self):
        # (the review of #238) the section is drawn before GitHub has said what this person may do: drawn again when it has
        out = run_node("""for (const id of ["who", "login", "badge"]) els[id] = new Node("span");
let answer; const api = () => new Promise(done => { answer = done; }), nextStep = () => {}, mayDecide = () => false;
""" + "async " * (not function("whoIsLooking").startswith("async")) + function("whoIsLooking") + """
showSection("changes"); const before = els.panel.text(); const coming = whoIsLooking();
answer({login: "someone", standing: "write"});
coming.then(() => { const after = els.panel.text(); els.panel.replaceChildren(); document.body.classList.remove("ready"); const c = whoIsLooking(); answer({login: "someone", standing: "write"});
  return c.then(() => console.log(JSON.stringify([before.includes("Needs a person's review"), after.includes("Needs your review"), els.panel.children.length]))); });""", **EVERY)
        self.assertEqual(out, [True, True, 0])                                 # and nothing is drawn before the floor is read

    def test_the_floor_says_the_next_thing_to_press(self):
        # the first of what waits is the page's one strong button; with nothing waiting, asking for something is
        drive = """showSection("floor"); const b = els.waiting.all().filter(n => n.tag === "button"); const said = b.map(n => [n.textContent, n.className]); if (b.length) b[0].click(); console.log(JSON.stringify([said, section]));"""
        self.assertEqual(run_node(drive, **EVERY), [[["See it", "small primary"], ["Review", "small"], ["See it", "small"]], "changes"])
        idle = {**EVERY, "state": {"open": []}}
        self.assertEqual(run_node(drive, **idle), [[["New request", "small primary"]], "requests"])
        self.assertEqual(run_node(drive, **{**idle, "shape": {**SHAPE, "builder": None}}), [[], "floor"])      # nobody here builds a request
        self.assertEqual(run_node(drive, **idle, askHidden=True), [[], "floor"])

    def test_your_review_is_said_only_to_somebody_who_can_give_it(self):
        def said(access):
            out = run_node("""showSection("changes"); const table = els.panel.text(); showSection("floor");
console.log(JSON.stringify([table.includes("Needs your review"), els.waiting.text().includes("needs your review")]));""", **EVERY, access=access)
            return out
        for standing in ("write", "admin"):
            self.assertEqual(said({"standing": standing, "login": "alice"}), [True, True])
        for other in (None, {}, {"standing": "read", "login": "alice"}, {"standing": "none"}, {"standing": "admin", "archived": True}, {"standing": "write", "login": "sam"}):      # sam wrote it
            self.assertEqual(said(other), [False, False], other)

    def test_the_floor_says_what_waits_for_you_and_each_row_goes_to_its_section(self):
        out = run_node("""showSection("floor"); const rows = els.waiting.all().filter(n => n.className === "s-row");
const said = rows.map(r => r.children[0].text()); const where = [];
for (const r of rows) { r.children[2].click(); where.push(section); }
const counts = els.sections.children.map(li => li.text());
console.log(JSON.stringify({said, where, counts, pushed}));""", **EVERY)
        self.assertEqual(out["said"], ["1 change is ready to merge #13", "1 change needs a person's review #14", "A release is held on “web” #9 touches payments"])
        self.assertEqual(out["where"], ["changes", "changes", "releases"])
        self.assertEqual(out["counts"], ["example", "All projects 3", "shop", "Floor", "Requests", "Changes 2", "Releases 1", "Numbers and cost", "Project settings"])

    def test_releases_say_what_is_held_and_how_the_last_went_and_release_through_the_gate(self):
        out = run_node("""showSection("releases"); const text = els.panel.text(); const b = els.panel.all().find(n => n.tag === "button"); b.click();
const pills = els.panel.all().filter(n => (n.className || "").startsWith("pill")).map(n => n.className + ": " + n.textContent);
console.log(JSON.stringify({text, button: b.textContent, opened, pills}));""", **EVERY)
        self.assertIn("“web”: 1 change is held, 2 hours ago. #9 touches payments", out["text"])
        self.assertIn("#9 Tidy the footer", out["text"])
        self.assertEqual(out["button"], "Release this change")
        self.assertEqual(out["opened"], [["gate", "web"]])
        self.assertEqual(out["pills"], ["pill wait: Held for a person", "pill go: Released", "pill stop: Undone after release"])

    def test_numbers_are_tiles_from_the_reading_and_say_what_is_not_known(self):
        out = run_node("""showSection("numbers"); const tiles = els.panel.all().filter(n => n.className === "s-tiles")[0].children.map(t => t.text());
console.log(JSON.stringify({tiles, asked}));""", **EVERY)
        self.assertEqual(out["tiles"], ["Minutes per change at least 11 38 more not tied to a change", "Send-backs per change 0.4 recorded send-backs only",
                                        "Undone later 1 of 23 23 changes merged in these days", "Builder's changes, untouched None no change the builder built was merged in these days"])
        self.assertEqual(out["asked"], [])                                          # drawing it asks nothing

    def test_where_the_minutes_went_is_asked_only_when_pressed(self):
        out = run_node("""showSection("numbers"); const drawn = asked.length;
freshSection(); const fresh = asked.length;
location.hash = "#example/shop/numbers"; showSection(hashParts().section); const byAddress = asked.length;
showSection("floor"); showSection("numbers"); const back = asked.length;
project = "example/other"; freshSection(); const other = asked.length;
const button = els.panel.all().find(n => n.tag === "button" && n.textContent === "Work it out"); button.click();
const titles = els.panel.all().filter(n => n.tag === "h3").map(n => n.textContent);
console.log(JSON.stringify({drawn, fresh, byAddress, back, other, pressed: asked, titles}));""", **EVERY)
        self.assertEqual([out[k] for k in ("drawn", "fresh", "byAddress", "back", "other")], [0, 0, 0, 0, 0])
        self.assertEqual(out["pressed"], ["cost"])
        self.assertEqual(out["titles"].count("Where the minutes went"), 1)                    # the report in the button's place

    def test_numbers_without_the_cost_button_ask_nothing(self):
        out = run_node("""showSection("numbers"); console.log(JSON.stringify({asked}));""", **EVERY, costHidden=True)
        self.assertEqual(out["asked"], [])

    def test_requests_are_two_columns(self):
        out = run_node("""showSection("requests"); const two = els.panel.all().find(n => n.className === "s-two");
console.log(JSON.stringify(two.children.map(c => c.children.map(k => k.tag + ":" + (k.className || "") + ":" + (k.textContent || "")))));""", **EVERY)
        self.assertEqual(out[0][:3], ["h3::New request", "div:act:", "div:ask-top:"])       # the fields first, how it is handled below them
        self.assertEqual(out[1][0], "h3::Your requests")
        self.assertEqual(out[1][1], "div:list:Your requests")                      # today's list itself, moved, not copied

    def test_a_project_put_there_by_hand_is_finished_with_one_press_in_its_settings(self):
        drive = """showSection("settings"); console.log(JSON.stringify(els.panel.all().filter(n => n.tag === "a" && n.text().includes("Finish setup")).map(n => [n.href, n.rel])));"""
        mine = {"standing": "admin", "archived": False, "may": ["look"], "by_hand": True}
        for access, want in ((mine, [["https://account.example.com/setup?repository=example%2Fshop", "noopener"]]), ({**mine, "by_hand": None}, []), ({**mine, "standing": "write"}, [])):
            with self.subTest(access=access):
                self.assertEqual(run_node(drive, **{**EVERY, "access": access}, repos=self.REPOS), want)

    def test_requests_are_switched_on_by_an_admins_one_press_the_same_link_as_add_factory(self):
        start = PAGE.index("const justSetUp = ")
        drive = ("let justAdded = given.added || '', addedTo = given.added ? 'example/shop' : ''; \n"
                 + PAGE[start:PAGE.index("function showAsk()", start)]
                 + """const top = add(el("div"), ...notReady(given.got)), links = top.all().filter(n => n.tag === "a");
console.log(JSON.stringify([links.map(a => [a.textContent, a.href]), top.all().some(n => n.className === "spin"), top.text().includes("Switching on")]));""")
        at, off = "https://account.example.com/setup?repository=example%2Fshop", {"ready": False, "off": True, "why": "Requests aren't switched on for this project yet."}
        admin = {"standing": "admin", "archived": False, "may": ["look"]}
        button, see = [[["Switch on requests", at]], False, False], ["See the change", "https://github.com/example/shop/pulls"]
        for given, want in (({"access": admin}, button), ({"access": {**admin, "standing": "write"}}, [[], False, False]), ({"access": {**admin, "archived": True}}, [[], False, False]),
                            ({"access": admin, "repos": {"repositories": []}}, [[], False, False]),                            # no account service
                            ({"access": admin, "got": {**off, "off": None}}, [[], False, False]),                              # an old builder: not this press's
                            ({"access": admin, "added": "1"}, [[see], True, True]),                                            # back from it
                            ({"access": admin, "added": "key"}, [[see, ["add your AI's key", at]], True, True])):
            with self.subTest(given=given):
                self.assertEqual(run_node(drive, **{**EVERY, "repos": self.REPOS, "got": off, **given}), want)

    def test_while_the_change_that_switches_requests_on_is_open_the_page_says_so_and_what_it_waits_for(self):
        start, off = PAGE.index("const justSetUp = "), {"ready": False, "off": True, "why": "Requests aren't switched on for this project yet."}
        drive = ("const openChange = c => opened.push(c.number), ago = new Date(Date.now() - 60000).toISOString(); state = {...state}; for (const k of ['open', 'accepted', 'closed']) state[k] = (given[k] || []).map(c => ({ended: ago, ...c}));\n"
                 "let justAdded = '', addedTo = '';\n" + PAGE[start:PAGE.index("function showAsk()", start)]
                 + """const top = add(el("div"), ...notReady(given.got)), links = top.all().filter(n => n.tag === "a");
for (const a of links) if (a.textContent === "See the change") a.click();
console.log(JSON.stringify([top.text(), links.map(a => [a.textContent, a.href]), opened, switchingOn(given.got)]));""")
        at, url = "https://account.example.com/setup?repository=example%2Fshop", "https://github.com/example/shop/pull/50"
        change = {"number": 50, "author": "edd", "url": url, "switches_on": True, "tests": None}
        admin, button = {"standing": "admin", "login": "edd", "archived": False, "may": ["look"]}, [["Switch on requests", at]]

        def page(**given):
            return run_node(drive, **{**EVERY, "repos": self.REPOS, "access": admin, "got": off, **given})
        for stands, more, words, link in (("waiting", {}, "Waiting for review", ["Continue setup", at]), ("person", {}, "Needs a person's review", ["How to review it", url]),
                                          ("ready", {"tests": "passed"}, "Ready to merge", None), ("waiting", {"tests": "failed"}, "Sent back: tests fail", None)):
            with self.subTest(stands=stands, words=words):
                said, links, opened, _ = page(open=[{**change, "stands": stands, **more}])
                self.assertIn("Switching on: waiting for a change to merge.", said)
                self.assertIn(words, said)
                self.assertEqual(([one[0] for one in links], links[1:], opened), (["See the change", *([link[0]] if link else [])], [link] if link else [], [50]))
        said, links, _, polls = page(accepted=[change])                            # merged a minute ago: looked at again until it is there
        self.assertEqual(([one[0] for one in links], "Switching on…" in said, polls), (["See the change"], True, True))
        for given in ({"closed": [change]}, {"open": [{**change, "switches_on": None, "stands": "waiting"}]}, {"accepted": [{**change, "ended": "2026-01-01T00:00:00Z"}]}):
            self.assertEqual(page(**given)[1::2], [button, False])

    def test_settings_are_read_from_the_factory_file(self):
        out = run_node("""showSection("settings"); const on = els.panel.all().filter(n => n.className === "s-opt on").map(n => n.text());
const ticks = els.panel.all().filter(n => n.tag === "svg" && n.attrs["aria-label"]).map(n => n.attrs["aria-label"]), links = els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href, n.target]);
console.log(JSON.stringify({on, ticks, links, text: els.panel.text(), buttons: els.panel.all().filter(n => n.tag === "button").length}));""", **EVERY)
        self.assertEqual(len(out["on"]), 1)
        self.assertIn("Ordinary changes", out["on"][0])
        self.assertEqual(out["ticks"], ["This project"])                                     # one tick, beside the one in force
        self.assertEqual(out["links"], [])                                                   # nobody is sent to GitHub to change one
        self.assertNotIn("factory.yml", out["text"])
        self.assertNotIn("May only change", out["text"])                                     # what is not set is left out
        for said in ("npm test", "/, /checkout", "api/billing/**", "payments (moves money)", "web: releases by itself unless held"):
            self.assertIn(said, out["text"])
        self.assertEqual(out["buttons"], 0)

    def test_all_projects_shows_each_of_the_organisations_projects_from_what_the_server_held(self):
        floors = [{"id": "example/shop"}, {"id": "example/blog", "summary": {"merge": 2, "review": 1, "held": 0, "building": 1, "last": "2026-01-16T11:00:00Z", "as_of": "2026-01-16T12:00:00Z"}},
                  {"id": "example/docs", "summary": {"merge": 0, "review": 0, "held": 0, "building": 0, "last": None}}, {"id": "example/new"}, {"id": "other/site", "summary": {"merge": 5, "review": 0, "held": 0, "building": 0}}]
        out = run_node("""showSection("home"); const head = els.panel.all().find(n => n.className === "s-head").children.map(n => n.textContent);
const rows = els.panel.all().filter(n => n.className === "s-row").map(r => [r.children[0].text(), r.children[1].text()]);
const ticks = els.panel.all().filter(n => n.tag === "svg" && n.attrs["aria-label"]).map(n => n.attrs["aria-label"]);
const buttons = els.panel.all().filter(n => n.tag === "button"); buttons[1].click(); buttons[0].click();
console.log(JSON.stringify({head, rows, gone, section, pushed, ticks}));""", **EVERY, floors=floors, me={"login": "Example"})
        self.assertEqual(out["head"], ["example"])      # (0.150.0) the name, and nothing counted or explained
        self.assertEqual([r[0].split(" ")[0] for r in out["rows"]], ["shop", "blog", "docs", "new"])          # only this organisation's: not other/site
        self.assertRegex(out["rows"][1][0], r"^blog Active .+ ago$")
        self.assertRegex(out["rows"][1][1], r"^2 to merge 1 to review 1 building as of .+ ago$")     # older than a day: said plainly
        self.assertEqual(out["rows"][2], ["docs", ""])                                        # nothing waiting: a tick,
        self.assertEqual(out["ticks"], ["Nothing waiting"])                                   # with its name for a screen reader
        self.assertEqual(out["rows"][3], ["new", ""])                                         # never read: nothing is said
        self.assertEqual(out["gone"], ["example/blog"])                                       # another project: its own floor
        self.assertEqual(out["section"], "floor")                                             # the one on show: its floor section

    def test_choosing_another_organisation_moves_both_pickers_and_hides_the_other_projects_sections(self):
        # (0.142.1) Edd's path: on a project of one organisation, choose another from the picker.
        floors = [{"id": "example/shop"}, {"id": "example/blog"}, {"id": "other/site"}, {"id": "other/docs"}]
        out = run_node("""showSection("floor"); drawProjectPicker();
const name = id => els[id].all().find(n => n.tag === "button").children.find(n => (n.className || "").startsWith("name")).textContent;
const before = [name("org-pick"), name("project-pick")];
els["org-pick"].all().find(n => n.dataset && n.dataset.id === "other").onclick();
const after = [name("org-pick"), name("project-pick")], projects = els["project-pick"].all().filter(n => n.className === "pick-option").map(n => n.dataset.id);
const menu = els.sections.children.map(li => li.text());
els["project-pick"].all().find(n => n.dataset && n.dataset.id === "other/site").onclick();
console.log(JSON.stringify({before, after, projects, menu, section, pushed, gone}));""", **EVERY, floors=floors)
        self.assertEqual(out["before"], ["example", "shop"])
        self.assertEqual(out["after"], ["other", "Choose a project"])                         # the button follows the choice at once
        self.assertEqual(out["projects"], ["other/site", "other/docs"])                       # that organisation's projects only
        self.assertEqual(out["menu"][:2], ["other", "All projects"])
        self.assertNotIn("Floor", out["menu"])                                                # the other organisation's project's sections are hidden
        self.assertEqual((out["section"], out["pushed"][-1]), ("home", "#other"))
        self.assertEqual(out["gone"], ["other/site"])                                         # choosing a project there goes to it

    def test_back_forward_and_each_address_form_leave_both_pickers_saying_where_you_are(self):
        # (0.142.1, review of #225) what the reviewer ran by hand: back, forward, and #OWNER, #OWNER/REPO, #OWNER/REPO/SECTION
        floors = [{"id": "example/shop"}, {"id": "example/blog"}, {"id": "other/site"}]
        out = run_node("""const name = id => els[id].all().find(n => n.tag === "button").children.find(n => (n.className || "").startsWith("name")).textContent;
const where = () => [name("org-pick"), name("project-pick"), section, els.sections.children.some(li => li.text() === "Floor")];
const go = h => { location.hash = h; winOn.popstate(); return where(); };
showSection("floor"); drawProjectPicker();
const seen = {start: where()};
els["org-pick"].all().find(n => n.dataset && n.dataset.id === "other").onclick(); seen.chose = where();
seen.back = go("#example/shop");                       // back: the address before
seen.forward = go("#other");                           // forward again
seen.owner = go("#example");                           // an organisation's own address: its home, its project still chosen
seen.repo = go("#example/shop");
seen.section = go("#example/shop/changes");
console.log(JSON.stringify(seen));""", **EVERY, floors=floors)
        self.assertEqual(out["start"], ["example", "shop", "floor", True])
        self.assertEqual(out["chose"], ["other", "Choose a project", "home", False])
        self.assertEqual(out["back"], ["example", "shop", "floor", True])
        self.assertEqual(out["forward"], ["other", "Choose a project", "home", False])
        self.assertEqual(out["owner"], ["example", "shop", "home", True])
        self.assertEqual(out["repo"], ["example", "shop", "floor", True])
        self.assertEqual(out["section"], ["example", "shop", "changes", True])

    def test_a_project_name_two_organisations_share_is_not_taken_for_the_other(self):
        # (0.142.1, review of #225) example/site open, other/site exists: choosing "other" does not show "site" as chosen
        floors = [{"id": "example/site"}, {"id": "example/blog"}, {"id": "other/site"}]
        out = run_node("""const name = id => els[id].all().find(n => n.tag === "button").children.find(n => (n.className || "").startsWith("name")).textContent;
showSection("floor"); drawProjectPicker();
els["org-pick"].all().find(n => n.dataset && n.dataset.id === "other").onclick();
const chosen = els["project-pick"].all().filter(n => n.className === "pick-option").map(n => [n.dataset.id, n.attrs["aria-selected"]]);
els["project-pick"].all().find(n => n.dataset && n.dataset.id === "other/site").onclick();
console.log(JSON.stringify({button: name("project-pick"), chosen, gone}));""", project="example/site", state=STATE, shape=SHAPE, ready=True, floors=floors)
        self.assertEqual(out["button"], "Choose a project")
        self.assertEqual(out["chosen"], [["other/site", "false"]])
        self.assertEqual(out["gone"], ["other/site"])                                  # the other organisation's site, not this one

    # (0.144.0) Every repository the person can reach, set up or not, from GET /api/v1/repositories.
    REPOS = {"you": "someone", "accounts": ["example", "northgate"], "kind": "records", "more": False,
             "connect": "https://github.com/apps/factory-floor/installations/new", "set_up": "https://account.example.com/setup",
             "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop"}, {"id": "example/blog", "public": False, "factory": "none"},
                              {"id": "northgate/storefront", "public": False, "factory": "here", "project": "northgate/storefront"}, {"id": "northgate/docs", "public": True, "factory": "none"},
                              {"id": "someone/notes", "public": False, "factory": "none"}]}
    PICK = """const name = id => els[id].all().find(n => n.tag === "button").children.find(n => (n.className || "").startsWith("name")).textContent;
const options = id => els[id].all().filter(n => (n.className || "").startsWith("pick-option") || n.className === "pick-note" || n.className === "pick-foot").map(n => n.text());
const choose = (id, value) => els[id].all().find(n => n.dataset && n.dataset.id === value).onclick();
const menu = () => els.sections.children.map(li => li.text());
const head = () => (els.panel.all().find(n => n.className === "s-head") || {children: []}).children.map(n => n.textContent);"""

    def test_the_pickers_list_every_organisation_and_repository_they_can_reach_and_their_own_account(self):
        floors = [{"id": "example/shop"}, {"id": "northgate/storefront"}]
        out = run_node(self.PICK + """showSection("floor");
const orgs = options("org-pick"), projects = options("project-pick"), foot = els["org-pick"].all().filter(n => n.tag === "a").map(n => n.href), footName = els["org-pick"].all().find(n => n.tag === "a").attrs["aria-label"];
choose("org-pick", "someone"); const own = {orgs: name("org-pick"), project: name("project-pick"), list: options("project-pick"), head: head(), menu: menu(), rows: els.panel.all().filter(n => (n.className || "").startsWith("s-row") && n.className !== "s-rows").map(r => r.text()), noProject: document.body.classList.contains("no-project")};
console.log(JSON.stringify({orgs, projects, own, foot, footName}));""", **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["orgs"], ["EX example 3", "NO northgate", "SO someone (you)", "Connect another"])      # short enough not to wrap in the rail
        self.assertEqual(out["foot"], ["https://github.com/apps/factory-floor/installations/new?state=floor.example"])
        self.assertEqual(out["footName"], "Connect another organisation")                     # the full words, as its accessible name     # a plain link, pressed by the person: never a jump made by the page      # their own account last, then the way to connect another
        self.assertEqual(out["projects"], ["shop 3", "blog · add factory"])                  # set up first; the rest say why
        self.assertEqual((out["own"]["orgs"], out["own"]["project"]), ("someone (you)", "Choose a project"))
        self.assertEqual(out["own"]["list"], ["notes · add factory", "Connect this account"])      # the picker's last entry: the way to add it
        self.assertEqual(out["own"]["head"], ["someone"])
        self.assertEqual(out["own"]["rows"], ["notes Add factory"])
        self.assertEqual(out["own"]["menu"], ["someone", "All projects"])
        self.assertTrue(out["own"]["noProject"])                                               # the foot says nothing of the last project

    def test_an_entry_with_no_factory_is_itself_the_link_that_adds_it(self):
        drive = self.PICK + """showSection("floor"); const entry = els["project-pick"].all().find(n => n.dataset && n.dataset.id === "example/blog");
console.log(JSON.stringify([entry.text(), entry.all().filter(n => n.tag === "a").map(n => [n.href, n.rel])]));"""
        me = {"login": "someone", "sign_in": True, "signed_in": True}
        self.assertEqual(run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos=self.REPOS, me=me),
                         ["blog · add factory", [["https://account.example.com/setup?repository=example%2Fblog", "noopener"]]])
        self.assertEqual(run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "set_up": None}, me=me), ["blog · no factory", []])

    def test_the_page_of_a_repository_with_no_factory_and_the_menu_has_only_that(self):
        floors = [{"id": "example/shop"}, {"id": "northgate/storefront"}]
        out = run_node(self.PICK + """showSection("floor");
bare = "example/blog"; org = null; goSection("setup");
const there = {org: name("org-pick"), project: name("project-pick"), menu: menu(), head: head(), section, pushed: pushed.slice(), text: els.panel.text(),
  link: (els.panel.all().find(n => n.className.split(" ").includes("s-go")) || {}).href, noProject: document.body.classList.contains("no-project")};
choose("org-pick", "northgate");
const after = {org: name("org-pick"), project: name("project-pick"), menu: menu(), section, bare};
bare = "northgate/docs"; org = null; goSection("setup"); const docs = {org: name("org-pick"), project: name("project-pick"), section};
choose("project-pick", "northgate/storefront");
console.log(JSON.stringify({there, after, docs, gone}));""", **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        t = out["there"]
        self.assertEqual((t["org"], t["project"]), ("example", "blog"))      # both pickers say where you are
        self.assertEqual(t["menu"], ["example", "All projects 3", "blog", "Add factory"])  # only that item (the 3: what waits on the shop), until it is set up
        self.assertEqual(t["head"], ["example / blog", "No factory yet"])
        self.assertEqual((t["section"], t["pushed"][-1]), ("setup", "#example/blog/setup"))      # an address of its own, naming no project
        self.assertEqual(t["link"], "https://account.example.com/setup?repository=example%2Fblog")    # handed over, the repository a hint only
        self.assertIn("Goes to account.example.com", t["text"])                              # where it goes, said before the person leaves
        self.assertTrue(t["noProject"])
        self.assertEqual(out["after"], {"org": "northgate", "project": "Choose a project", "menu": ["northgate", "All projects"], "section": "home", "bare": None})
        self.assertEqual(out["docs"], {"org": "northgate", "project": "docs", "section": "setup"})      # another with no factory: both follow again
        self.assertEqual(out["gone"], ["northgate/storefront"])                               # one with a factory: its floor

    def test_back_to_a_repository_with_no_factory_is_shown_in_place_and_reloads_nothing(self):
        floors = [{"id": "example/shop"}, {"id": "northgate/storefront"}]
        out = run_node(self.PICK + """showSection("floor");
bare = "example/blog"; org = null; goSection("setup"); choose("org-pick", "northgate");
const go = h => { location.hash = h; winOn.popstate(); return {org: name("org-pick"), project: name("project-pick"), section, menu: menu(), named: hashParts().name}; };
console.log(JSON.stringify({back: go("#example/blog/setup"), project: go("#example/shop"), again: go("#example/blog/setup"), gone}));""",
                       **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["back"], {"org": "example", "project": "blog", "section": "setup", "menu": ["example", "All projects 3", "blog", "Add factory"], "named": ""})
        self.assertEqual(out["project"]["section"], "floor")
        self.assertEqual(out["project"]["project"], "shop")
        self.assertEqual(out["again"]["section"], "setup")
        self.assertEqual(out["gone"], [])                     # nothing reloaded: the page's hashchange reloads only for a project named (named() is "" here)

    def test_a_floor_that_cannot_add_a_factory_links_the_guide_and_offers_no_button(self):
        repos = {**self.REPOS, "kind": "list", "guide": "https://openfactoryfloor.org/guides/setup/", "set_up": None, "connect": None,
                 "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop"}, {"id": "example/blog", "public": False, "factory": "not_listed"}]}
        out = run_node(self.PICK + """showSection("floor"); const list = options("project-pick"), orgs = options("org-pick");
bare = "example/blog"; org = null; goSection("setup");
console.log(JSON.stringify({list, orgs, head: head(), menu: menu(), text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href])}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["list"], ["shop 3", "blog · not checked"])                      # such a floor cannot tell
        self.assertEqual(out["head"], ["example / blog", "Not checked"])
        self.assertEqual(out["menu"][-1], "Not checked")
        self.assertEqual(out["orgs"][-1], "To connect another, install the factory's GitHub App on it.")      # no slug: the plain sentence, never a broken link
        self.assertIn("This floor cannot add it for you.", out["text"])
        self.assertEqual(out["links"], [["Setup guide", "https://openfactoryfloor.org/guides/setup/"]])
        self.assertNotIn("Add factory", out["text"])
        out = run_node("""showSection("home"); console.log(JSON.stringify({text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href])}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos={**repos, "set_up": "https://account.example.com/setup"}, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertNotIn("no factory", out["text"].lower())
        self.assertIn("Not checked", out["text"])                                              # one link for the list, never one a row
        self.assertEqual(out["links"], [["Setup guide", "https://openfactoryfloor.org/guides/setup/"]])      # a fixed list would not show what was added: no button, even with an account service

    def test_each_repository_with_no_factory_is_one_click_from_one(self):
        # (0.150.0, the owner's word) two lists: the factories, then the rest, each with "Add factory" straight to the account service
        out = run_node("""showSection("home"); const cards = els.panel.children.filter(n => n.className === "s-card").map(c => c.children[0].textContent);
const rows = els.panel.children.filter(n => n.className === "s-card").map(c => c.all().filter(n => n.className === "t").map(n => n.textContent));
console.log(JSON.stringify({cards, rows, rel: els.panel.all().find(n => n.className === "s-add").rel, add: els.panel.all().filter(n => n.className === "s-add").map(n => [n.text(), n.attrs["aria-label"], n.href, n.title]), text: els.panel.text()}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "repositories": self.REPOS["repositories"] + [{"id": "example/far", "public": True, "factory": "unchecked"}]},
                       me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["cards"][:3], ["Factories", "Repositories with no factory", "Not checked"])      # what the floor could not tell is not called either
        self.assertEqual(out["rows"][:3], [["shop"], ["blog"], ["far"]])                       # each in one list only
        self.assertEqual(out["rel"], "noopener")                                                # the account service is told which floor it came from
        self.assertEqual(out["add"], [["Add factory", "Add factory to blog, goes to account.example.com", "https://account.example.com/setup?repository=example%2Fblog", "Goes to account.example.com"]])
        for never in ("floor's list", "See how", "waiting for a person", "with no factory here"):
            self.assertNotIn(never, out["text"])

    def test_their_own_account_without_the_app_has_one_button_to_connect_it(self):
        repos = {**self.REPOS, "accounts": ["example"]}
        out = run_node(self.PICK + """org = "someone"; showSection("home");
console.log(JSON.stringify({text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href]), orgs: options("org-pick")}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn(["Connect this account", "https://github.com/apps/factory-floor/installations/new?state=floor.someone"], out["links"])
        self.assertIn("SO someone (you)", out["orgs"])                                         # always there, even with nothing set up

    def test_all_projects_has_one_strong_button_the_thing_to_do_next(self):
        drive = """showSection("home"); const strong = els.panel.all().filter(n => ["a", "button"].includes(n.tag) && /\\b(s-go|primary)\\b/.test(n.className || "")).map(n => n.attrs["aria-label"] || n.textContent);
console.log(JSON.stringify({strong, first: els.panel.children[1].text(), text: els.panel.text()}));"""
        me = {"login": "someone", "sign_in": True, "signed_in": True}
        # not connected: connecting comes first, and nothing says the empty list is empty
        out = run_node('org = "someone";' + drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "accounts": ["example"], "repositories": []}, me=me)
        self.assertEqual(out["strong"], ["Connect this account"])
        self.assertTrue(out["first"].startswith("Connect this account"), out)
        self.assertNotIn("No repositories here.", out["text"])
        # connected, no factory yet: adding one
        bare = [{"id": "example/blog", "public": False, "factory": "none"}]
        seat = [{"account": "example", "selected": True, "count": 1, "settings": "https://github.com/settings/installations/9"}]
        out = run_node('org = "example";' + drive, **{**EVERY, "project": None, "ready": False, "state": None}, floors=[], repos={**self.REPOS, "accounts": ["example"], "repositories": bare, "installations": seat}, me=me)
        self.assertEqual(out["strong"], ["Add factory to blog, goes to account.example.com"])
        # a factory with something waiting: opening it. With nothing waiting, nothing is pressed for
        out = run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "repositories": bare, "installations": seat}, me=me)
        self.assertEqual(out["strong"], ["Open shop"])
        out = run_node(drive, **{**EVERY, "state": {"open": []}}, floors=[{"id": "example/shop"}], repos={**self.REPOS, "repositories": bare, "installations": seat}, me=me)
        self.assertEqual(out["strong"], [])
        # connected, and nothing given to it: giving it something
        out = run_node('org = "example";' + drive, **{**EVERY, "project": None, "ready": False, "state": None}, floors=[], repos={**self.REPOS, "accounts": ["example"], "repositories": [], "installations": seat}, me=me)
        self.assertEqual(out["strong"], ["Add repositories not shown here"])

    def test_a_list_that_could_not_be_read_can_be_asked_for_again(self):
        out = run_node("""showSection("home"); const b = els.panel.all().find(n => n.tag === "button" && n.textContent === "Try again"); b.click();
console.log(JSON.stringify([els.panel.text().includes("Could not list your repositories: GitHub is down."), lookAgainPressed.length]));""",
                       **EVERY, floors=[{"id": "example/shop"}], reposWhy="GitHub is down.", me={"login": "someone", "sign_in": True, "signed_in": True}, lookedAgain=10 ** 13)
        self.assertEqual(out, [True, 1])

    def test_a_project_with_no_factory_file_has_the_button_where_an_account_service_can_carry_on(self):
        # The card itself is the server's page; the words give way to one link, and are what is left with no account service.
        shown = PAGE[PAGE.index("function notSetUp("):PAGE.index("// (0.144.0) Nothing read:")]
        for need in ('addFactory({id: project, factory: "none"})', "words.hidden = !!go", "if (reposAsked) reposAsked.then(press)"):
            self.assertIn(need, shown)
        drive = """for (const id of ["notsetup-more", "stage", "cost", "ask", "notsetup", "notsetup-how"]) els[id] = els[id] || new Node("p");
const notice = () => {}, autoStop = () => {}, reposAsked = null;
""" + function("notSetUp") + """
notSetUp("https://guide.example/"); console.log(JSON.stringify([!!els["notsetup-how"].hidden, els["notsetup-more"].all().filter(n => n.tag === "a").map(n => [n.attrs["aria-label"] || n.textContent, n.href])]));"""
        self.assertEqual(run_node(drive, **EVERY, repos=self.REPOS), [True, [["Add factory to shop, goes to account.example.com", "https://account.example.com/setup?repository=example%2Fshop"]]])
        self.assertEqual(run_node(drive, **EVERY, repos={**self.REPOS, "set_up": None}), [False, [["Setup guide", "https://guide.example/"]]])

    def test_a_long_list_has_a_search_box_in_all_projects_and_in_the_picker(self):
        many = [{"id": f"example/r{i:02d}", "public": False, "factory": "none"} for i in range(20)]
        repos = {**self.REPOS, "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop"}] + many}
        out = run_node(self.PICK + """showSection("home");
const find = els.panel.all().find(n => n.className === "s-find"); find.value = "r1"; find.oninput();
const shown = els.panel.all().filter(n => (n.className || "").startsWith("s-row") && n.className !== "s-rows" && !n.hidden).map(n => n.children[0].children.length ? n.children[0].textContent : "");
const box = els["project-pick"].all().find(n => n.className === "pick-search").children[0]; box.value = "R0"; box.oninput();
const picked = els["project-pick"].all().filter(n => (n.className || "").startsWith("pick-option") && !n.hidden).map(n => n.dataset.id);
console.log(JSON.stringify({shown, picked, rows: els.panel.all().filter(n => (n.className || "").startsWith("s-row") && n.className !== "s-rows").length}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["rows"], 21)
        self.assertEqual(out["shown"], [f"r1{i}" for i in range(10)])
        self.assertEqual(out["picked"], [f"example/r0{i}" for i in range(10)])

    def test_a_private_repository_has_a_lock_and_each_row_when_it_last_changed(self):
        now = "new Date().toISOString()"
        repos = {**self.REPOS, "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop", "pushed": "2026-01-15T12:00:00Z"},
                                                {"id": "example/blog", "public": False, "factory": "none", "pushed": "2026-01-14T12:00:00Z"}, {"id": "example/old", "public": True, "factory": "none"}]}
        out = run_node(self.PICK + """showSection("home"); console.log(JSON.stringify(els.panel.all().filter(n => (n.className || "").startsWith("s-row") && n.className !== "s-rows").map(r => [r.children[0].text(), r.all().filter(n => n.tag === "svg").map(n => n.attrs["aria-label"] || "").filter(Boolean)])));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertRegex(out[0][0], r"^shop Active .+ ago$")
        self.assertRegex(out[1][0], r"^blog Active \S+ \S+ ago$")
        self.assertEqual(out[1][1], ["Private"])                                             # the lock's name, for a screen reader
        self.assertEqual(out[2], ["old", []])                                   # GitHub gave no time: nothing made up

    # (0.145.1) The list never leaves the person guessing why it holds what it does.
    WHY = """showSection("home"); const card = els.panel.children[1];
console.log(JSON.stringify({text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a" && !String(n.attrs["aria-label"]).startsWith("Add factory")).map(n => [n.textContent, n.href]),
  again: (els.panel.all().find(n => n.tag === "button" && n.attrs["aria-label"] === "Look again") || {attrs: {}}).attrs["aria-disabled"] || null,
  press: (() => { const b = els.panel.all().find(n => n.tag === "button" && n.attrs["aria-label"] === "Look again"); if (b) b.onclick(); return lookAgainPressed.length; })()}));"""

    def test_selected_repositories_only_has_the_button_to_choose_more(self):
        repos = {**self.REPOS, "as_of": 30, "installations": [{"account": "example", "selected": True, "count": 2, "settings": "https://github.com/organizations/example/settings/installations/7"},
                                                               {"account": "northgate", "selected": False, "count": 2}]}
        out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["links"], [["Add repositories not shown here", "https://account.example.com/to-github?account=example&installation=7"]])
        self.assertIn("Just now", out["text"])
        self.assertEqual((out["again"], out["press"]), (None, 1))                          # pressed by the person: it asks again
        # "all": nothing said; a settings page not of GitHub's own form is never linked
        for seat, said, links in (({"account": "example", "selected": False, "count": 2}, False, []),
                                  ({"account": "example", "selected": True, "count": 2, "settings": "https://evil.example/settings/installations/7"}, True, [])):
            out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos={**repos, "installations": [seat]}, me={"login": "someone", "sign_in": True, "signed_in": True})
            self.assertEqual("Add repositories in the app's settings on GitHub." in out["text"], said)
            self.assertEqual(out["links"], links)

    def test_the_button_to_add_repositories_is_under_the_list_and_last_in_the_picker_and_absent_where_all_are_given(self):
        # (0.145.1, the owner's word) "Add repositories not shown here", to that installation's own settings on GitHub, in a new tab
        drive = """showSection("home");
const under = els.panel.all().filter(n => n.tag === "a" && !String(n.attrs["aria-label"]).startsWith("Add factory")).map(n => [n.textContent, n.href, n.target || null]);
const foot = els["project-pick"].all().filter(n => n.tag === "a" && n.className !== "name").map(n => [n.textContent, n.href, n.target || null]);
const footName = (els["project-pick"].all().find(n => n.tag === "a" && n.className !== "name") || {attrs: {}}).attrs["aria-label"] || null;
console.log(JSON.stringify({under, foot, footName, again: els.panel.all().some(n => n.attrs["aria-label"] === "Look again")}));"""
        page, through = "https://github.com/settings/installations/9", "https://account.example.com/to-github/own?account=example&installation=9"      # through the account service, which brings the person back
        for seat, want in (({"account": "example", "selected": True, "count": 2, "settings": page}, [["Add repositories not shown here", through, None]]),
                           ({"account": "example", "selected": False, "count": 2, "settings": page}, [])):
            out = run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "installations": [seat]}, me={"login": "someone", "sign_in": True, "signed_in": True})
            self.assertEqual(out["under"], want)
            self.assertEqual(out["foot"], [["Add repositories", through, None]] if want else [])      # the picker's last entry: the same, in words that fit the rail
            self.assertEqual(out["footName"], "Add repositories not shown here" if want else None)
            self.assertTrue(out["again"])                                      # beside it, either way

    def test_the_links_to_github_say_the_trip_began_here_only_with_an_account_service_to_send_it_back(self):
        # (0.153.0) [words, address, target] of each link to GitHub: under the list, and at the foot of the two pickers
        drive = """showSection("home"); const links = n => n.all().filter(a => a.tag === "a" && (String(a.href).startsWith("https://github.com/") || String(a.href).includes("/to-github"))).map(a => [a.attrs["aria-label"] || a.textContent, a.href, a.target || null]);
console.log(JSON.stringify({under: links(els.panel), projects: links(els["project-pick"]), orgs: links(els["org-pick"])}));"""
        new, page, me = "https://github.com/apps/factory-floor/installations/new", "https://github.com/settings/installations/9", {"login": "someone", "sign_in": True, "signed_in": True}
        seat = {"account": "example", "selected": True, "count": 2, "settings": page}
        for set_up, mark, tab in (("https://account.example.com/setup", "?state=floor.", None), (None, "", "_blank")):
            repos = {**self.REPOS, "accounts": ["example"], "installations": [seat], "set_up": set_up}
            said = lambda o: mark and mark + o                                   # noqa: E731
            out = run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me=me)
            add = [["Add repositories not shown here", "https://account.example.com/to-github/own?account=example&installation=9" if set_up else page, tab]]
            self.assertEqual(out, {"under": add, "projects": add, "orgs": [["Connect another organisation", new + said("example"), None]]})
            out = run_node('org = "someone";' + drive, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me=me)
            connect = [["Connect this account", new + said("someone"), tab]]
            self.assertEqual(out, {"under": connect, "projects": connect, "orgs": [["Connect another organisation", new + said("someone"), None]]})
        # the two addresses the account service knows, beside the page the floor was given; an installation it was not told of properly goes straight to GitHub
        own, org_page = page, "https://github.com/organizations/example/settings/installations/7"
        for set_up, settings, want in (("https://account.example.com", org_page, "https://account.example.com/to-github?account=example&installation=7"),
                                       ("https://account.example.com/v2/projects", org_page, "https://account.example.com/v2/to-github?account=example&installation=7"),
                                       ("https://account.example.com/", own, "https://account.example.com/to-github/own?account=example&installation=9"),
                                       ("https://account.example.com/", org_page, "https://account.example.com/to-github?account=example&installation=7"),      # (the setting as a floor has it: a name and a slash)
                                       ("https://account.example.com/v2/", org_page, "https://account.example.com/v2/to-github?account=example&installation=7"),
                                       ("https://account.example.com/", org_page.replace("example", "northgate"), org_page.replace("example", "northgate")),      # (another organisation's page than the account shown)
                                       ("http://account.example.com/", own, own), (None, org_page, org_page)):
            repos = {**self.REPOS, "installations": [{**seat, "settings": settings}], "set_up": set_up}
            self.assertEqual(run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me=me)["under"], [["Add repositories not shown here", want, None if want != settings else "_blank"]])
        # an account name not in GitHub's characters is never put in the address
        out = run_node('org = "some_one";' + drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "accounts": ["example"]}, me=me)
        self.assertEqual([one[1] for one in out["under"]], [new])

    def test_back_from_an_add_the_mark_is_taken_off_and_the_list_is_asked_for_afresh(self):
        for need in ('api(afresh ? "repositories?back=1"', "location.pathname + location.hash", "add your AI's key", "if (justAdded) nextStep();"):      # (the key's link needs the listing, which comes after the floor)
            self.assertIn(need, PAGE)

    def test_back_from_github_the_mark_is_taken_off_and_the_list_is_asked_for_afresh(self):
        start = PAGE.index("const backAt = ")
        shared = 'const SECTION_IDS = ["floor"], orgWide = s => s === "people"; ' + PAGE[PAGE.index("const OWNER = "):PAGE.index("\n", PAGE.index("const OWNER = "))] + "\n" + PAGE[PAGE.index("const FLOOR = "):PAGE.index("\n", PAGE.index("const FLOOR = "))] + "\n" + function("hashParts")
        script = "const back = " + json.dumps(["#north-gate/-/connected", "#example", "#example/-/people", "#example/shop", "#a/b/-/connected", "#/-/connected", "#%2Fx/-/connected",
                                              "#example/-/connected/x", "#example/x/connected", "#ex ample/-/connected"]) + """;
const out = back.map(at => new Function("at", `const location = {hash: at}, put = [], asked = []; const history = {replaceState: (a, b, c) => { put.push(c); location.hash = c; }};
let repos = null, reposWhy = "", reposAsked = null, lookedAgain = 0, section = "", me = {sign_in: true, signed_in: true}; const api = p => { asked.push(p); return new Promise(() => {}); };
""" + (shared + "\n" + PAGE[start:PAGE.index("function named()", start)] + function("askRepositories")).replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${") + """
askRepositories(); return [put, asked, location.hash];`)(at));
console.log(JSON.stringify(out));"""
        done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)
        self.assertEqual(out[0], [["#north-gate"], ["repositories?back=1"], "#north-gate"])
        for one in out[1:]:
            self.assertEqual(one[:2], [[], ["repositories"]], one)

    def test_an_account_without_the_app_says_what_to_do_with_or_without_the_slug(self):
        repos = {**self.REPOS, "accounts": ["example"], "connect": None}
        out = run_node("org = 'someone';" + self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("Install the factory's GitHub App on this account.", out["text"])      # no slug: the words alone
        out = run_node("org = 'northgate';" + self.WHY, **EVERY, floors=[{"id": "example/shop"}, {"id": "northgate/storefront"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("Install the factory's GitHub App on this account.", out["text"])

    def test_a_list_cut_short_says_so_and_look_again_waits_a_minute(self):
        repos = {**self.REPOS, "more": True, "as_of": 400}
        out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True}, lookedAgain=10 ** 13)
        self.assertIn("Showing the first 5.", out["text"])
        self.assertIn("7 minutes ago", out["text"])
        self.assertEqual(out["again"], "true")                                              # asked a moment ago: once a minute at most

    def test_with_no_listing_the_pickers_are_as_before(self):
        # A floor that signs nobody in (404) or an older server: no "(you)" unless signed in, no foot, the projects alone.
        out = run_node(self.PICK + """showSection("floor"); console.log(JSON.stringify({orgs: options("org-pick"), projects: options("project-pick")}));""",
                       **EVERY, floors=[{"id": "example/shop"}, {"id": "example/blog"}], me={"login": "someone"})
        self.assertEqual(out, {"orgs": ["EX example 3"], "projects": ["shop 3", "blog"]})

    def test_an_organisations_address_is_its_home(self):
        out = run_node("""const read = h => { location.hash = h; return hashParts(); };
console.log(JSON.stringify([read("#example"), read("#example/shop"), read("#ex ample")]));""")
        self.assertEqual(out[0], {"name": "", "section": "home", "org": "example"})
        self.assertEqual(out[1], {"name": "example/shop", "section": ""})
        self.assertEqual(out[2], {"name": "", "section": ""})

    def test_people_and_plan_say_they_are_not_available_here_and_offer_nothing(self):
        # (0.145.3) a floor with no account service: two plain pages, nothing to press, nobody asked; and no reading needed
        for ready in (True, False):
            out = run_node("""const seen = {};
for (const s of ["people", "billing"]) { goSection(s); const all = els.panel.all();
  seen[s] = {head: all.find(n => n.className === "s-head").children.map(n => n.textContent), blocks: els.panel.children.length, controls: all.filter(n => ["a", "button", "input", "select"].includes(n.tag)).length,
    at: pushed[pushed.length - 1], here: els.sections.all().filter(n => n.attrs && n.attrs["aria-current"]).map(n => n.textContent), where: els.where.textContent}; }
console.log(JSON.stringify({seen, asked}));""", **{**EVERY, "ready": ready})
            self.assertEqual(out["seen"]["people"], {"head": ["People and roles", "Access is managed on GitHub."],
                                                     "blocks": 1, "controls": 0, "at": "#example/-/people", "here": [], "where": "example"})
            self.assertEqual(out["seen"]["billing"], {"head": ["Plan and billing", "No plan on this floor."],
                                                      "blocks": 1, "controls": 0, "at": "#example/-/billing", "here": [], "where": "example"})
            self.assertEqual(out["asked"], [])

    def test_an_organisations_two_pages_have_addresses_no_repository_can_take(self):
        out = run_node("""const read = h => { location.hash = h; return hashParts(); };
console.log(JSON.stringify([read("#example/-/people"), read("#example/-/billing"), read("#example/people"), read("#example/-/home"), read("#example/-/changes"), read("#example/shop/people"), read("#ex ample/-/people")]));""")
        self.assertEqual(out[0], {"name": "", "section": "people", "org": "example"})
        self.assertEqual(out[1], {"name": "", "section": "billing", "org": "example"})
        self.assertEqual(out[2], {"name": "example/people", "section": ""})                  # a repository called "people"
        self.assertEqual(out[4], {"name": "example/-", "section": "changes"})                # and one called "-"
        for other in (out[3], out[5], out[6]):
            self.assertEqual(other, {"name": "", "section": ""})

    def test_an_organisations_page_opens_from_its_address_and_goes_back_with_a_project_or_a_bare_repository(self):
        out = run_node(self.PICK + """const go = h => { location.hash = h; winOn.popstate(); return {org: name("org-pick"), section, head: head().slice(0, 2)}; };
showSection("floor"); const seen = [go("#northgate/-/people"), go("#example/-/billing")];
bare = "example/blog"; org = null; goSection("setup"); goSection("people"); const bareToo = {section, bare, at: pushed[pushed.length - 1], menu: menu()};
console.log(JSON.stringify({seen, bareToo, gone}));""", **EVERY, floors=[{"id": "example/shop"}, {"id": "northgate/storefront"}], repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["seen"], [{"org": "northgate", "section": "people", "head": ["People and roles", "Access is managed on GitHub."]}, {"org": "example", "section": "billing", "head": ["Plan and billing", "No plan on this floor."]}])
        self.assertEqual(out["bareToo"], {"section": "people", "bare": "example/blog", "at": "#example/-/people", "menu": ["example", "All projects 3", "blog", "Add factory"]})
        self.assertEqual(out["gone"], [])                                                     # nothing is reloaded for them

    def test_an_address_names_a_project_and_only_a_known_section(self):
        out = run_node("""const read = h => { location.hash = h; return hashParts(); };
console.log(JSON.stringify([read("#example/shop"), read("#example/shop/changes"), read("#example/shop/admin"), read("#example/shop/changes/x"), read("#%E0%A4%A")]));""")
        self.assertEqual(out, [{"name": "example/shop", "section": ""}, {"name": "example/shop", "section": "changes"},
                               {"name": "", "section": ""}, {"name": "", "section": ""}, {"name": "", "section": ""}])

    def test_a_repository_with_no_factory_has_an_address_that_names_no_project(self):
        out = run_node("""const read = h => { location.hash = h; return hashParts(); };
console.log(JSON.stringify([read("#example/blog/setup"), read("#example/../setup"), read("#example/blog/setup/x")]));""")
        self.assertEqual(out, [{"name": "", "section": "", "setup": "example/blog"}, {"name": "", "section": ""}, {"name": "", "section": ""}])

    def test_going_to_a_section_gives_it_an_address_and_closes_the_menu(self):
        out = run_node("""els.menu.onclick(); const open = document.body.classList.contains("menu-open");
goSection("settings"); goSection("settings"); goSection("nonsense");
console.log(JSON.stringify({open, shut: document.body.classList.contains("menu-open"), expanded: els.menu.attrs["aria-expanded"], pushed, section}));""", **EVERY)
        self.assertTrue(out["open"])
        self.assertFalse(out["shut"])
        self.assertEqual(out["expanded"], "false")
        self.assertEqual(out["pushed"][:1], ["#example/shop/settings"])                    # once: pressing it again adds no step to go back through
        self.assertEqual(out["section"], "floor")                                          # an unknown name shows the floor

    def test_a_new_reading_keeps_the_request_section_and_redraws_the_changes(self):
        out = run_node("""showSection("requests"); const before = els.panel.children[1]; freshSection(); const kept = els.panel.children[1] === before;
showSection("changes"); const t = els.panel.children[1]; state = {...state, open: state.open.slice(0, 1)}; freshSection();
console.log(JSON.stringify({kept, redrawn: els.panel.children[1] !== t, rows: els.panel.all().filter(n => n.tag === "tr").length - 1, asked}));""", **EVERY)
        self.assertTrue(out["kept"])
        self.assertTrue(out["redrawn"])
        self.assertEqual(out["rows"], 1)
        self.assertEqual(out["asked"], ["my-requests"])

    def test_nothing_is_drawn_before_the_floor_is_read(self):
        # Not set up, signed out, or GitHub refusing: the page is never "ready", so a section has nothing to draw from.
        out = run_node("""for (const s of SECTION_IDS) showSection(s); console.log(JSON.stringify({panel: els.panel.children.length, head: els.floorhead.children.length, asked}));""",
                       project="example/shop", state=None, shape=None, ready=False)
        self.assertEqual(out, {"panel": 0, "head": 0, "asked": []})

    def test_settings_and_releases_say_so_when_the_factory_file_names_nothing(self):
        out = run_node("""showSection("settings"); const s = els.panel.text();
showSection("releases"); const r = els.panel.text();
showSection("requests"); const q = els.panel.text();
showSection("changes"); const c = els.panel.text();
console.log(JSON.stringify({s, r, q, c}));""", project="example/shop", state={"open": []}, shape={"branch": "main", "merge_by_itself": "nothing"}, ready=True, askHidden=True)
        self.assertIn("No builder.", out["s"])
        self.assertIn("No release lines yet. Name one", out["r"])
        self.assertNotIn("Recent releases", out["r"])
        self.assertNotIn("Not set", out["s"])
        self.assertNotIn("None named", out["s"])
        self.assertIn("Sign in, or press “Refresh”.", out["q"])
        self.assertIn("No open changes.", out["c"])



@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class BeforeADecidingPress(unittest.TestCase):
    """What a person is told before (and after) a deciding press, through the page's own windows and confirm step."""

    def run_page(self, driver, access):
        page = "\n".join(function(n) for n in ("drawer", "openChange", "openRequest", "outOfBin", "openGate"))
        rules = PAGE[PAGE.index("const send = async"):PAGE.index("function openChange(")].replace('document.addEventListener("keydown"', 'void ("keydown"')
        script = HARNESS[:HARNESS.index("const SECTION_IDS")] + """
const el = (tag, cls, text) => { const n = new Node(tag); n.style = {}; if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
const add = (p, ...k) => { for (const x of k) if (x) p.append(x); return p; };
const els = {wins: new Node("div"), shade: new Node("div")}, document = {getElementById: id => els[id], addEventListener() {}}, window = {innerWidth: 1200};
const short = (s, n) => String(s).slice(0, n), plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
let nextPlace = null, deeper = false, sectionHost = null, past = null; const project = "example/shop", state = given.state, shape = given.shape, access = given.access;
const closeAll = () => els.wins.replaceChildren(), wins = () => els.wins.children, happenedAt = () => [], reveal = () => {}, watchFor = () => {}, closeWin = () => {}, lineNow = () => "held", openMerged = () => {};
let answer = null; const fetch = async () => answer();
const press = words => els.wins.all().find(n => n.tag === "button" && n.textContent === words);
const acts = () => (els.wins.all().find(n => n.className === "act") || new Node("div")).text();
""" + rules + page + "\n(async () => {\n" + driver + "\n})().catch(e => { console.error(e); process.exit(1); });"
        given = {"access": access, "state": STATE, "shape": {**SHAPE, "bin": {"label": "binned"}}}
        done = subprocess.run([NODE, "-e", "const given = " + json.dumps(given) + ";\n" + script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return json.loads(done.stdout)

    MAY = {"standing": "write", "login": "alice", "may": ["look", "decide"], "merge_kind": "squash"}

    def test_what_will_happen_is_said_first(self):
        out = self.run_page("""const said = {}, ready = state.open.find(c => c.number === 13);
const ask = (name, open, words) => { open(); press(words).click(); said[name] = acts(); };
ask("merge", () => openChange(ready), "Merge this change");
ask("back", () => openChange(ready), "Send back…");
ask("bin", () => openChange(ready), "Reject: send to the bin…");
ask("go", () => openRequest({number: 30, title: "A thing", start: false}, "requests"), "Give the go-ahead");
ask("out", () => openRequest({number: 31, title: "Old", kind: "by_hand"}, "the bin"), "Take out of the bin");
ask("release", () => openGate({id: "web"}, {gate: {holds_when: [], always_holds_when: []}}), "Release this change");
console.log(JSON.stringify(said));""", self.MAY)
        for name, lines in {
            "merge": ("Change #13 “Ready one”, by @edd is merged into “main” on GitHub, as @alice, squashed into one commit.", "Only the version shown: if it has changed, GitHub refuses."),
            "back": ("Your reason is posted on GitHub, as @alice.",),
            "bin": ("it gets the label “binned” on GitHub, as @alice, and your reason is posted on it.",),
            "go": ("gets the label “go” on GitHub, as @alice.", "The builder may then start on it, as it reads now."),
            "out": ("loses the label “binned” on GitHub, as @alice.",),
            "release": ("Line “web” is released on GitHub, as @alice.", "#9 “Tidy the footer”, and anything accepted since.", "Held because: #9 touches payments."),
        }.items():
            for line in lines:
                self.assertIn(line, out[name])

    def test_an_answer_that_never_came_is_said_as_not_known(self):
        out = self.run_page("""const said = [], ready = state.open.find(c => c.number === 13);
for (const how of [() => { throw new Error("lost"); }, () => ({ok: false, json: async () => ({error: "It may have been done.", not_known: true})}), () => ({ok: false, json: async () => ({error: "It has changed."})})]) {
  answer = how; openChange(ready); press("Merge this change").click(); press("Yes, merge").click(); await new Promise(r => setTimeout(r, 5)); said.push(acts());
}
console.log(JSON.stringify(said));""", self.MAY)
        self.assertEqual(out, ["Not known No answer: it may or may not be done. Look on GitHub before trying again.", "Not known It may have been done.", "Not done It has changed."])

    def test_what_to_do_on_github_is_said_only_to_somebody_who_can_do_it(self):
        driver = """const said = []; openRequest({number: 30, title: "A thing", start: false}, "requests"); said.push(els.wins.text().includes("Add the label “go” on GitHub."));
els.wins.replaceChildren(); openGate({id: "web"}, {gate: {holds_when: [], always_holds_when: []}}); said.push(els.wins.text().includes("Run its release workflow on GitHub and type “release”."));
console.log(JSON.stringify(said));"""
        self.assertEqual(self.run_page(driver, self.MAY), [False, False])                    # they have the button
        for standing in ("write", "admin"):
            self.assertEqual(self.run_page(driver, {"standing": standing, "may": ["look"]}), [True, True])
        for access in ({"standing": "read", "may": ["look"]}, {"standing": "none", "may": ["look"]}, {"standing": "admin", "archived": True, "may": ["look"]}):
            self.assertEqual(self.run_page(driver, access), [False, False], access)

    def test_merge_it_on_github_is_said_only_to_somebody_who_may(self):
        driver = """openChange(state.open.find(c => c.number === 13)); console.log(JSON.stringify([els.wins.text().includes("Merge it on GitHub."), !!press("Merge this change")]));"""
        self.assertEqual(self.run_page(driver, self.MAY), [False, True])
        for standing in ("write", "admin"):
            self.assertEqual(self.run_page(driver, {"standing": standing, "may": ["look"]}), [True, False])
        for access in ({"standing": "read", "may": ["look"]}, {"standing": "none", "may": ["look"]}, {"standing": "admin", "archived": True, "may": ["look"]}):
            self.assertEqual(self.run_page(driver, access), [False, False], access)


if __name__ == "__main__":
    unittest.main()
