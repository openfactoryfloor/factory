"""One of the last modules discovery imports: the run fails if anything in it tried to reach off this machine, in a test or
out of one (tests/test_00_offline.py says how that is watched)."""
import unittest

import test_00_offline as offline


class NothingLeftTheMachine(unittest.TestCase):
    def test_no_attempt_to_reach_off_this_machine_was_made_in_the_whole_run(self):
        self.assertEqual(offline.BLOCKED, [], "Attempts to reach off this machine during the run (what, where, in which test).")


if __name__ == "__main__":
    unittest.main()
