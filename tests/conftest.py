import shutil
import uuid
from pathlib import Path

import pytest


@pytest.fixture
def work_dir():
    # Inherit the workspace ACL on Windows, including restricted test runners.
    root = Path.cwd().resolve()
    path = root / (".test-" + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        assert path.resolve().parent == root
        shutil.rmtree(path)
