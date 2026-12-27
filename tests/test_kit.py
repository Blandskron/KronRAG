"""``kronrag init``: lo que la imagen da para copiar a un proyecto."""

import io
import subprocess
import sys
import tarfile
from pathlib import Path

from kronrag import kit

ROOT = Path(__file__).resolve().parent.parent


def test_the_folder_is_what_the_repository_has():
    output = io.BytesIO()
    kit.write(output)
    output.seek(0)
    with tarfile.open(fileobj=output) as archive:
        found = {
            entry.name: archive.extractfile(entry).read()
            for entry in archive.getmembers()
            if entry.isfile()
        }
        assert all(entry.name.split("/")[0] == "kronrag" for entry in archive.getmembers())
    assert found == {f"kronrag/{Path(name).name}": (ROOT / name).read_bytes() for name in kit.FILES}
    # PowerShell 5 lee las tildes solo con esta marca; y sh no admite finales de línea de Windows.
    assert found["kronrag/kronrag.ps1"].startswith(b"\xef\xbb\xbf")
    assert b"\r" not in found["kronrag/kronrag.sh"] + found["kronrag/preparar.py"]


def test_the_image_takes_each_file_and_no_secrets():
    """Uno a uno: ``deploy/local`` tiene un ``.env`` si alguien probó el kit ahí."""
    ignored = (ROOT / ".dockerignore").read_text("utf-8").splitlines()
    dockerfile = (ROOT / "Dockerfile").read_text("utf-8")
    assert ignored[0] == "*"
    for name in kit.FILES:
        assert f"!{name}" in ignored
        assert name in dockerfile
    assert not {"!deploy", "!deploy/local", "!docs"} & set(ignored)


def test_the_command_writes_only_the_archive():
    done = subprocess.run([sys.executable, "-m", "kronrag.cli", "init"], capture_output=True)
    assert done.returncode == 0, done.stderr
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        assert "kronrag/agente.md" in archive.getnames()
