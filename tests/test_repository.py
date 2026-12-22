"""Nothing private may end up in the repository. Runs on the files Git would upload."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_FILE = re.compile(
    r"(^|/)(\.skyhover|\.freefall|logs|voices|models|datasets|training|dist|build)/"
    r"|(^|/)(keys|settings|memory|workflows|job|connectors|phones)\.json$|(^|/)\.env"
    r"|\.(log|jsonl|wav|mp3|m4a|flac|ogg|mp4|mkv|onnx|gguf|safetensors|pt|pem|key|exe|zip)$",
    re.I,
)
SECRET = re.compile(
    r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|AIza[\w-]{35}|AKIA[A-Z0-9]{16}"
    r"|hf_[A-Za-z0-9]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|[A-Za-z]:[\\/]+Users[\\/]+(?!Public\b|me\b|you\b|user\b|name\b)[A-Za-z]\w+"
    r"|[\w.+-]+@(?:gmail|outlook|hotmail|live|yahoo|icloud|proton)\.\w+",
    re.I,
)


@pytest.fixture(scope="module")
def files():
    if not shutil.which("git") or not (ROOT / ".git").exists():
        pytest.skip("not a Git checkout")
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode("utf-8")
    return [name for name in out.split("\0") if name and (ROOT / name).is_file()]


def test_no_private_files(files):
    assert [name for name in files if PRIVATE_FILE.search(name)] == []


def test_no_secrets_or_personal_details(files):
    found = []
    for name in files:
        data = (ROOT / name).read_bytes()
        if b"\0" not in data:
            text = data.decode("utf-8", "replace")
            found += [f"{name}:{text.count(chr(10), 0, m.start()) + 1}" for m in SECRET.finditer(text)]
    assert found == []


def test_the_check_notices_private_things():
    for name in ("skyhover.log", "a/keys.json", ".skyhover/job.json", "voices/x.bin", "clip.wav"):
        assert PRIVATE_FILE.search(name), name
    for text in ("sk-" + "ant-" + "a1B2" * 8, "C:" + "\\Users\\Someone", "someone" + "@gmail.com"):
        assert SECRET.search(text), text
