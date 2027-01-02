"""The factory floor app's request for a star on GitHub (27 December 2026): one small card in the page's own flow, below
the floor and above the foot, so it never covers the drawn floor or any button; never shown while a sign-in card (or the
"no floor", "looking" or "not set up" card) is; a plain link, nothing fetched; dismissed, remembered in this browser only."""
import pathlib
import re
import unittest

PAGE = (pathlib.Path(__file__).resolve().parent.parent / "factory" / "app_page.html").read_text(encoding="utf-8")


class TheCard(unittest.TestCase):
    def card(self):
        return re.search(r'<aside id="star"[^>]*>.*?</aside>', PAGE, re.S).group(0)

    def test_the_words_the_plain_link_and_its_target(self):
        card = self.card()
        self.assertIn('<a href="https://github.com/openfactoryfloor/factory" target="_blank" '
                      'rel="noopener noreferrer">★ Star us on GitHub</a>', card)
        self.assertIn('<button id="star-dismiss" type="button" aria-label="Dismiss">✕</button>', card)
        self.assertEqual(re.findall(r'href="([^"]+)"', card), ["https://github.com/openfactoryfloor/factory"])
        self.assertNotIn("<img", card)
        self.assertNotIn("<script", card)

    def test_hidden_until_the_page_has_read_whether_it_was_dismissed(self):
        self.assertTrue(self.card().startswith('<aside id="star" class="star" hidden'))

    def test_never_on_sign_in_or_the_other_cards(self):
        for card in ("signin", "nofloor", "looking", "notsetup"):
            self.assertIn(f"#{card}:not([hidden]) ~ #star", PAGE)
            self.assertLess(PAGE.index(f'<section id="{card}"'), PAGE.index('<aside id="star"'))     # (a later sibling, so the rule applies)

    def test_only_on_the_floor_itself(self):
        self.assertIn('body:not([data-section="floor"]) #star,', PAGE)      # (0.150.0) never under a page with little on it

    def test_in_the_flow_below_the_floor_never_over_it(self):
        self.assertLess(PAGE.index('<div id="stage">'), PAGE.index('<aside id="star"'))
        rules = re.search(r"#star \{[^}]*\}", PAGE).group(0)
        for never in ("position", "z-index", "fixed", "absolute", "sticky"):
            self.assertNotIn(never, rules)

    def test_dismissed_it_is_remembered_in_this_browser_only_and_never_breaks_the_page(self):
        script = PAGE[PAGE.index("a request for a star"):PAGE.index("the drawer")]
        self.assertIn('try { gone = localStorage.getItem(STAR_KEY) === "dismissed"; } catch (e)', script)
        self.assertIn('try { localStorage.setItem(STAR_KEY, "dismissed"); } catch (e)', script)
        self.assertNotIn("fetch(", script)
        self.assertNotIn("cookie", script)


class WhatThePrivacyNoticeSays(unittest.TestCase):
    """The privacy notice lists what the factory floor keeps in the browser: that list must be every key the page keeps."""

    def test_every_key_the_page_keeps_is_one_the_notice_names(self):
        kept = set(re.findall(r'localStorage\.setItem\(("[^"]+"|[A-Z_]+)', PAGE))
        names = {k.strip('"') if k.startswith('"') else re.search(k + r' = "([^"]+)"', PAGE).group(1) for k in kept}
        # how the page looks; what was folded open; which project's floor; whether it reads again by itself; a dismissed request
        self.assertEqual(names, {"factory.theme", "factory.folds", "factory.floor", "factory.refresh", "factory.star", "factory.menu"})
        briefly = set(re.findall(r'briefly\("([^"]+)", ', PAGE))
        self.assertEqual(briefly, {"factory.left", "factory.ended"})       # (for the tab's life only: why it left a project or signed you out)
        self.assertIn("sessionStorage.setItem(key, value)", PAGE)
        self.assertEqual(PAGE.count("localStorage.setItem("), 6)


if __name__ == "__main__":
    unittest.main()
