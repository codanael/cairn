"""Phase 7, step 5 (review): a connector script that runs outside Cairn, with copied files (docs/connectors.md).

Since ADR 0071, `cairn/recon/sdk.py` imports `read_secret` from `cairn/secrets.py`. A script outside Cairn copies
both files in the layout of docs/connectors.md (with the command-line loader of bundles, `load.py` and `bundle.py`,
when it uses it). The copy imports with the standard library only: `python -I -S` (no site packages, no environment,
not the installed Cairn).
"""

import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "cairn"
# The layout of docs/connectors.md (at its start): the files to copy, at these paths under a folder of the script.
LAYOUT = ("__init__.py", "secrets.py", "recon/__init__.py", "recon/sdk.py", "recon/bundle.py", "recon/load.py")

CHECK = """
import sys
sys.path.insert(0, sys.argv[1])
from cairn.recon.sdk import Config, HttpSink, Record, read_secret, run_connector
import cairn.recon.load
print(read_secret("token", {"CAIRN_SECRET_TOKEN": "s3"}))
outside = sorted(n for n, m in sys.modules.items() if n.split(".")[0] == "cairn"
                 and not str(getattr(m, "__file__", "") or "").startswith(sys.argv[1]))
assert not outside, outside
third = sorted(n for n in ("pydantic", "psycopg", "fastapi", "opentelemetry") if n in sys.modules)
assert not third, third
print("ok")
"""


def _copy(into: Path, files: tuple[str, ...]) -> None:
    for name in files:
        (into / "cairn" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC / name, into / "cairn" / name)


def test_the_copied_toolkit_imports_with_the_standard_library_only(tmp_path: Path) -> None:
    _copy(tmp_path, LAYOUT)
    done = subprocess.run(  # noqa: S603 (our own interpreter and a fixed script)
        [sys.executable, "-I", "-S", "-c", CHECK, str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["s3", "ok"]


def test_a_copy_without_secrets_py_fails_with_a_clear_name(tmp_path: Path) -> None:
    """What an author who copied `sdk.py` alone before ADR 0071 sees: the missing module is named."""
    _copy(tmp_path, tuple(n for n in LAYOUT if n != "secrets.py"))
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-S", "-c", CHECK, str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert done.returncode != 0
    assert "cairn.secrets" in done.stderr
