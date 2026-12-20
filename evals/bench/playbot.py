"""The player bot's command line (the bot itself is jevh/playbot.py, which the studio uses as its game checker):

    python evals/bench/playbot.py GAME --genre side|topdown [--json OUT] [--shots DIR]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from jevh.playbot import *  # noqa: E402,F401,F403
from jevh.playbot import main, run  # noqa: E402,F401

if __name__ == "__main__":
    raise SystemExit(main())
