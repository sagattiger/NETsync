# Sourced by update.sh: works out the version and commit of this checkout and exports them for the image builds.
#
# The major.minor part comes from __version__ in backend/netsync/__init__.py. The last number counts the commits
# since that line last changed, so every commit raises it: 0.2.0, 0.2.1, ... Changing the line to "0.3.0" starts
# the count again at 0.3.0.
NETSYNC_COMMIT=$(git rev-parse --short HEAD 2>/dev/null || true)
_base=$(sed -n 's/^__version__ = "\([0-9]*\.[0-9]*\)\.[0-9]*"$/\1/p' backend/netsync/__init__.py)
_since=$(git log -1 --format=%H -G'^__version__ = "' -- backend/netsync/__init__.py 2>/dev/null || true)
_count=$( [ -n "$_since" ] && git rev-list --count "$_since..HEAD" 2>/dev/null || true)
NETSYNC_VERSION=$( [ -n "$_base" ] && [ -n "$_count" ] && echo "$_base.$_count" || true)
export NETSYNC_COMMIT NETSYNC_VERSION
unset _base _since _count
