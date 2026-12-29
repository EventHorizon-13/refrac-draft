from io import BytesIO
import hashlib
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest

from refracdraft import updater


class Response(BytesIO):
    def __init__(self, data=b"", *, status=200, headers=None, url="https://github.com/test"):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}
        self.url = url

    def geturl(self):
        return self.url


def release_for(data, digest=True):
    tag = "standard-v0.9.0"
    return updater.Release(tag, updater._asset_url(tag), len(data),
                           "sha256:" + hashlib.sha256(data).hexdigest() if digest else "")


def test_public_latest_first_and_asset_size(monkeypatch):
    monkeypatch.setattr(updater, "app_version", lambda: "0.5.2")
    data = b"test"
    release = release_for(data)
    calls = []

    def request(url, *, method="GET", **kwargs):
        calls.append((url, method))
        if url == updater.RELEASES_URL + "/latest":
            return Response(url=updater.RELEASES_URL + "/tag/" + release.tag)
        assert url == release.url and method == "HEAD"
        return Response(headers={"Content-Length": str(len(data))}, url=url)

    monkeypatch.setattr(updater, "_request", request)
    found = updater.check_latest()
    assert (found.tag, found.url, found.size) == (release.tag, release.url, release.size)
    assert len(calls) == 2


def test_api_fallback_ignores_beta_and_checks_digest(monkeypatch):
    import json
    monkeypatch.setattr(updater, "app_version", lambda: "0.5.2")
    release = release_for(b"test")

    def request(url, **kwargs):
        if url != updater.RELEASES_API:
            raise OSError("public unavailable")
        payload = [{"tag_name": "standard-v1.0.0", "prerelease": True},
                   {"tag_name": release.tag, "assets": [{"browser_download_url": release.url,
                    "size": release.size, "digest": release.digest}]}]
        return Response(json.dumps(payload).encode(), url=url)

    monkeypatch.setattr(updater, "_request", request)
    assert updater.check_latest() == release


def test_parallel_ranges_and_hash(monkeypatch, tmp_path):
    data = bytes(range(256)) * 20000
    release = release_for(data)
    requested = []

    def request(url, *, headers=None, **kwargs):
        assert url == release.url
        start, end = map(int, headers["Range"].removeprefix("bytes=").split("-"))
        requested.append((start, end))
        return Response(data[start:end+1], status=206, url=url,
                        headers={"Content-Range": f"bytes {start}-{end}/{len(data)}", "ETag": '"abc"'})

    monkeypatch.setattr(updater, "_request", request)
    updates = []
    path = tmp_path / "package.zip"
    updater.download_package(release, path, lambda done, total: updates.append((done, total)), Event())
    assert path.read_bytes() == data
    assert sorted(requested) == sorted([(0, 0), *updater._ranges(len(data))])
    assert updates[-1] == (len(data), len(data))
    assert not list(tmp_path.glob("*.part*"))


def test_range_fallback_and_incomplete_download(monkeypatch, tmp_path):
    data = b"x" * 5_000_000
    release = release_for(data)
    calls = []

    def request(url, *, headers=None, **kwargs):
        calls.append(headers)
        return Response(data, url=url)

    monkeypatch.setattr(updater, "_request", request)
    path = tmp_path / "package.zip"
    updater.download_package(release, path, lambda *_: None, Event())
    assert calls == [{"Range": "bytes=0-0"}, None]
    assert path.read_bytes() == data
    monkeypatch.setattr(updater, "_request", lambda url, **kwargs: Response(data[:-1], url=url))
    with pytest.raises(OSError, match="不完整"):
        updater.download_package(release, path, lambda *_: None, Event())


def test_cancellation_prevents_download(monkeypatch, tmp_path):
    release = release_for(b"test")
    cancel = Event()
    cancel.set()
    monkeypatch.setattr(updater, "_request", lambda *a, **kw: pytest.fail("cancelled request"))
    with pytest.raises(updater.Cancelled):
        updater.download_package(release, tmp_path / "cancel.zip", lambda *_: None, cancel)


def test_zip_path_traversal_rejected(tmp_path):
    path = tmp_path / "update.zip"
    with ZipFile(path, "w") as zip:
        zip.writestr("RefracDraft-Standard/../escape.txt", "bad")
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(ValueError, match="不安全路径"):
        updater._extract_package(path, stage, Event())
    assert not (tmp_path / "escape.txt").exists()


def test_install_preserves_rules_and_rolls_back(tmp_path):
    stage = tmp_path / "package"
    target = tmp_path / "installed"
    for root in (stage, target):
        (root / "fonts").mkdir(parents=True)
        (root / "_internal").mkdir()
    (stage / updater.EXE).write_bytes(b"new")
    (target / updater.EXE).write_bytes(b"old")
    (stage / "rules.toml").write_text("new rules")
    (target / "rules.toml").write_text("custom rules")
    (stage / "fonts" / "README.txt").write_text("new fonts")
    (target / "fonts" / "README.txt").write_text("custom fonts")
    (target / "project.json").write_text("project")
    (stage / "_internal" / "new.bin").write_bytes(b"new runtime")

    def fail():
        raise OSError("launch failed")

    with pytest.raises(OSError, match="launch failed"):
        updater.install_files(stage, target, fail)
    assert (target / updater.EXE).read_bytes() == b"old"
    assert not (target / "_internal" / "new.bin").exists()
    assert (target / "rules.toml").read_text() == "custom rules"
    assert (target / "fonts" / "README.txt").read_text() == "custom fonts"
    assert (target / "project.json").read_text() == "project"


def test_install_recovery_after_actual_process_exit(tmp_path):
    import subprocess
    import sys
    from refracdraft.update_transaction import install_transaction, ROOT, ACTIVE, JOURNAL
    package = tmp_path / "package"
    target = tmp_path / "target"
    root = target / ROOT
    for p in (package, target):
        (p / "_internal").mkdir(parents=True)
    root.mkdir()
    for name in (updater.EXE, updater.ENGINE, "_internal/library.bin"):
        (package / name).write_bytes(b"new")
        (target / name).write_bytes(b"old")
    (target / "rules.toml").write_text("mine")
    (package / "rules.toml").write_text("theirs")
    command = r"""
import os,sys
from pathlib import Path
from refracdraft.update_transaction import install_transaction
def kill(phase,done,total,detail):
    if phase=="install" and done==2:
        os._exit(37)
install_transaction(*(Path(x) for x in sys.argv[1:]),progress=kill)
"""
    result = subprocess.run([sys.executable, "-c", command, str(package), str(target), str(root)])
    assert result.returncode == 37
    assert (root / ACTIVE).exists() and (root / JOURNAL).exists()
    assert (target / updater.EXE).read_bytes() == b"new"
    assert (target / "_internal/library.bin").read_bytes() == b"old"
    phases = []
    install_transaction(package, target, root, lambda *args: phases.append(args))
    assert not (root / ACTIVE).exists()
    assert (target / "_internal/library.bin").read_bytes() == b"new"
    assert (target / "rules.toml").read_text() == "mine"
    assert any(p[0] == "rollback" for p in phases)
    for phase in ("install","verify"):
        counts=[p[1] for p in phases if p[0]==phase]
        assert counts==list(range(4))
