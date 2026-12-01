import os
import sys
import tempfile
from pathlib import Path

# Tests schreiben nie in den echten AppData-Ordner
os.environ["CLIPFORGE_HOME"] = tempfile.mkdtemp(prefix="clipforge_test_")
os.environ.setdefault("GLOG_minloglevel", "2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
