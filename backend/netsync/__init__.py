import os

__version__ = "0.2.0"
# scripts/update.sh passes the full version (0.2.<commits since the line above changed>) and the git commit to the
# image builds; without them the plain version above is shown and the commit is empty.
__version__ = os.environ.get("NETSYNC_VERSION", "").strip()[:40] or __version__
__commit__ = os.environ.get("NETSYNC_COMMIT", "").strip()[:12]
