"""Legacy Block and monitor tools share the production artifact service."""
import sys
from capabilities import artifacts

sys.modules[__name__] = artifacts
