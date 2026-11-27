"""
Starts the maintenance app (osgl.maintenance.app) with: python -m osgl.maintenance
"""

import sys

from osgl.maintenance.app import main

if __name__ == "__main__":
    sys.exit(main())
