#!/usr/bin/env bash
# YOURS: is the live system well? Copy to scripts/live_check.sh and replace the body. (Open Factory Floor's docs/WATCH.md.)
#
#   exit 0    it is well
#   exit 10   it is NOT well (two of these in a row and the release is undone)
#   anything else, a crash included: could not tell (three in a row and a person is told; nothing is undone)
#
# Ask something that only a working system answers rightly: a page a customer uses, not just "is the server up".
#
# Ask ONLY whether it is well. Do not ask "is the live system the release I am watching?": a later release, or an
# undo, changes what is live while this watch is still going, and a check that minds would call a healthy system
# unwell and raise a false alarm. Whether the release ARRIVED is for your release job to confirm before it ends.
set -u

echo "CHANGE: this check has not been written yet, so it cannot tell whether the live system is well."
exit 3

# An example, for a system with a health address that answers 200 and says "ok" when it can reach what it needs:
#
#   body=$(curl --silent --show-error --max-time 20 --fail https://CHANGE.example/health) || exit 10
#   case "$body" in *ok*) exit 0 ;; *) exit 10 ;; esac
#
# Be careful what you call "not well" (10): the system answered, and the answer was wrong. A network failure on the
# way there is "could not tell" (any other code): three of those in a row tell a person, and nothing is undone.
