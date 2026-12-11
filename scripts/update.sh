#!/bin/sh
# Updates NETsync to the latest code on GitHub and rebuilds it: git pull, then the images one at a time (so a
# small server doesn't run out of memory), then recreates the containers that changed.
#
# Run it on the server from the NETsync folder (sh scripts/update.sh), or press "Update now" on the About page,
# which runs it in a short-lived helper container.
set -eu
cd "$(dirname "$0")/.."

if [ "${1:-}" != "--pulled" ]; then
  echo "Getting the latest code"
  git pull --ff-only
  # git pull may have changed this script: run the new copy for the rest
  exec sh scripts/update.sh --pulled
fi

. scripts/version.sh
echo "Building NETsync ${NETSYNC_VERSION:-?} (${NETSYNC_COMMIT:-?})"
docker compose build api
docker compose build web
docker compose build installer
echo "Restarting the containers"
docker compose up -d
echo "NETsync ${NETSYNC_VERSION:-} (${NETSYNC_COMMIT:-}) is running"
