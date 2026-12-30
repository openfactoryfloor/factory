"""The floor's menu down the left and its one working area (from 0.138.0).

What it promises:
- six sections, each with its own address (#OWNER/REPO/SECTION), the back button working, and only known sections accepted;
- each section laid out for its job (the approved picture), from what the floor already reads;
- what the pop-up windows did is still reachable from a section, through the same functions and so the same checks:
  Requests is today's request window (showAsk) in two columns; Changes opens each change's window (openChange), where
  the deciding buttons and their checks live; Releases opens the gate's window (openGate) to release; Numbers and cost
  asks for the cost report (showCost) only when it is opened;
- Project settings is read only: nothing in it writes, and it is made from the factory file's shape as text;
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
                                  ("setup", "Set up the factory", "sectionSetup")])      # (0.144.0) a repository with no factory: its one entry, never in an address's section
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
        self.assertRegex(PAGE, r"@media \(max-width: ?1100px\)[^@]*#rail \{[^}]*transform")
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
        for part in ('id="reading-line"', 'id="asof"', 'id="auto-on"', 'id="refresh"', 'id="badge"', 'id="login"', 'id="who"', 'id="acct"', 'id="acct-pop" hidden', 'id="signout-place"', 'id="theme"', 'id="foot-out"'):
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
        self.assertEqual(got[0], "The factory does not merge by itself.")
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
let floors = given.floors || [], me = given.me || null, access = null, repos = given.repos || null, bare = given.bare || null, reposWhy = given.reposWhy || "";
const LOOK_AGAIN_MS = 60000; let lookedAgain = given.lookedAgain || 0; const lookAgainPressed = []; function lookAgain() { lookAgainPressed.push(1); } const gone = []; function goToFloor(id) { gone.push(id); }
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
let deeper = false; const asked = [];
function drawer(title, rows) { const d = el(sectionHost && !deeper ? "section" : "aside", "win"); d.append(el("h3", null, title)); if (sectionHost && !deeper) sectionHost.append(d); return d; }
function closeAll() {}
let pickerSeq = 0;
function showAsk() { asked.push("my-requests"); const d = drawer("Request a change", []); d.append(el("div", "ask-top"), el("div", "act"), el("div", "talk"), el("div", "list", "Your requests")); return d; }
function showCost() { asked.push("cost"); return drawer("What this factory cost to run", []); }
function lineNow(id) { return "nothing held on " + id; }
const opened = [];
function openChange(c) { opened.push(["change", c.number]); }
function openGate(line, st) { opened.push(["gate", line.id]); }
const short = (s, n) => String(s).slice(0, n);
const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
"""


def run_node(driver, **given):
    shared = PAGE[PAGE.index("const OWNER = "):PAGE.index("\n", PAGE.index("const OWNER = "))] + "\n" \
        + PAGE[PAGE.index("const orgNow = "):PAGE.index("function waitingOf(")] + function("waitingOf") \
        + PAGE[PAGE.index("const waitingTotal = "):PAGE.index("\n", PAGE.index("const waitingTotal = "))] + "\n"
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
        self.assertEqual(out["seen"]["changes"], ["example / shop", "Changes", "Every open change on this project, whoever made it, and what it is waiting for."])
        self.assertEqual({k: v[1] for k, v in out["seen"].items()}, {"floor": "Floor", "requests": "Requests", "changes": "Changes", "releases": "Releases",
                                                                     "numbers": "Numbers and cost", "settings": "Project settings"})
        self.assertEqual(out["links"], 11)                                 # (0.145.3) the organisation's heading and its three, the project's heading and its six
        self.assertEqual(out["asked"], ["my-requests"])                    # the person's requests, when Requests opens; never the cost

    def test_changes_are_a_table_with_who_made_each_its_pill_and_the_action_that_fits(self):
        out = run_node("""showSection("changes"); const rows = els.panel.all().filter(n => n.tag === "tr").slice(1);
const table = rows.map(r => [r.children[0].text(), r.children[1].text(), r.children[2].children[0].className, r.children[2].text(), r.children[3].text()]);
for (const r of rows) r.children[3].children[0].click();
console.log(JSON.stringify({table, opened}));""", **EVERY)
        self.assertEqual(out["table"], [
            ["Ready one #13", "The builder, for priya", "pill go", "Ready to merge", "Merge"],                 # opened with a person's token, the builder's mark on it
            ["Risky one #14", "sam", "pill wait", "Needs your review", "Review"],
            ["Ready, untested #18", "sam", "pill idle", "Passed review; no test result", "See"],        # weeks old, its checks never reported: not "being tested"
            ["Clashes #17", "sam", "pill stop", "Doesn't fit: bring it up to date", "See"],
            ["Failing #16", "Built for lee", "pill stop", "Sent back: tests fail", "See"],                  # the marks without the builder's own: only whom for
            ["Merging alone #15", "sam", "pill go", "Merging by itself", "See"],
            ["Add a <b>thing</b> #12", "alice", "pill idle", "Waiting for review", "See"]])     # their words passed on as text; the report's word, not "being tested"
        self.assertEqual(out["opened"], [["change", n] for n in (13, 14, 18, 17, 16, 15, 12)])

    def test_the_floor_says_what_waits_for_you_and_each_row_goes_to_its_section(self):
        out = run_node("""showSection("floor"); const rows = els.waiting.all().filter(n => n.className === "s-row");
const said = rows.map(r => r.children[0].text()); const where = [];
for (const r of rows) { r.children[2].click(); where.push(section); }
const counts = els.sections.children.map(li => li.text());
console.log(JSON.stringify({said, where, counts, pushed}));""", **EVERY)
        self.assertEqual(out["said"], ["1 change is ready to merge #13", "1 change needs a person's review #14", "A release is held on “web” #9 touches payments"])
        self.assertEqual(out["where"], ["changes", "changes", "releases"])
        self.assertEqual(out["counts"], ["example", "All projects 3", "People and roles", "Plan and billing", "shop", "Floor", "Requests", "Changes 2", "Releases 1", "Numbers and cost", "Project settings"])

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
        self.assertEqual(out["tiles"], ["Machine minutes per merged change at least 11 38 minutes tied to no change", "Send-backs per change 0.4 recorded send-backs only",
                                        "Undone later 1 of 23 23 changes merged in these days", "Builder's changes merged untouched None no change the builder built was merged in these days"])
        self.assertEqual(out["asked"], [])                                          # drawing it asks nothing

    def test_where_the_minutes_went_is_asked_only_when_pressed(self):
        out = run_node("""showSection("numbers"); const drawn = asked.length;
freshSection(); const fresh = asked.length;
location.hash = "#example/shop/numbers"; showSection(hashParts().section); const byAddress = asked.length;
showSection("floor"); showSection("numbers"); const back = asked.length;
project = "example/other"; freshSection(); const other = asked.length;
const button = els.panel.all().find(n => n.tag === "button" && n.textContent === "Work out where the minutes went"); button.click();
const titles = els.panel.all().filter(n => n.tag === "h3").map(n => n.textContent);
console.log(JSON.stringify({drawn, fresh, byAddress, back, other, pressed: asked, titles}));""", **EVERY)
        self.assertEqual([out[k] for k in ("drawn", "fresh", "byAddress", "back", "other")], [0, 0, 0, 0, 0])
        self.assertEqual(out["pressed"], ["cost"])
        self.assertEqual(out["titles"].count("Where the minutes went"), 1)                    # the report in the button's place

    def test_numbers_without_the_cost_button_ask_nothing(self):
        out = run_node("""showSection("numbers"); console.log(JSON.stringify({asked}));""", **EVERY, costHidden=True)
        self.assertEqual(out["asked"], [])

    def test_requests_are_two_columns_and_say_only_the_persons_own_are_shown(self):
        out = run_node("""showSection("requests"); const two = els.panel.all().find(n => n.className === "s-two");
console.log(JSON.stringify(two.children.map(c => c.children.map(k => k.tag + ":" + (k.className || "") + ":" + (k.textContent || "")))));""", **EVERY)
        self.assertEqual(out[0][:3], ["h3::New request", "div:act:", "div:ask-top:"])       # the fields first, how it is handled below them
        self.assertEqual(out[1][0], "h3::Your requests")
        self.assertIn("Only your own, for now.", out[1][1])
        self.assertEqual(out[1][2], "div:list:Your requests")                      # today's list itself, moved, not copied

    def test_settings_are_read_from_the_factory_file(self):
        out = run_node("""showSection("settings"); const on = els.panel.all().filter(n => n.className === "s-opt on").map(n => n.text());
console.log(JSON.stringify({on, text: els.panel.text(), buttons: els.panel.all().filter(n => n.tag === "button").length}));""", **EVERY)
        self.assertEqual(len(out["on"]), 1)
        self.assertIn("Ordinary changes (this project)", out["on"][0])
        for said in ("npm test", "/, /checkout", "api/billing/**", "payments (moves money)", "web: releases by itself unless held"):
            self.assertIn(said, out["text"])
        self.assertEqual(out["buttons"], 0)

    def test_all_projects_shows_each_of_the_organisations_projects_from_what_the_server_held(self):
        floors = [{"id": "example/shop"}, {"id": "example/blog", "summary": {"merge": 2, "review": 1, "held": 0, "building": 1, "last": "2026-01-16T11:00:00Z", "as_of": "2026-01-16T12:00:00Z"}},
                  {"id": "example/docs", "summary": {"merge": 0, "review": 0, "held": 0, "building": 0, "last": None}}, {"id": "example/new"}, {"id": "other/site", "summary": {"merge": 5, "review": 0, "held": 0, "building": 0}}]
        out = run_node("""showSection("home"); const head = els.panel.all().find(n => n.className === "s-head").children.map(n => n.textContent);
const rows = els.panel.all().filter(n => n.className === "s-row").map(r => [r.children[0].text(), r.children[1].text()]);
const buttons = els.panel.all().filter(n => n.tag === "button"); buttons[1].click(); buttons[0].click();
console.log(JSON.stringify({head, rows, gone, section, pushed}));""", **EVERY, floors=floors, me={"login": "Example"})
        self.assertEqual(out["head"], ["Your own repositories", "example (you)", "4 projects. 6 things are waiting for a person."])      # for any person: not "you"
        self.assertEqual([r[0].split(" ")[0] for r in out["rows"]], ["shop", "blog", "docs", "new"])          # only this organisation's: not other/site
        self.assertTrue(out["rows"][1][0].endswith(" ago"), out["rows"][1][0])                 # how old its counts are
        self.assertIn("· read ", out["rows"][1][0])
        self.assertTrue(out["rows"][1][1].startswith("2 to merge 1 needs a person's review 1 being built these counts are from "), out["rows"][1][1])
        self.assertTrue(out["rows"][1][1].endswith(" ago: open it to read again"), out["rows"][1][1])     # older than a day: said plainly
        self.assertEqual(out["rows"][2], ["docs no activity in these days", "Nothing waiting"])
        self.assertEqual(out["rows"][3], ["new not read here yet", "Not read yet"])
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
choose("org-pick", "someone"); const own = {orgs: name("org-pick"), project: name("project-pick"), list: options("project-pick"), head: head(), menu: menu(), rows: els.panel.all().filter(n => n.className === "s-row").map(r => r.text()), noProject: document.body.classList.contains("no-project")};
console.log(JSON.stringify({orgs, projects, own, foot, footName}));""", **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["orgs"], ["EX example 3", "NO northgate", "SO someone (you)", "Connect another"])      # short enough not to wrap in the rail
        self.assertEqual(out["foot"], ["https://github.com/apps/factory-floor/installations/new"])
        self.assertEqual(out["footName"], "Connect another organisation")                     # the full words, as its accessible name     # a plain link, pressed by the person: never a jump made by the page      # their own account last, then the way to connect another
        self.assertEqual(out["projects"], ["shop 3", "blog · no factory yet"])                  # set up first; the rest say why
        self.assertEqual((out["own"]["orgs"], out["own"]["project"]), ("someone (you)", "Choose a project"))
        self.assertEqual(out["own"]["list"], ["notes · no factory yet", "Connect this account"])      # the picker's last entry: the way to add it
        self.assertEqual(out["own"]["head"][:2], ["Your own repositories", "someone (you)"])
        self.assertEqual(out["own"]["rows"], ["notes Private repository No factory yet Set it up"])
        self.assertEqual(out["own"]["menu"], ["someone", "All projects", "People and roles", "Plan and billing"])
        self.assertTrue(out["own"]["noProject"])                                               # the foot says nothing of the last project

    def test_choosing_a_repository_with_no_factory_shows_set_up_and_the_menu_has_only_that(self):
        floors = [{"id": "example/shop"}, {"id": "northgate/storefront"}]
        out = run_node(self.PICK + """showSection("floor");
choose("project-pick", "example/blog");
const there = {org: name("org-pick"), project: name("project-pick"), menu: menu(), head: head(), section, pushed: pushed.slice(), text: els.panel.text(),
  link: (els.panel.all().find(n => n.className === "s-go") || {}).href, noProject: document.body.classList.contains("no-project")};
choose("org-pick", "northgate");
const after = {org: name("org-pick"), project: name("project-pick"), menu: menu(), section, bare};
choose("project-pick", "northgate/docs"); const docs = {org: name("org-pick"), project: name("project-pick"), section};
choose("project-pick", "northgate/storefront");
console.log(JSON.stringify({there, after, docs, gone}));""", **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        t = out["there"]
        self.assertEqual((t["org"], t["project"]), ("example", "blog"))      # both pickers say where you are
        self.assertEqual(t["menu"], ["example", "All projects 3", "People and roles", "Plan and billing", "blog", "Set up the factory"])  # only that item (the 3: what waits on the shop), until it is set up
        self.assertEqual(t["head"], ["example / blog", "Set up the factory", "This project has no factory yet. Setting one up takes about a minute, and nothing changes in the project until you merge the one change that adds it."])
        self.assertEqual((t["section"], t["pushed"][-1]), ("setup", "#example/blog/setup"))      # an address of its own, naming no project
        self.assertEqual(t["link"], "https://account.example.com/setup?repository=example%2Fblog")    # handed over, the repository a hint only
        self.assertIn("Goes to account.example.com", t["text"])                              # where it goes, said before the person leaves
        self.assertTrue(t["noProject"])
        self.assertEqual(out["after"], {"org": "northgate", "project": "Choose a project", "menu": ["northgate", "All projects", "People and roles", "Plan and billing"], "section": "home", "bare": None})
        self.assertEqual(out["docs"], {"org": "northgate", "project": "docs", "section": "setup"})      # another with no factory: both follow again
        self.assertEqual(out["gone"], ["northgate/storefront"])                               # one with a factory: its floor

    def test_back_to_a_repository_with_no_factory_is_shown_in_place_and_reloads_nothing(self):
        floors = [{"id": "example/shop"}, {"id": "northgate/storefront"}]
        out = run_node(self.PICK + """showSection("floor");
choose("project-pick", "example/blog"); choose("org-pick", "northgate");
const go = h => { location.hash = h; winOn.popstate(); return {org: name("org-pick"), project: name("project-pick"), section, menu: menu(), named: hashParts().name}; };
console.log(JSON.stringify({back: go("#example/blog/setup"), project: go("#example/shop"), again: go("#example/blog/setup"), gone}));""",
                       **EVERY, floors=floors, repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["back"], {"org": "example", "project": "blog", "section": "setup", "menu": ["example", "All projects 3", "People and roles", "Plan and billing", "blog", "Set up the factory"], "named": ""})
        self.assertEqual(out["project"]["section"], "floor")
        self.assertEqual(out["project"]["project"], "shop")
        self.assertEqual(out["again"]["section"], "setup")
        self.assertEqual(out["gone"], [])                     # nothing reloaded: the page's hashchange reloads only for a project named (named() is "" here)

    def test_set_up_without_an_account_service_shows_the_steps_and_a_fixed_list_says_so(self):
        repos = {**self.REPOS, "kind": "list", "guide": "https://openfactoryfloor.org/guides/setup/", "set_up": None, "connect": None,
                 "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop"}, {"id": "example/blog", "public": False, "factory": "not_listed"}]}
        out = run_node(self.PICK + """showSection("floor"); const list = options("project-pick"), orgs = options("org-pick");
choose("project-pick", "example/blog");
console.log(JSON.stringify({list, orgs, head: head(), text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href])}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["list"], ["shop 3", "blog · not on this floor's list"])
        self.assertEqual(out["orgs"][-1], "To connect another organisation, install the factory's GitHub App on it.")      # no slug: the plain sentence, never a broken link
        self.assertIn("is not one of them", out["head"][2])
        self.assertIn("Have it added to this floor", out["text"])
        self.assertEqual(out["links"], [["Read the setup guide", "https://openfactoryfloor.org/guides/setup/"]])
        self.assertNotIn("Set it up", [l[0] for l in out["links"]])

    def test_their_own_account_without_the_app_says_so_in_one_line_with_connect_it(self):
        repos = {**self.REPOS, "accounts": ["example"]}
        out = run_node(self.PICK + """org = "someone"; showSection("home");
console.log(JSON.stringify({text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href]), orgs: options("org-pick")}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("The factory's GitHub App is not installed on your account yet", out["text"])
        self.assertEqual(out["links"], [["Connect this account", "https://github.com/apps/factory-floor/installations/new"]])
        self.assertIn("SO someone (you)", out["orgs"])                                         # always there, even with nothing set up

    def test_a_long_list_has_a_search_box_in_all_projects_and_in_the_picker(self):
        many = [{"id": f"example/r{i:02d}", "public": False, "factory": "none"} for i in range(20)]
        repos = {**self.REPOS, "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop"}] + many}
        out = run_node(self.PICK + """showSection("home");
const find = els.panel.all().find(n => n.className === "s-find"); find.value = "r1"; find.oninput();
const shown = els.panel.all().filter(n => n.className === "s-row" && !n.hidden).map(n => n.children[0].children.length ? n.children[0].textContent : "");
const box = els["project-pick"].all().find(n => n.className === "pick-search").children[0]; box.value = "R0"; box.oninput();
const picked = els["project-pick"].all().filter(n => (n.className || "").startsWith("pick-option") && !n.hidden).map(n => n.dataset.id);
console.log(JSON.stringify({shown, picked, rows: els.panel.all().filter(n => n.className === "s-row").length}));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["rows"], 21)
        self.assertEqual(out["shown"], [f"r1{i}" for i in range(10)])
        self.assertEqual(out["picked"], [f"example/r0{i}" for i in range(10)])

    def test_each_row_says_public_or_private_and_when_it_last_changed_from_the_listing_itself(self):
        now = "new Date().toISOString()"
        repos = {**self.REPOS, "repositories": [{"id": "example/shop", "public": True, "factory": "here", "project": "example/shop", "pushed": "2026-01-15T12:00:00Z"},
                                                {"id": "example/blog", "public": False, "factory": "none", "pushed": "2026-01-14T12:00:00Z"}, {"id": "example/old", "public": True, "factory": "none"}]}
        out = run_node(self.PICK + """showSection("home"); console.log(JSON.stringify(els.panel.all().filter(n => n.className === "s-row").map(r => r.children[0].text())));""",
                       **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertTrue(out[0].startswith("shop Public · "), out[0])
        self.assertRegex(out[1], r"^blog Private · last activity \S+ \S+ ago$")
        self.assertEqual(out[2], "old Public repository")                                   # GitHub gave no time: nothing made up

    # (0.145.1) The list never leaves the person guessing why it holds what it does.
    WHY = """showSection("home"); const card = els.panel.children[1];
console.log(JSON.stringify({text: els.panel.text(), links: els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href]),
  again: (els.panel.all().find(n => n.tag === "button" && n.textContent === "Look again") || {attrs: {}}).attrs["aria-disabled"] || null,
  press: (() => { const b = els.panel.all().find(n => n.tag === "button" && n.textContent === "Look again"); if (b) b.onclick(); return lookAgainPressed.length; })()}));"""

    def test_selected_repositories_only_says_how_many_and_where_to_choose(self):
        repos = {**self.REPOS, "as_of": 30, "installations": [{"account": "example", "selected": True, "count": 2, "settings": "https://github.com/organizations/example/settings/installations/7"},
                                                               {"account": "northgate", "selected": False, "count": 2}]}
        out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("The factory can see 2 of this account's repositories.", out["text"])
        self.assertEqual(out["links"], [["Add repositories not shown here", "https://github.com/organizations/example/settings/installations/7"]])
        self.assertIn("GitHub asks which repositories the factory may see. Come back and press Look again.", out["text"])
        self.assertIn("Listed from GitHub just now.", out["text"])
        self.assertEqual((out["again"], out["press"]), (None, 1))                          # pressed by the person: it asks again
        # "all": nothing said; a settings page not of GitHub's own form is never linked
        for seat, said, links in (({"account": "example", "selected": False, "count": 2}, False, []),
                                  ({"account": "example", "selected": True, "count": 2, "settings": "https://evil.example/settings/installations/7"}, True, [])):
            out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos={**repos, "installations": [seat]}, me={"login": "someone", "sign_in": True, "signed_in": True})
            self.assertEqual("of this account's repositories" in out["text"], said)
            self.assertEqual(out["links"], links)

    def test_the_button_to_add_repositories_is_under_the_list_and_last_in_the_picker_and_absent_where_all_are_given(self):
        # (0.145.1, the owner's word) "Add repositories not shown here", to that installation's own settings on GitHub, in a new tab
        drive = """showSection("home");
const under = els.panel.all().filter(n => n.tag === "a").map(n => [n.textContent, n.href, n.target || null]);
const foot = els["project-pick"].all().filter(n => n.tag === "a").map(n => [n.textContent, n.href, n.target || null]);
const footName = (els["project-pick"].all().find(n => n.tag === "a") || {attrs: {}}).attrs["aria-label"] || null;
console.log(JSON.stringify({under, foot, footName, text: els.panel.text()}));"""
        page = "https://github.com/settings/installations/9"
        for seat, want in (({"account": "example", "selected": True, "count": 2, "settings": page}, [["Add repositories not shown here", page, "_blank"]]),
                           ({"account": "example", "selected": False, "count": 2, "settings": page}, [])):
            out = run_node(drive, **EVERY, floors=[{"id": "example/shop"}], repos={**self.REPOS, "installations": [seat]}, me={"login": "someone", "sign_in": True, "signed_in": True})
            self.assertEqual(out["under"], want)
            self.assertEqual(out["foot"], [["Add repositories", page, "_blank"]] if want else [])      # the picker's last entry: the same, in words that fit the rail
            self.assertEqual(out["footName"], "Add repositories not shown here" if want else None)
            self.assertIn("Look again", out["text"])                                      # beside it, either way
            self.assertEqual("Come back and press Look again." in out["text"], bool(want))

    def test_an_account_without_the_app_says_what_to_do_with_or_without_the_slug(self):
        repos = {**self.REPOS, "accounts": ["example"], "connect": None}
        out = run_node("org = 'someone';" + self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("The factory's GitHub App is not installed on your account yet", out["text"])
        self.assertIn("To connect this account, install the factory's GitHub App on it, on GitHub.", out["text"])      # no slug: the words alone
        out = run_node("org = 'northgate';" + self.WHY, **EVERY, floors=[{"id": "example/shop"}, {"id": "northgate/storefront"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertIn("The factory's GitHub App is not installed on northgate", out["text"])
        self.assertIn("Somebody who can administer northgate on GitHub installs it there", out["text"])

    def test_a_list_cut_short_says_so_and_look_again_waits_a_minute(self):
        repos = {**self.REPOS, "more": True, "as_of": 400}
        out = run_node(self.WHY, **EVERY, floors=[{"id": "example/shop"}], repos=repos, me={"login": "someone", "sign_in": True, "signed_in": True}, lookedAgain=10 ** 13)
        self.assertIn("Showing the first 5 repositories GitHub listed for you", out["text"])
        self.assertIn("Listed from GitHub 7 minutes ago.", out["text"])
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
            self.assertEqual(out["seen"]["people"], {"head": ["example", "People and roles", "Not available on this floor. Who can use it is decided by access to the projects on GitHub."],
                                                     "blocks": 1, "controls": 0, "at": "#example/-/people", "here": ["People and roles"], "where": "example"})
            self.assertEqual(out["seen"]["billing"], {"head": ["example", "Plan and billing", "Not available on this floor. There is no plan here to manage."],
                                                      "blocks": 1, "controls": 0, "at": "#example/-/billing", "here": ["Plan and billing"], "where": "example"})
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
choose("project-pick", "example/blog"); goSection("people"); const bareToo = {section, bare, at: pushed[pushed.length - 1], menu: menu()};
console.log(JSON.stringify({seen, bareToo, gone}));""", **EVERY, floors=[{"id": "example/shop"}, {"id": "northgate/storefront"}], repos=self.REPOS, me={"login": "someone", "sign_in": True, "signed_in": True})
        self.assertEqual(out["seen"], [{"org": "northgate", "section": "people", "head": ["northgate", "People and roles"]}, {"org": "example", "section": "billing", "head": ["example", "Plan and billing"]}])
        self.assertEqual(out["bareToo"], {"section": "people", "bare": "example/blog", "at": "#example/-/people", "menu": ["example", "All projects 3", "People and roles", "Plan and billing", "blog", "Set up the factory"]})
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
        self.assertIn("This factory names no builder.", out["s"])
        self.assertIn("This factory names no release lines yet.", out["r"])
        self.assertIn("Not here", out["q"])
        self.assertIn("No change is open.", out["c"])


if __name__ == "__main__":
    unittest.main()
