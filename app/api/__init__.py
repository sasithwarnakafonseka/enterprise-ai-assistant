"""api module."""
__version__ = "1.3.0"
# Cross-module requirements, checked at API start-up and in CI (scripts/module_versions.py)
REQUIRES = {"agents": ">=1.0.0", "security": ">=1.1.0"}  # 1.1.0: server-side sessions
