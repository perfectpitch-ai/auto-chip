"""Compatibility alias for the shared workspace rules."""
import sys
from capabilities import collab_workspace

sys.modules[__name__] = collab_workspace
