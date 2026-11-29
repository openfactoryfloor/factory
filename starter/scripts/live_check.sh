#!/usr/bin/env bash
# YOURS: is the live system well? Copy to scripts/live_check.sh and replace the body. (The factory's docs/WATCH.md.)
#
#   exit 0    it is well
#   exit 10   it is NOT well (two of these in a row and the release is undone)
#   anything else, a crash included: could not tell (three in a row and a person is told; nothing is undone)
#
# The watch gives you FACTORY_RELEASE_HEAD (the commit released) and FACTORY_RELEASED_AT (when).
# Ask something that only a working system answers rightly: a page a customer uses, not just "is the server up".
set -u

echo "CHANGE: this check has not been written yet, so it cannot tell whether the live system is well."
exit 3

# An example, for a system with a health address that answers 200 with the released commit in its body:
#
#   body=$(curl --silent --show-error --max-time 20 --fail https://CHANGE.example/health) || exit 10
#   case "$body" in *"$FACTORY_RELEASE_HEAD"*) exit 0 ;; *) exit 10 ;; esac
