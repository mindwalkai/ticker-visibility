#!/bin/sh
# The Fly volume is mounted root-owned; hand it to the app user, then drop privileges for the server itself.
set -e
if [ -n "$TV_CACHE_DIR" ] && [ -d "$TV_CACHE_DIR" ]; then
    chown -R app:app "$TV_CACHE_DIR"
fi
export HOME=/home/app
exec setpriv --reuid=app --regid=app --init-groups --no-new-privs "$@"
