import os
import sys
import tempfile
from pathlib import Path

# Keep tests away from the real user folder and keychain-stored settings.
os.environ.setdefault("TARJUMAN_HOME", tempfile.mkdtemp(prefix="tarjuman-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
