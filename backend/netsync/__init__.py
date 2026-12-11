import os

__version__ = "0.2.0"
# The git commit the image was built from (docker compose passes it as a build argument); empty when unknown.
__commit__ = os.environ.get("NETSYNC_COMMIT", "").strip()[:12]
