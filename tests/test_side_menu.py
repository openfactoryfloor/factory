"""The menu, in and out, and a person's own settings (0.160.45): run as the page has them."""
import json
import re
import subprocess
import unittest

from test_floor_shell import EVERY, NODE, PAGE, function, run_node


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class InAndOut(unittest.TestCase):
    def rail(self, phone=False, narrow=False, tight=False, kept=None, broken=False):
        code = PAGE[PAGE.index("const PHONE = "):PAGE.index("// The menu over a phone's page")]
        given = {"phone": phone, "narrow": narrow, "tight": tight, "kept": kept or {}, "broken": broken}
        script = "const given = " + json.dumps(given) + """;
const classes = {}, attrs = {}, button = {setAttribute: (k, v) => { attrs[k] = v; }};
const window = {matchMedia: q => ({matches: q.includes("760") ? given.phone : given.narrow})};
const document = {getElementById: () => button, body: {classList: {toggle: (c, on) => { classes[c] = on; }}}};
const localStorage = {getItem: k => { if (given.broken) throw new Error("kept nowhere"); return given.kept[k] ? JSON.stringify(given.kept[k]) : null; }};
""" + code + "\nrailTight = given.tight; railNow(); console.log(JSON.stringify([classes['rail-in'], attrs['aria-expanded'], button.title]));"
        done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    def test_it_begins_open_where_there_is_room_and_as_the_rail_where_there_is_not(self):
        self.assertEqual(self.rail(), [False, "true", "Collapse"])
        self.assertEqual(self.rail(narrow=True), [True, "false", "Expand"])
        self.assertEqual(self.rail(tight=True), [True, "false", "Expand"])
        self.assertEqual(self.rail(narrow=True, broken=True), [True, "false", "Expand"])      # a browser that keeps nothing

    def test_what_the_person_chose_wins_for_that_width_and_a_phone_has_no_rail(self):
        self.assertEqual(self.rail(kept={"factory.menu": {"wide": "in"}})[0], True)
        self.assertEqual(self.rail(tight=True, kept={"factory.menu": {"wide": "out"}})[0], False)
        self.assertEqual(self.rail(narrow=True, kept={"factory.menu": {"narrow": "out"}})[0], False)
        self.assertEqual(self.rail(narrow=True, kept={"factory.menu": {"wide": "out"}})[0], True)       # the wide window's choice is its own
        self.assertEqual(self.rail(phone=True, narrow=True, kept={"factory.menu": {"narrow": "in"}}), [False, "true", "Close"])


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class TheirOwnSettings(unittest.TestCase):
    def test_it_has_an_address_of_its_own_with_a_project_or_none_and_every_entry_has_an_icon(self):
        drawn = "globalThis.drawMine = panel => panel.append(el('p', null, 'mine'));\n"
        for given in (EVERY, {"project": None, "ready": False}):
            out = run_node(drawn + """const read = h => { location.hash = h; return hashParts(); };
goSection("me"); const at = section; freshSection();
console.log(JSON.stringify({at, still: section, pushed, panel: els.panel.text(), read: read("#/settings"), agents: read("#/agents"),
  icons: els.sections.all().filter(n => n.tag === "a").every(a => a.title && a.querySelector("svg"))}));""", **given)
            self.assertEqual((out["at"], out["still"], out["pushed"], out["panel"]), ("me", "me", ["#/settings"], "mine"))
            self.assertEqual(out["read"], {"name": "", "section": "me"})
            self.assertTrue(out["agents"]["agents"])
            self.assertTrue(out["icons"])

    def test_the_account_menu_holds_settings_and_sign_out_and_no_more(self):
        menu = PAGE[PAGE.index('<div id="acct-pop"'):PAGE.index("</nav>")]
        self.assertNotIn("<select", menu)
        self.assertEqual(re.findall(r'menuItem\(el\("button", null, "([^"]+)"\)', PAGE), ["Settings", "Sign out"])
        self.assertIn('<section id="appearance" class="s-card"><h3>Appearance</h3>', PAGE)

    def test_a_new_reading_never_draws_it_again(self):
        # A key being pasted, or an agent's key shown once, must not go unread.
        fresh = function("freshSection")
        self.assertLess(fresh.index('if (section === "me") { listSections(); return; }'), fresh.index("drawnSection"))
        self.assertIn("if (was && was.dataset.known === known) return;", function("drawMine"))

    def test_get_a_key_is_the_providers_own_documented_page_in_a_new_tab_wherever_a_key_is_asked_for(self):
        self.assertIn('anthropic: {name: "Anthropic", get: "https://platform.claude.com/keys/api-keys"}', PAGE)      # as platform.claude.com/docs/en/get-api-key names it
        link = function("getKey")
        for need in ('a.href = KEY_KIND[KEY_NEW].get', 'a.target = "_blank"', 'a.rel = "noopener noreferrer"'):
            self.assertIn(need, link)
        self.assertIn("getKey()", function("keyRow"))                              # the field itself: personal, project and organisation
        self.assertIn("getKey()", function("needsKey"))
        self.assertNotIn("openMyKey", PAGE)                                        # the window it opened is gone: Settings has the key


if __name__ == "__main__":
    unittest.main()
