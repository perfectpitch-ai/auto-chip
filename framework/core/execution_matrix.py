"""Compatibility alias. Existing imports and patches share the L2 module."""
import sys

from capabilities import execution_matrix

sys.modules[__name__] = execution_matrix
