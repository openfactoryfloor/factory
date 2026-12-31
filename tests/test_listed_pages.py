"""A listed floor's listing a page at a time (since 0.101.0): no fixed limit on how many of a person's projects are
shown or opened. The repositories GitHub says the person can reach (the candidates, a hint) are walked in GitHub's
order from where the last page stopped; each is held to the store's list and each served one asked about with the
person's own access, exactly as before. A project asked for by name is asked about on its own, but only when it is a
candidate. The list can still only withhold; every "not found" is the same; "cannot tell" is 503 and signs nobody
out; and a sign-out rests only on a definite none.

Each floor is started by the real app.build from its settings, with a made-up GitHub and a made-up AWS
(tests/test_listed.py)."""
import json
import pathlib
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_listed as tl  # noqa: E402
import test_on_lambda as lam  # noqa: E402
from factory import app, served  # noqa: E402

NOT_HERE = tl.NOT_HERE


def ids(said):
    return [one["id"] for one in said[1]["projects"]]


class Paged:
    """A listed floor whose person can reach `count` repositories (`many/rNNNN`, numbers 5000 up), in GitHub's order;
    `served` the places of those with records; `let_in` the places GitHub lets the person in to (at the floor's
    level: write); every other served one they may only read, which the floor does not let them in on."""

    def __init__(self, test, count, served_at=None, let_in=None):
        self.floor = tl.Floor(test, records=False)
        gh = self.floor.gh
        self.names = [f"many/r{n:04d}" for n in range(count)]
        served_at = range(count) if served_at is None else served_at
        let_in = set(range(count) if let_in is None else let_in)
        for n, name in enumerate(self.names):
            gh.repos[name] = {"id": 5000 + n, "private": False}
            gh.rights[name] = tl.WRITE if n in let_in else tl.READ
        for n in served_at:
            self.floor.put(self.names[n])
        gh.reachable = list(self.names)

    def reads(self):
        """The records read from the store so far (one GetItem each)."""
        return [name for op, name, *_ in self.floor.world.table.asked if op == "GetItem" and "|project/" in name]

    def counts(self):
        return len(self.floor.gh.asked), len(self.floor.gh.user), len(self.reads())

    def page(self, mine, after=None):
        return self.floor.ask(mine, "/api/v1/projects" + (f"?after={after}" if after is not None else ""))

    def all_pages(self, mine, most=40):
        """Every page from the first, following `next`. -> [(status, body), ...]"""
        pages, said = [], self.page(mine)
        pages.append(said)
        while said[0] == 200 and said[1].get("more") and len(pages) < most:
            said = self.page(mine, said[1]["next"])
            pages.append(said)
        return pages


class PagingThrough(unittest.TestCase):
    def test_180_projects_page_through_in_githubs_order_fifty_at_a_time_with_no_gaps_and_none_twice(self):
        paged = Paged(self, 180)
        status, _, mine = paged.floor.sign_in()
        self.assertEqual(status, 200)
        pages = paged.all_pages(mine)
        self.assertEqual([said[0] for said in pages], [200] * 4)
        self.assertEqual([len(ids(said)) for said in pages], [50, 50, 50, 30])
        self.assertEqual([said[1]["more"] for said in pages], [True, True, True, False])
        self.assertEqual(sum((ids(said) for said in pages), []), paged.names)    # GitHub's order, every one once
        self.assertNotIn("next", pages[-1][1])
        self.assertEqual({one["standing"] for said in pages for one in said[1]["projects"]}, {"write"})
        # Stable across refreshes: the same pages, the same `next`, when GitHub's list has not changed.
        for _ in range(2):
            paged.floor.later(app.KEPT_SECONDS + 1)
            again = paged.all_pages(mine)
            self.assertEqual([(ids(said), said[1].get("next")) for said in again], [(ids(said), said[1].get("next")) for said in pages])
        # A `next` given before a refresh still works after it (the same list), and leads on with no gap.
        paged.floor.later(app.KEPT_SECONDS + 1)
        said = paged.page(mine, pages[1][1]["next"])
        self.assertEqual(ids(said), paged.names[100:150])

    def test_each_page_reads_the_list_once_for_each_candidate_it_looks_at_and_asks_github_once_for_each_served_one(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()                                        # the door walked the first page
        before = paged.counts()
        paged.floor.later(served.CACHE_SECONDS + 1)
        first = paged.page(mine)
        after = paged.counts()
        self.assertEqual((after[0] - before[0], after[1] - before[1], after[2] - before[2]), (0, 0, 50))      # GitHub's answers kept; the list read again
        paged.floor.later(served.CACHE_SECONDS + 1)
        second = paged.page(mine, first[1]["next"])
        last = paged.counts()
        self.assertEqual((last[0] - after[0], last[1] - after[1], last[2] - after[2]), (50, 0, 50))
        self.assertEqual(sorted(name.rsplit("|project/", 1)[1] for name in paged.reads()[after[2]:]), paged.names[50:100])
        self.assertEqual(ids(second), paged.names[50:100])
        # Paging back within the list's five seconds and GitHub's five minutes asks nobody anything.
        paged.page(mine)
        paged.page(mine, first[1]["next"])
        self.assertEqual(paged.counts()[:2], last[:2])

    def test_the_first_120_served_and_not_let_in_do_not_hide_the_persons_own(self):
        paged = Paged(self, 180, let_in=range(120, 180))
        status, _, mine = paged.floor.sign_in()
        self.assertEqual(status, 200)                                             # found in the door's second page
        pages = paged.all_pages(mine)
        self.assertEqual([said[0] for said in pages], [200] * len(pages))
        self.assertEqual(sum((ids(said) for said in pages), []), paged.names[120:])
        self.assertEqual(ids(pages[0]), [])                                       # a page with none, and more: the page asks for the next
        self.assertEqual((pages[0][1]["more"], pages[0][1]["next"].split(".")[0]), (True, str(app.PAGE_ASKED)))
        self.assertTrue(all(one in paged.names[120:] for said in pages for one in ids(said)))
        self.assertEqual(paged.floor.listing(mine)[0], 200)                       # nobody signed out on the way

    def test_3000_candidates_of_which_five_are_served_are_found_within_the_bounds(self):
        where = (10, 700, 1500, 2200, 2999)
        paged = Paged(self, 3000, served_at=where)
        status, _, mine = paged.floor.sign_in()
        self.assertEqual(status, 200)
        before = paged.counts()
        pages, per_page = [paged.page(mine)], []
        per_page.append(tuple(b - a for a, b in zip(before, paged.counts())))
        while pages[-1][0] == 200 and pages[-1][1]["more"]:
            was = paged.counts()
            paged.floor.later(served.CACHE_SECONDS + 1)
            pages.append(paged.page(mine, pages[-1][1]["next"]))
            per_page.append(tuple(b - a for a, b in zip(was, paged.counts())))
        self.assertEqual(sum((ids(said) for said in pages), []), [paged.names[n] for n in where])
        self.assertEqual(len(pages), 3000 // app.PAGE_EXAMINED)
        for asked, user, reads in per_page:
            self.assertLessEqual(reads, app.PAGE_EXAMINED)
            self.assertLessEqual(asked, app.PAGE_ASKED)
            self.assertEqual(user, 0)                                             # GitHub's list asked once, at sign-in, and kept
        self.assertEqual(paged.floor.listing(mine)[0], 200)

    def test_a_person_pages_through_more_projects_than_a_copy_keeps_floors_for(self):
        with mock.patch.object(app, "FLOORS_KEPT", 60):
            paged = Paged(self, 180)
            _, _, mine = paged.floor.sign_in()
            self.assertEqual(sum((ids(said) for said in paged.all_pages(mine)), []), paged.names)
            floors = paged.floor.floors(mine)
            self.assertLessEqual(len(floors.floors), 60)
            self.assertEqual(paged.floor.about(mine, paged.names[0])[0], 200)    # one let go is made again when it is wanted


class DeepLinks(unittest.TestCase):
    def test_a_candidate_beyond_the_first_page_is_let_in_with_one_question_and_one_read(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        paged.floor.listing(mine)
        before = paged.counts()
        status, said = paged.floor.about(mine, paged.names[120])
        after = paged.counts()
        self.assertEqual((status, said["project"]), (200, paged.names[120]))
        self.assertEqual((after[0] - before[0], after[1] - before[1], after[2] - before[2]), (1, 0, 1))
        self.assertEqual(paged.floor.gh.asked[-1][1], paged.names[120])
        self.assertEqual(paged.reads()[-1].rsplit("|project/", 1)[1], paged.names[120])
        self.assertEqual(paged.floor.about(mine, paged.names[120], "describe")[0], 200)
        self.assertEqual(paged.counts()[:2], after[:2])                           # opened: asked nothing more
        # In other capitals, the same project.
        self.assertEqual(paged.floor.about(mine, paged.names[121].upper())[1]["project"], paged.names[121])

    def test_a_name_that_is_not_a_candidate_asks_nothing_of_github_or_the_store(self):
        paged = Paged(self, 180)
        paged.floor.gh.add("other/shop", 99, right=tl.WRITE)                     # served, let in on GitHub, and not among those the person can reach
        paged.floor.put("other/shop")
        _, _, mine = paged.floor.sign_in()
        paged.floor.listing(mine)
        before = paged.counts()
        for name in ("other/shop", "OTHER/SHOP", "nobody/nothing", "many/r9999"):
            self.assertEqual(list(paged.floor.about(mine, name)), NOT_HERE, name)
        self.assertEqual(paged.counts(), before)

    def test_every_kind_of_not_found_is_word_for_word_the_same(self):
        paged = Paged(self, 180, served_at=range(0, 170), let_in=range(0, 160))
        paged.floor.gh.add("other/shop", 99)
        paged.floor.put("other/shop")                                             # served, not a candidate
        _, _, mine = paged.floor.sign_in()
        paged.floor.later(app.REFUSED_SECONDS + 1)
        answers, asked = [], []
        for name in ("other/shop",                                               # not a candidate
                     paged.names[175],                                           # a candidate the floor does not serve
                     paged.names[165],                                           # a candidate served, and the person not let in (asked now)
                     paged.names[165],                                           # ...and again: the no kept, not asked again
                     "nobody/nothing"):                                          # a name nobody has heard of
            for what in ("describe", "state", "history", "access", "cost"):
                was = len(paged.floor.gh.asked)
                answers.append(paged.floor.about(mine, name, what))
                asked.append(len(paged.floor.gh.asked) - was)
            answers.append(paged.floor.press(mine, name))
        self.assertEqual({json.dumps(tl.shown(one)) for one in answers}, {json.dumps(NOT_HERE)})
        self.assertEqual(sum(asked), 1)                                          # one question, the person's own, about the one candidate served
        self.assertEqual(asked[10], 1)

    def test_a_record_put_again_in_other_capitals_or_for_another_number_is_held_to_on_demand(self):
        paged = Paged(self, 120)
        _, _, mine = paged.floor.sign_in()
        paged.floor.listing(mine)
        spelled = "Many/" + paged.names[70].split("/")[1].upper()
        paged.floor.put(spelled, number=5070)                                    # the same repository, its record in capitals of its own
        paged.floor.later(served.CACHE_SECONDS + 1)
        status, said = paged.floor.about(mine, paged.names[70])
        self.assertEqual((status, said["project"]), (200, spelled))
        self.assertIn(spelled, paged.floor.floors(mine).known)
        second = paged.page(mine, paged.page(mine)[1]["next"])
        self.assertIn(spelled, ids(second))
        self.assertNotIn(paged.names[70], ids(second))
        # A record for another repository at a name the walk has not reached (renamed away, a newcomer at the old
        # name): not served by what GitHub's list says of it, and nothing asked of GitHub.
        paged.floor.put(paged.names[110], number=999)
        paged.floor.later(served.CACHE_SECONDS + 1)
        was = len(paged.floor.gh.asked)
        self.assertEqual(list(paged.floor.about(mine, paged.names[110])), NOT_HERE)
        self.assertEqual(len(paged.floor.gh.asked), was)
        # ...until GitHub's own list says the person can reach the newcomer, number 999: then it is served.
        paged.floor.gh.repos[paged.names[110]]["id"] = 999
        paged.floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(paged.floor.about(mine, paged.names[110])[0], 200)

    def test_a_job_for_a_project_opened_on_demand_is_done_asking_about_that_project_alone(self):
        paged = Paged(self, 120)
        _, _, mine = paged.floor.sign_in()
        name = paged.names[90]
        self.assertEqual(paged.floor.about(mine, name, "state")[0], 503)        # a first reading, left as a job
        jobs = paged.floor.new_copy()
        user, asked = len(paged.floor.gh.user), len(paged.floor.gh.asked)
        self.assertEqual(jobs({"factory": "jobs", "project": name}), {"factory": "jobs", "done": 1})
        self.assertEqual(paged.floor.gh.user[user:], [])
        self.assertEqual({project for _, project in paged.floor.gh.asked[asked:]}, {name})


class Cursors(unittest.TestCase):
    def setUp(self):
        self.paged = Paged(self, 180)
        _, _, self.mine = self.paged.floor.sign_in()
        self.first = self.paged.page(self.mine)
        self.next = self.first[1]["next"]
        self.digest = self.next.split(".")[1]

    def test_a_next_is_a_place_and_the_lists_digest(self):
        self.assertRegex(self.next, r"^50\.[0-9a-f]{12}$")

    def test_anything_that_is_not_a_place_in_the_persons_list_is_refused_and_asks_nothing(self):
        paged, before = self.paged, self.paged.counts()
        for bad in ("-1." + self.digest, "0." + self.digest, "050." + self.digest, "180." + self.digest, "99999." + self.digest, "1e3." + self.digest,
                    "abc", "", "50", "50." + self.digest.upper(), "50." + self.digest + "0", "%20" + self.next, self.next + "&after=" + self.next):
            status, said = paged.page(self.mine, bad)
            self.assertEqual((status, said), (400, {"error": app.BAD_CURSOR}), bad)
        self.assertEqual(paged.counts(), before)
        self.assertEqual(paged.page(self.mine, "179." + self.digest)[0], 200)   # the last place there is

    def test_a_place_in_another_list_is_refused_as_changed(self):
        paged = self.paged
        for other in ("50.000000000000", "50.0123456789ab"):
            self.assertEqual(paged.page(self.mine, other), (409, {"error": app.STALE_CURSOR, "restart": True}))

    def test_another_persons_next_is_no_place_in_ones_own_list(self):
        paged = self.paged
        paged.floor.gh.reachable = paged.names[:100]                              # GitHub's list for the second person is another (the first's is kept)
        _, _, other = paged.floor.sign_in()
        self.assertNotEqual(paged.floor.floors(self.mine).token, paged.floor.floors(other).token)
        theirs = paged.page(other)
        self.assertNotEqual(theirs[1]["next"].split(".")[1], self.digest)
        self.assertEqual(paged.page(other, self.next), (409, {"error": app.STALE_CURSOR, "restart": True}))
        self.assertEqual(paged.page(self.mine, theirs[1]["next"]), (409, {"error": app.STALE_CURSOR, "restart": True}))
        self.assertEqual(ids(paged.page(self.mine, self.next)), paged.names[50:100])      # each still pages their own

    def test_a_next_from_before_githubs_list_changed_is_refused_as_changed_and_the_list_starts_again(self):
        paged = self.paged
        paged.floor.gh.reachable = paged.names[:170]
        paged.floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(paged.page(self.mine, self.next), (409, {"error": app.STALE_CURSOR, "restart": True}))
        again = paged.page(self.mine)
        self.assertEqual((again[0], ids(again)), (200, paged.names[:50]))
        self.assertEqual(ids(paged.page(self.mine, again[1]["next"])), paged.names[50:100])

    def test_a_floor_given_its_projects_answers_as_ever_whatever_is_asked(self):
        world = lam.Function(self)                                               # a floor given its projects: no `more`, no `next`
        copy = world.copy()
        mine = world.sign_in(copy)
        for query in ("", "?after=50.0123456789ab", "?after=abc"):
            status, said, *_ = lam.read(copy(lam.event("GET", "/api/v1/projects" + query, cookies=(mine,))))
            self.assertEqual((status, sorted(said)), (200, ["projects"]), query)


class CannotTell(unittest.TestCase):
    def test_the_list_unreadable_at_each_point_is_503_signs_nobody_out_and_recovers(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        first = paged.page(mine)
        paged.floor.later(served.CACHE_SECONDS + 1)
        mend = paged.floor.unreadable()
        for said in (paged.page(mine), paged.page(mine, first[1]["next"]), paged.floor.about(mine, paged.names[150]), paged.floor.about(mine, paged.names[0])):
            self.assertEqual(said[0], 503, said)
        status, _, nobody = paged.floor.sign_in()
        self.assertEqual((status, nobody), (503, None))
        mend()
        self.assertEqual(ids(paged.page(mine, first[1]["next"])), paged.names[50:100])
        self.assertEqual(paged.floor.about(mine, paged.names[150])[0], 200)

    def test_github_not_saying_which_repositories_is_503_at_each_point_for_every_name_alike(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        first = paged.page(mine)
        paged.floor.later(app.KEPT_SECONDS + 1)
        paged.floor.gh.fail = 500
        for said in (paged.page(mine), paged.page(mine, first[1]["next"]), paged.floor.about(mine, paged.names[150]), paged.floor.about(mine, "nobody/nothing")):
            self.assertEqual(said[0], 503, said)
        self.assertEqual(paged.floor.about(mine, paged.names[0])[0], 200)       # one they have been let in to is asked about as ever
        status, _, nobody = paged.floor.sign_in()
        self.assertEqual((status, nobody), (503, None))
        paged.floor.gh.fail = None
        self.assertEqual(ids(paged.page(mine, first[1]["next"])), paged.names[50:100])

    def test_github_not_saying_about_a_project_is_503_for_it_on_demand_and_kept_as_no_answer(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        paged.floor.gh.rights[paged.names[150]] = "down"
        self.assertEqual(paged.floor.about(mine, paged.names[150])[0], 503)
        paged.floor.gh.rights[paged.names[150]] = tl.WRITE
        paged.floor.later(app.REFUSED_SECONDS + 1)
        self.assertEqual(paged.floor.about(mine, paged.names[150])[0], 200)
        # A page on which GitHub would not say about any, and lets them in to none: 503, nobody signed out.
        for name in paged.names[50:]:
            paged.floor.gh.rights[name] = "down"
        paged.floor.later(app.KEPT_SECONDS + 1)
        later = paged.page(mine, paged.page(mine)[1]["next"])
        self.assertEqual(later[0], 503)
        self.assertEqual(paged.page(mine)[0], 200)


class NoneHere(unittest.TestCase):
    def test_a_definite_none_among_few_is_refused_at_the_door_and_signs_out_in_the_floors_words(self):
        paged = Paged(self, 30, let_in=())
        status, body, mine = paged.floor.sign_in()
        self.assertEqual((status, mine), (403, None))
        self.assertIn(app.NOT_SERVED_HERE.encode(), body)
        paged.floor.gh.rights[paged.names[3]] = tl.WRITE
        _, _, mine = paged.floor.sign_in()
        paged.floor.gh.rights[paged.names[3]] = tl.READ
        paged.floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(paged.page(mine), (401, {"error": app.NOT_SERVED, "sign_in": True, "ended": "not_served"}))

    def test_none_found_yet_with_candidates_left_never_signs_anybody_out_and_the_last_page_does(self):
        paged = Paged(self, 1000, served_at=(0,))
        _, _, mine = paged.floor.sign_in()
        paged.floor.remove(paged.names[0])                                       # the one project they had goes
        paged.floor.later(served.CACHE_SECONDS + 1)
        said, pages = paged.page(mine), 1
        while said[0] == 200:
            self.assertEqual((ids(said), said[1]["more"]), ([], True))           # honest: nothing yet, and more to look through
            said, pages = paged.page(mine, said[1]["next"]), pages + 1
        self.assertEqual(said, (401, {"error": app.NOT_SERVED, "sign_in": True, "ended": "not_served"}))
        self.assertEqual(pages, -(-1000 // app.PAGE_EXAMINED))                   # signed out only once every one was looked at

    def test_a_list_that_changed_when_asked_afresh_signs_nobody_out_until_it_is_walked_again(self):
        paged = Paged(self, 30, served_at=(0,))
        _, _, mine = paged.floor.sign_in()
        paged.floor.remove(paged.names[0])
        paged.floor.gh.reachable = paged.names[:29]                               # GitHub's list, asked afresh before the sign-out, is another
        paged.floor.later(served.CACHE_SECONDS + 1)
        before = paged.counts()
        said = paged.page(mine)
        self.assertEqual(said[0], 503)
        self.assertEqual(paged.counts()[2] - before[2], 30)                       # one walk in the request, not two
        self.assertEqual(paged.page(mine), (401, {"error": app.NOT_SERVED, "sign_in": True, "ended": "not_served"}))

    def test_a_walk_begun_part_way_never_signs_anybody_out(self):
        paged = Paged(self, 1000, served_at=(0,))
        _, _, mine = paged.floor.sign_in()
        digest = paged.page(mine)[1]["next"].split(".")[1]
        paged.floor.remove(paged.names[0])
        paged.floor.later(served.CACHE_SECONDS + 1)
        last = paged.page(mine, f"900.{digest}")                                  # straight to the last page: the first were never looked at
        self.assertEqual((last[0], ids(last), last[1]["more"]), (200, [], False))

    def test_a_sign_in_that_finds_nothing_in_its_rounds_is_not_let_in_and_holds_no_place(self):
        paged = Paged(self, 1000, served_at=(950,))
        signins = paged.floor.copy.signins
        status, body, mine = paged.floor.sign_in()
        self.assertEqual((status, mine), (403, None))
        self.assertIn(app.NOT_YET.encode(), body)
        self.assertNotIn(app.NOT_SERVED_HERE.encode(), body)
        house = paged.floor.world.table.items.get(f"{lam.HOST}|house")
        held = json.loads(house["value"]["S"]) if house else {}
        self.assertEqual((held.get("p") or {}, held.get("s") or {}), ({}, {}))  # no place held by somebody with nothing to see
        self.assertEqual(signins.local, {})
        self.assertLessEqual(len(paged.reads()), app.SIGN_IN_ROUNDS * app.PAGE_EXAMINED)
        paged.floor.put(paged.names[5])                                           # one within the rounds
        paged.floor.later(served.CACHE_SECONDS + 1)
        status, _, mine = paged.floor.sign_in()
        self.assertEqual(status, 200)
        found = sum((ids(said) for said in paged.all_pages(mine)), [])
        self.assertEqual(found, [paged.names[5], paged.names[950]])               # signed in, every one of theirs is found

    def test_the_page_offers_more_with_a_button_and_keeps_what_it_shows(self):
        page = pathlib.Path(app.PAGE).read_text()
        self.assertIn('<button id="floors-more" type="button" hidden', page)
        self.assertIn('document.getElementById("floors-more").addEventListener("click", loadMore);', page)
        self.assertIn('if (now === "not_yet")', page)
        self.assertNotIn("floors = []", page[page.index("async function loadMore()"):page.index("async function startAgain()")])      # what is shown is kept
        # Followed by itself three times at most, then the person is asked (tried in a browser: see the commit).
        self.assertIn("const FOLLOW_ON = 3;", page)
        self.assertEqual(page.count("i < FOLLOW_ON"), 3)
        self.assertNotIn("i < 40", page)
        self.assertIn('<section id="looking" hidden aria-labelledby="looking-title">', page)
        self.assertIn('<button id="looking-further" type="button">Look further</button>', page)
        self.assertIn('document.getElementById("looking-further").addEventListener("click", lookFurther);', page)
        # A busy button keeps the keyboard's focus: never `disabled` while it loads.
        load_more = page[page.index("async function loadMore()"):page.index("async function startAgain()")]
        further = page[page.index("async function lookFurther()"):page.index('document.getElementById("looking-further").addEventListener')]
        for body in (load_more, further):
            self.assertNotIn(".disabled", body)
            self.assertIn("busy(button, true)", body)
        self.assertIn('button:disabled, button[aria-disabled="true"] { opacity: .5; cursor: default; }', page)
        # A 409 lists the projects again from the start; a link is asked about before empty pages are followed.
        self.assertIn("if (e.restart) { await startAgain(); return; }", page)
        self.assertLess(page.index("if (me && me.listed) await linkedFloor();"), page.index("for (let i = 0; !floors.length && floorsNext && i < FOLLOW_ON; i++) {      // (still looking"))
        self.assertIn('[data-drawing="transit"] .meta button, [data-drawing="transit"] #floors-more { min-height: 44px;', page)
        self.assertNotIn("innerHTML", page[page.index("let floorsNext"):page.index("async function linkedFloor")])
        self.assertNotIn("innerHTML", page[page.index("async function startAgain()"):page.index('document.getElementById("looking-further").addEventListener')])


class RecordsMidPaging(unittest.TestCase):
    def test_a_record_removed_mid_paging_is_not_shown_and_nothing_is_shown_twice(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        first = paged.page(mine)
        paged.floor.remove(paged.names[60])
        paged.floor.later(served.CACHE_SECONDS + 1)
        second = paged.page(mine, first[1]["next"])
        self.assertEqual(ids(second), paged.names[50:60] + paged.names[61:101])
        rest = paged.all_pages(mine)
        shown = sum((ids(said) for said in rest), [])
        self.assertEqual(shown, paged.names[:60] + paged.names[61:])
        self.assertEqual(list(paged.floor.about(mine, paged.names[60])), NOT_HERE)

    def test_a_record_put_again_in_other_capitals_mid_paging_is_listed_under_its_new_name(self):
        paged = Paged(self, 180)
        _, _, mine = paged.floor.sign_in()
        first = paged.page(mine)
        spelled = "MANY/" + paged.names[75].split("/")[1]
        paged.floor.put(spelled, number=5075)
        paged.floor.later(served.CACHE_SECONDS + 1)
        second = paged.page(mine, first[1]["next"])
        self.assertIn(spelled, ids(second))
        self.assertNotIn(paged.names[75], ids(second))
        self.assertEqual(paged.floor.about(mine, paged.names[75])[1]["project"], spelled)


class AtOnce(unittest.TestCase):
    def test_two_people_at_once_each_page_their_own(self):
        paged = Paged(self, 120)
        _, _, one = paged.floor.sign_in()
        _, _, two = paged.floor.sign_in()
        said = tl.together(lambda: paged.all_pages(one), lambda: paged.all_pages(two))
        for pages in said:
            self.assertEqual(sum((ids(page) for page in pages), []), paged.names)

    def test_two_first_requests_from_one_person_ask_github_once_for_each_thing(self):
        paged = Paged(self, 120)
        _, _, mine = paged.floor.sign_in()
        fresh = paged.floor.new_copy()                                           # a copy that has not met them: both requests arrive there at once
        was_user, was_asked = paged.floor.gh.installations(), len(paged.floor.gh.asked)
        said = tl.together(lambda: paged.floor.listing(mine, fresh), lambda: paged.floor.listing(mine, fresh))
        self.assertEqual([one[0] for one in said], [200, 200])
        self.assertEqual([ids(one) for one in said], [paged.names[:50]] * 2)
        self.assertEqual(paged.floor.gh.installations(), was_user + 1)
        asked = [project for _, project in paged.floor.gh.asked[was_asked:]]
        self.assertEqual(sorted(asked), sorted(set(asked)))                        # no project asked about twice
        self.assertLessEqual(len(asked), app.PAGE_PROJECTS)

    def test_a_walk_waits_for_another_of_the_same_persons(self):
        paged = Paged(self, 120)
        _, _, mine = paged.floor.sign_in()
        floors = paged.floor.floors(mine)
        inside, go = threading.Event(), threading.Event()
        real = floors._ask_each

        def slow(names):
            inside.set()
            go.wait(5)
            return real(names)
        floors._ask_each = slow
        paged.floor.later(app.KEPT_SECONDS + 1)
        out = []
        worker = threading.Thread(target=lambda: out.append(floors.page()))
        worker.start()
        self.assertTrue(inside.wait(5))
        self.assertFalse(floors.walking.acquire(blocking=False))
        go.set()
        worker.join(10)
        self.assertEqual([one["id"] for one in out[0]["projects"]], paged.names[:50])


SIGNED_OUT = (401, {"error": app.NOT_SERVED, "sign_in": True, "ended": "not_served"})


class NeverWhileHoldingAProject(unittest.TestCase):
    """A sign-out on "none" rests on a walk of every candidate, each a definite no, with no yes for the person since
    it began, begun within NONE_SECONDS, and nothing they were let in to still holding (since 0.101.0's review)."""

    def lost(self, count=250, without=None):
        """`count` candidates, all served but `without`, the person let in to the first alone; signed in, then the
        first's record removed. -> (paged, cookie, the first page's answer)."""
        served_at = [n for n in range(count) if n != without]
        paged = Paged(self, count, served_at=served_at, let_in=(0,))
        _, _, mine = paged.floor.sign_in()
        paged.floor.remove(paged.names[0])
        paged.floor.later(served.CACHE_SECONDS + 1)
        first = paged.page(mine)
        self.assertEqual((first[0], ids(first), first[1]["more"]), (200, [], True))      # a walk towards "none" begins
        return paged, mine, first

    def rest(self, paged, mine, first):
        """Every page after the first, by `next`. -> the answers."""
        said, out = first, []
        while said[0] == 200 and said[1].get("more"):
            said = paged.page(mine, said[1]["next"])
            out.append(said)
        return out

    def test_a_project_opened_by_its_link_mid_walk_keeps_the_person_signed_in(self):
        with mock.patch.object(app, "NONE_SECONDS", 10_000):                     # (the time rule out of the way: the yes alone stops it)
            paged, mine, first = self.lost(without=40)
            paged.floor.gh.rights[paged.names[40]] = tl.WRITE
            paged.floor.put(paged.names[40])                                     # a record put for a repository GitHub lets them write
            paged.floor.later(served.CACHE_SECONDS + 1)
            self.assertEqual(paged.floor.about(mine, paged.names[40])[0], 200)
            pages = self.rest(paged, mine, first)
            self.assertNotIn(401, [said[0] for said in pages])
            self.assertEqual(paged.page(mine)[0], 200)
            self.assertIn(paged.names[40], ids(paged.page(mine)))
            self.assertEqual(paged.floor.about(mine, paged.names[40])[0], 200)

    def test_a_project_put_mid_walk_and_never_opened_keeps_the_person_signed_in(self):
        paged, mine, first = self.lost(without=40)
        paged.floor.gh.rights[paged.names[40]] = tl.WRITE
        paged.floor.put(paged.names[40])                                         # the walk's first page said no for it: that no is stale now
        paged.floor.later(served.CACHE_SECONDS + 1)
        pages = self.rest(paged, mine, first)
        self.assertNotIn(401, [said[0] for said in pages])
        listed = paged.page(mine)
        self.assertEqual((listed[0], paged.names[40] in ids(listed)), (200, True))

    def test_holds_nothing_is_asked_before_any_sign_out(self):
        paged = Paged(self, 40, let_in=(0,))
        _, _, mine = paged.floor.sign_in()
        floors = paged.floor.floors(mine)
        self.assertEqual(paged.floor.about(mine, paged.names[0])[0], 200)        # a yes, kept
        paged.floor.gh.rights[paged.names[0]] = tl.READ
        held = floors.reached
        self.assertFalse(floors._holds_nothing(held))                           # GitHub's yes is kept: they hold it
        floors.refused[paged.names[0]] = (paged.floor.wall[0], False, app.REFUSED_SECONDS, False)
        self.assertTrue(floors._holds_nothing(held))                            # a fresh no
        del floors.refused[paged.names[0]]
        paged.floor.remove(paged.names[0])
        paged.floor.later(served.CACHE_SECONDS + 1)
        self.assertTrue(floors._holds_nothing(held))                            # no longer served
        mend = paged.floor.unreadable()
        paged.floor.put(paged.names[0])
        self.assertFalse(floors._holds_nothing(held))                           # cannot tell: holds
        mend()


class LegitimateSignOuts(unittest.TestCase):
    def lost(self, count):
        paged = Paged(self, count, let_in=(0,))
        _, _, mine = paged.floor.sign_in()
        paged.floor.remove(paged.names[0])
        paged.floor.later(served.CACHE_SECONDS + 1)
        return paged, mine

    def test_250_all_no_in_order_signs_out_at_the_last_page(self):
        paged, mine = self.lost(250)
        said = paged.page(mine)
        while said[0] == 200:
            self.assertTrue(said[1]["more"])
            said = paged.page(mine, said[1]["next"])
        self.assertEqual(said, SIGNED_OUT)

    def test_40_in_one_page_signs_out_at_once(self):
        paged, mine = self.lost(40)
        self.assertEqual(paged.page(mine), SIGNED_OUT)

    def test_later_pages_asked_before_the_middle_one_sign_out_when_the_middle_one_is_walked(self):
        paged, mine = self.lost(250)
        first = paged.page(mine)
        digest = first[1]["next"].split(".")[1]
        second_at = int(first[1]["next"].split(".")[0])
        third_at = second_at + app.PAGE_ASKED
        last = paged.page(mine, f"{third_at}.{digest}")
        self.assertEqual((last[0], ids(last), last[1]["more"]), (200, [], False))      # not yet: the middle has not been walked
        self.assertEqual(paged.page(mine, first[1]["next"]), SIGNED_OUT)

    def test_two_tabs_walking_the_same_list_sign_out_once_it_is_all_walked(self):
        paged, mine = self.lost(250)
        one, two = tl.together(lambda: paged.page(mine), lambda: paged.page(mine))
        self.assertEqual((one[0], two[0], one[1]["next"]), (200, 200, two[1]["next"]))
        a = paged.page(mine, one[1]["next"])                                     # the first tab, the second page
        self.assertEqual(a[0], 200)
        self.assertEqual(paged.page(mine, a[1]["next"]), SIGNED_OUT)            # the second tab, the last page


class TheRulesHeld(unittest.TestCase):
    def lost(self, count):
        paged = Paged(self, count, let_in=(0,))
        _, _, mine = paged.floor.sign_in()
        paged.floor.remove(paged.names[0])
        paged.floor.later(served.CACHE_SECONDS + 1)
        return paged, mine

    def test_a_walk_towards_none_lapses_after_none_seconds(self):
        self.assertEqual(app.NONE_SECONDS, served.CACHE_SECONDS)
        paged, mine = self.lost(250)
        said, answers = paged.page(mine), []
        while said[0] == 200 and said[1]["more"]:
            paged.floor.later(app.NONE_SECONDS + 1)                               # each page longer after the first than the walk may take
            said = paged.page(mine, said[1]["next"])
            answers.append(said[0])
        self.assertEqual(answers, [200, 200])                                     # never signed out on the old pages
        said = paged.page(mine)                                                   # walked again, at once
        while said[0] == 200:
            said = paged.page(mine, said[1]["next"])
        self.assertEqual(said, SIGNED_OUT)

    def test_a_walk_towards_none_follows_githubs_list(self):
        with mock.patch.object(app, "NONE_SECONDS", 10_000):
            paged, mine = self.lost(250)
            first = paged.page(mine)                                              # all no, on the first list
            paged.floor.gh.reachable = [paged.names[0], *reversed(paged.names[1:])]      # the same repositories in another order: another list
            paged.floor.later(app.KEPT_SECONDS + 1)
            self.assertEqual(paged.page(mine, first[1]["next"])[0], 409)
            fresh = paged.page(mine)
            digest = fresh[1]["next"].split(".")[1]
            self.assertNotEqual(digest, first[1]["next"].split(".")[1])
            at = int(fresh[1]["next"].split(".")[0])
            # Walk the new list's later pages: the old list's first page does not count towards them.
            paged.floor.floors(mine).nos = None
            second = paged.page(mine, f"{at}.{digest}")
            self.assertEqual(second[0], 200)
            third = paged.page(mine, second[1]["next"])
            self.assertEqual((third[0], third[1]["more"]), (200, False))
            self.assertEqual(paged.page(mine), SIGNED_OUT)                        # the new list's first page completes it

    def test_never_signed_out_when_githubs_list_was_cut(self):
        paged, mine = self.lost(3000)                                             # 30 full pages of one installation: GitHub's list cut
        self.assertTrue(paged.floor.floors(mine).reached.cut)
        said, codes = paged.page(mine), []
        while said[0] == 200 and said[1]["more"]:
            said = paged.page(mine, said[1]["next"])
            codes.append(said[0])
        self.assertNotIn(401, codes)
        self.assertEqual(said[0], 503)
        self.assertIn("GitHub named more than it looks at", said[1]["error"])
        self.assertEqual(paged.page(mine)[0], 503)                                # asked again: the same, and still signed in
        self.assertIsNotNone(paged.floor.floors(mine))

    def test_a_sign_in_when_github_will_not_say_about_the_one_project_is_cannot_tell(self):
        paged = Paged(self, 5, served_at=(2,), let_in=(2,))
        paged.floor.gh.rights[paged.names[2]] = "down"
        status, body, mine = paged.floor.sign_in()
        self.assertEqual((status, mine), (503, None))
        self.assertIn(b"GitHub would not say", body)
        paged.floor.gh.rights[paged.names[2]] = tl.WRITE
        self.assertEqual(paged.floor.sign_in()[0], 200)

    def test_projects_no_longer_among_the_candidates_are_let_go_at_a_refresh(self):
        paged = Paged(self, 120)
        _, _, mine = paged.floor.sign_in()
        self.assertEqual(paged.floor.about(mine, paged.names[70])[0], 200)
        floors = paged.floor.floors(mine)
        self.assertIn(paged.names[70], floors.known)
        paged.floor.gh.reachable = [name for name in paged.names if name != paged.names[70]]
        paged.floor.later(app.KEPT_SECONDS + 1)
        paged.page(mine)
        self.assertNotIn(paged.names[70], floors.known)
        self.assertNotIn(paged.names[70], floors.floors)
        was = paged.counts()
        self.assertEqual(list(paged.floor.about(mine, paged.names[70])), NOT_HERE)
        self.assertEqual(paged.counts(), was)                                     # nothing asked of GitHub or the store


if __name__ == "__main__":
    unittest.main()
