"""Einstiegspunkt für ``python -m veritas_trust_layer``."""

from .pipeline.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
