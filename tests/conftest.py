import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ASSETLENS_LLM", "heuristic")


@pytest.fixture(scope="session")
def corpus(tmp_path_factory):
    from assetlens.synth.generate import generate

    out = tmp_path_factory.mktemp("corpus")
    generate(out)
    return out
