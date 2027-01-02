"""Read only or write follows the person's own access on GitHub (0.160.44): a project's record never switches it off."""
import unittest

import test_listed as listed
from factory import app, served


class ReadOnlyOrWriteFollowsGitHub(unittest.TestCase):
    def test_a_record_that_says_no_behaves_as_one_that_says_yes(self):
        floor = listed.Floor(self)                       # the shop's record says yes, the site's says no; GitHub lets the person write to both
        _, _, mine = floor.sign_in()
        for project in (listed.SHOP, listed.SITE_ID):
            said = floor.about(mine, project)[1]
            self.assertEqual((said["standing"], said["may"], said["deciding"]), ("write", ["look", "decide"], True), project)
            self.assertNotEqual(floor.press(mine, project), (409, listed.LOOK_ONLY), project)

    def test_somebody_github_lets_only_read_has_no_buttons_whatever_the_record_says(self):
        floor = listed.Floor(self, FACTORY_LET_IN="read")
        _, _, mine = floor.sign_in()
        said = floor.about(mine, listed.TILL)[1]         # its record says yes
        self.assertEqual((said["standing"], said["may"]), ("read", ["look"]))
        self.assertEqual(floor.press(mine, listed.TILL)[0], 409)
        self.assertEqual(floor.world.sent, [])

    def test_it_follows_a_change_of_access_on_github(self):
        floor = listed.Floor(self, FACTORY_LET_IN="read")
        _, _, mine = floor.sign_in()
        for right, may in ((listed.READ, ["look"]), (listed.WRITE, ["look", "decide"])):
            floor.gh.rights[listed.SITE] = right
            floor.floors(mine).floors[listed.SITE_ID].clock = lambda at=floor.wall[0] + app.KEPT_SECONDS + 1: at      # what GitHub said last has had its five minutes
            floor.later(app.KEPT_SECONDS + 1)
            self.assertEqual(floor.about(mine, listed.SITE_ID)[1]["may"], may)

    def test_a_floor_that_only_looks_still_only_looks_and_a_project_not_served_is_not_decided_on(self):
        floor = listed.Floor(self, FACTORY_DECIDE=None)
        _, _, mine = floor.sign_in()
        self.assertEqual((floor.about(mine, listed.SITE_ID)[1]["may"], floor.press(mine, listed.SITE_ID)), (["look"], (409, listed.LOOK_ONLY)))
        self.assertFalse(served.may_decide(None))


if __name__ == "__main__":
    unittest.main()
