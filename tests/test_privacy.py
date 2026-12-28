import subprocess
import sys
from pathlib import Path


def test_external_deny_list(monkeypatch, tmp_path):
    path = tmp_path / "terms"
    path.write_text("sHaRed BraIn\n")
    monkeypatch.setenv("HIVEMIND_DENY_FILE", str(path))
    script = Path(__file__).resolve().parents[1] / "scripts" / "privacy_scan.py"
    result = subprocess.run([sys.executable, script], text=True, capture_output=True)
    assert result.returncode == 1
    assert "private term" in result.stdout and "shared brain" not in result.stdout.lower()


def test_no_private_terms_warning(monkeypatch):
    monkeypatch.delenv("HIVEMIND_DENY_FILE", raising=False)
    script = Path(__file__).resolve().parents[1] / "scripts" / "privacy_scan.py"
    result = subprocess.run([sys.executable, script], text=True, capture_output=True)
    assert "Personal names are NOT checked" in result.stderr
