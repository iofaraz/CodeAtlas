from pathlib import Path
import subprocess
import sys


def test_build_autocomplete_cli_imports_from_outside_repository(tmp_path):
    repository_root = Path(__file__).resolve().parents[2]
    script = repository_root / "scripts" / "build_autocomplete.py"

    result = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "--lexicon" in result.stdout
    assert "--output" in result.stdout
