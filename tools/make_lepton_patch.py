#!/usr/bin/env python3
"""Writes tools/q2apps/lepton-patch.sh: the Lepton edits of image/src/init/init, to run on the live headset."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent


def script():
    init = (ROOT / 'image/src/init/init').read_text(encoding='utf-8')
    block = re.search(r'^LL="\$NR/home/steamos.*?(?=^# desk-262: Android)', init, re.M | re.S)[0]
    return ('#!/bin/bash\n# Made by tools/make_lepton_patch.py from image/src/init/init: edit it there.\n'
            'NR=""; log() { echo "$*"; }\n' + block)


if __name__ == '__main__':
    (ROOT / 'tools/q2apps/lepton-patch.sh').write_text(script(), encoding='utf-8', newline='\n')
