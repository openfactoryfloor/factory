"""A kept history that is deleted from the bucket, on floors whose role may read and write objects and may not
list the bucket (what hosting/aws_floor.py and hosting/aws_serverless.py give a floor). S3 then answers 403, not
404, for an object that is not there: the same answer as for one that is there and may not be read. The copies
must write a vanished history afresh and end with one history between them, and must never write over one that
is there. DynamoDB, S3, KMS and GitHub are all made up."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_shared_rooms as rooms  # noqa: E402

PLACE = "/floors/history.json"


def asked_for(answer):
    steps = answer[1]["steps"]                           # (a list as the API gives it; kept under names in the bucket)
    return sorted(step["request"] for step in (steps.values() if isinstance(steps, dict) else steps) if step.get("step") == "go_ahead")


class Vanished(unittest.TestCase):
    def world(self, missing_write):
        world = rooms.World(self, copies=3)
        world.s3.no_list, world.s3.missing_write = True, missing_write
        ann = world.sign_in()
        for n, copy in enumerate(world.copies):
            self.assertEqual(copy.ask(ann, "state")[0], 200)
            self.assertEqual(copy.press(ann, 1 + n)[0], 200)
        self.assertEqual(asked_for((200, world.kept_history())), [1, 2, 3])
        return world, ann

    def test_a_deleted_history_is_written_afresh_and_every_copy_ends_with_the_same_one(self):
        for missing_write in (403, 404, 412):            # however S3 answers a write over what is no longer there
            world, ann = self.world(missing_write)
            del world.s3.held[PLACE]                     # somebody deleted it from the bucket
            for n, copy in enumerate([*world.copies, world.copies[0]]):
                self.assertEqual(copy.press(ann, 10 + n)[0], 200, missing_write)
            self.assertIn(PLACE, world.s3.held, missing_write)                   # written again, by the first copy that had something to keep
            kept = asked_for((200, world.kept_history()))
            self.assertEqual(kept, [1, 2, 3, 10, 11, 12, 13], missing_write)     # with everything from before the delete, and everything since
            for copy in world.copies:
                self.assertEqual(asked_for(copy.ask(ann, "history")), kept, (missing_write, copy.letter))
            self.assertTrue(any("was gone from the bucket, and was written afresh" in line for copy in world.copies for line in copy.said))
            self.doCleanups()

    def test_a_copy_that_only_reads_takes_up_the_history_another_copy_wrote_afresh(self):
        world, ann = self.world(403)
        a, b, c = world.copies
        del world.s3.held[PLACE]
        self.assertEqual(a.press(ann, 20)[0], 200)
        # a had not caught up with what b and c kept (2 and 3) when the object went: it wrote [1, 20]. Each of the
        # others adds what it held the first time it looks, and keeps the result: nothing that was kept is lost.
        self.assertEqual(asked_for((200, world.kept_history())), [1, 20])
        for copy in (b, c, a, b):
            copy.ask(ann, "history")
        self.assertEqual(asked_for((200, world.kept_history())), [1, 2, 3, 20])
        for copy in world.copies:
            self.assertEqual(asked_for(copy.ask(ann, "history")), [1, 2, 3, 20], copy.letter)
        puts = len([one for one in world.s3.asked if one[0] == "PUT"])
        for copy in world.copies * 2:                    # and once each has, nothing more is written for it
            copy.ask(ann, "history")
        self.assertEqual(len([one for one in world.s3.asked if one[0] == "PUT"]), puts)

    def test_a_history_that_is_there_and_cannot_be_read_is_never_written_over_and_the_refusal_is_said(self):
        world, ann = self.world(403)
        a, b, c = world.copies
        self.assertEqual(a.press(ann, 30)[0], 200)       # (a has written; b and c have not caught up with it yet)
        before = world.s3.held[PLACE]
        world.s3.unreadable.add(PLACE)                   # reads are refused from now on: the object is there
        self.assertEqual(b.ask(ann, "history")[0], 200)  # b tries to catch up, is refused, and offers what it holds on the condition that nothing is there
        self.assertEqual(world.s3.held[PLACE], before)   # S3 refuses that: what b holds (without request 30) did not take the kept history's place
        self.assertTrue(any("S3 refused to give back history.json (HTTP 403)" in line for line in b.said), b.said)
        self.assertFalse(any("written afresh" in line for copy in world.copies for line in copy.said))
        self.assertEqual(b.press(ann, 31)[0], 200)       # a decision is still taken, and still said to have been
        self.assertEqual(asked_for((200, json.loads(world.s3.held[PLACE]))), [1, 2, 3, 30])      # and nothing that was kept has been lost
        world.s3.unreadable.clear()                      # readable again: b's own step joins what was kept
        self.assertEqual(b.press(ann, 32)[0], 200)
        self.assertEqual(asked_for((200, world.kept_history())), [1, 2, 3, 30, 31, 32])

    def test_a_first_start_with_nothing_kept_writes_nothing_until_there_is_something_to_keep(self):
        world = rooms.World(self, copies=1)              # (made before the bucket was told how to answer: as every other test here)
        world.s3.no_list = True
        again = rooms.Copy(world, "Z")                   # a copy that starts when nothing is kept, and S3 says "refused"
        self.assertNotIn(PLACE, world.s3.held)
        ann = world.sign_in(again, again)
        self.assertEqual(again.ask(ann, "state")[0], 200)
        self.assertIn(PLACE, world.s3.held)              # its first reading is kept: on the condition that nothing was there


    def test_the_first_look_says_none_yet_or_refused_and_a_real_refusal_later_is_still_said(self):
        world = rooms.World(self, copies=1)
        world.s3.no_list = True
        first = rooms.Copy(world, "Z")                   # nothing kept yet: S3 answers 403 for the history that is not there
        ann = world.sign_in(first, first)
        self.assertEqual(first.ask(ann, "state")[0], 200)
        self.assertEqual(first.said, ["No history is kept for example/shop yet, or S3 refused to give it back (HTTP 403): it is read again as soon as one is kept."])
        self.assertIn(PLACE, world.s3.held)              # and it is kept now
        other = rooms.Copy(world, "Y")
        self.assertEqual(other.ask(ann, "state")[0], 200)
        self.assertEqual(other.said, [])                 # a copy whose first look finds it says nothing
        self.assertEqual(other.press(ann, 40)[0], 200)   # another copy writes a newer version...
        world.s3.unreadable.add(PLACE)                   # ...and from now on reads of it are refused: the object is there
        self.assertEqual(first.ask(ann, "history")[0], 200)
        self.assertEqual(first.said[1:], ["S3 refused to give back history.json (HTTP 403)."])      # a real refusal, said in its own words


if __name__ == "__main__":
    unittest.main()
