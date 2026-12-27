#!/bin/sh
# Railway mounts volumes owned by root. Fix ownership of the data folder, then run the app
# as the unprivileged stormdrive user.
set -e
mkdir -p /data
chown -R stormdrive:stormdrive /data
exec gosu stormdrive "$@"
