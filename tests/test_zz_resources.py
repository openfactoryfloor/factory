"""The last module but one: the run fails if anything was left open to be cleaned up by the garbage collector, in a
test or out of one (tests/test_00_resources.py says how that is watched)."""
import gc
import unittest

import test_00_resources as resources


class NothingLeftOpen(unittest.TestCase):
    def test_no_resource_was_left_for_the_garbage_collector_in_the_whole_run(self):
        gc.collect()
        self.assertEqual(resources.LEFT_OPEN, [], "Left open during the run, to be cleaned up by the garbage collector (what, in which test).")


if __name__ == "__main__":
    unittest.main()
