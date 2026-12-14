"""KiraBridge versioned desktop bridge."""

from .release_versions import load_release_versions

__version__ = load_release_versions()["version"]
API_VERSION = "1"
LOCAL_APPROVAL_URL = "http://127.0.0.1:8766/"
