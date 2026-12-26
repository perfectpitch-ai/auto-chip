"""Stable Python API shipped with the host, not with a particular Base."""
from .client import BaseClient, ProtocolError

__all__ = ['BaseClient', 'ProtocolError']
