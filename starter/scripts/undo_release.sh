#!/usr/bin/env bash
# YOURS: put back what was live before the release. Copy to scripts/undo_release.sh and replace the body.
# (Open Factory Floor's docs/WATCH.md and docs/YOUR_OWN_PARTS.md, "The undo".)
#
#   exit 0    what was there before is live again
#   anything else: the undo did not finish, and the issue the watch opens says so
#
# The watch gives you FACTORY_RELEASE_HEAD (the commit that went wrong) and FACTORY_RELEASE_RUN (the run that
# released it). It runs this once, and never when a later release has already gone out.
# Undo what your release changes. If it also changes a database or a setting and this puts back only code, write
# that down where the person reading the issue will find it.
set -u

echo "CHANGE: the undo has not been written yet. Nothing was put back."
exit 1
