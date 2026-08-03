#!/usr/bin/env python3
"""Entry point — launch the trainer GUI."""
import sys
from pathlib import Path

# Ensure trainer package is importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

from gui import main

if __name__ == "__main__":
    main()
