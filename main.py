#!/usr/bin/env python3
"""Entry point for riglet (cutout rig editor + exporter).

Editor:   python main.py            (or: python -m riglet / riglet)
Export:   python -m riglet --export rig.json out.webm
Rig:      python -m riglet --rig
"""

from riglet.app import main

if __name__ == "__main__":
    main()
