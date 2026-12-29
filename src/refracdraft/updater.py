"""Official GitHub release updates for the Windows portable Standard edition."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
from tempfile import mkdtemp
from threading import Event, Lock
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

from refracdraft.release import RELEASES_API, RELEASES_URL, app_version

MAX_PACKAGE = 600 * 1024 * 1024
MAX_UNPACKED = 2 * 1024 * 1024 * 1024
EXE = "RefracDraft-Standard.exe"
ENGINE = "RefracDraft-Engine.exe"
ROOT_NAME = "RefracDraft-Standard"
UPDATE_PREFIX = "RefracDraft-Update-"
CHUNK = 256 * 1024
TAG = re.compile(r"standard-v(\d+)\.(\d+)\.(\d+)")
HOSTS = {"github.com", "api.github.com", "release-assets.githubusercontent.com",
         "objects.githubusercontent.com", "github-releases.githubusercontent.com"}


@dataclass(frozen=True)
class Release:
    tag: str
    url: str
    size: int
    digest: str = ""

    @property
    def version(self):
        return self.tag.removeprefix("standard-v")


class Cancelled(Exception):
    pass


def _request(url, *, method="GET", headers=None, timeout=15):
    return urlopen(Request(url, method=method, headers={
        "User-Agent": "RefracDraft-Standard/" + app_version(),
        "Accept-Encoding": "identity", **(headers or {}),
    }), timeout=timeout)


def _official(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.hostname in HOSTS and not parsed.username and not parsed.password


def _response_ok(response):
    if not _official(response.geturl()):
        raise ValueError("更新请求被重定向到非官方地址")


def _asset_url(tag):
    return f"{RELEASES_URL}/download/{tag}/RefracDraft-Standard-Windows-x64-portable-{tag.removeprefix('standard-')}.zip"


def _check_size(size):
    if not 0 < size <= MAX_PACKAGE:
        raise ValueError("更新包大小异常")
    return size


def _is_newer(tag):
    match = TAG.fullmatch(tag)
    current = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(b\d+)?", app_version())
    if not match:
        raise ValueError("不是标准版正式发布")
    return current is None or tuple(map(int, match.groups())) + (True,) > (
        *map(int, current.groups()[:3]), current[4] is None)


def check_latest():
    """Public Latest first (no API quota), verified asset HEAD, REST fallback."""
    try:
        with _request(RELEASES_URL + "/latest", timeout=8) as reply:
            final = reply.geturl()
            prefix = RELEASES_URL + "/tag/"
            if not final.startswith(prefix):
                raise ValueError("发布页重定向异常")
            tag = final[len(prefix):]
        if not _is_newer(tag):
            return None
        url = _asset_url(tag)
        with _request(url, method="HEAD", timeout=8) as reply:
            _response_ok(reply)
            size = _check_size(int(reply.headers.get("Content-Length", "0")))
        return Release(tag, url, size)
    except (OSError, ValueError):
        pass
    with _request(RELEASES_API, headers={"Accept": "application/vnd.github+json"}, timeout=12) as reply:
        _response_ok(reply)
        releases = json.loads(reply.read(4 * 1024 * 1024))
    if not isinstance(releases, list):
        raise ValueError("发布列表格式错误")
    candidates = []
    for release in releases:
        tag = release.get("tag_name", "")
        if release.get("draft") or release.get("prerelease") or not TAG.fullmatch(tag):
            continue
        url = _asset_url(tag)
        for asset in release.get("assets", []):
            if asset.get("browser_download_url") != url:
                continue
            candidates.append(Release(tag, url, _check_size(int(asset.get("size", 0))),
                                      asset.get("digest") or ""))
    if not candidates:
        raise ValueError("未找到标准版正式更新包")
    latest = max(candidates, key=lambda item: tuple(map(int, TAG.fullmatch(item.tag).groups())))
    return latest if _is_newer(latest.tag) else None


def fetch_release_notes(release):
    """Optional release notes; failure never prevents an update."""
    if not TAG.fullmatch(release.tag):
        return ""
    url = RELEASES_API.split("?", 1)[0] + "/tags/" + release.tag
    try:
        with _request(url, headers={"Accept": "application/vnd.github+json"}, timeout=6) as reply:
            _response_ok(reply)
            data = json.loads(reply.read(1024 * 1024))
        if isinstance(data, dict) and data.get("tag_name") == release.tag:
            return str(data.get("body") or "").strip()
    except (OSError, ValueError, TypeError):
        pass
    return ""


def _check_cancel(cancel):
    if cancel.is_set():
        raise Cancelled("已取消更新")


def _ranges(size, count=4):
    return [(size * i // count, size * (i + 1) // count - 1) for i in range(count)]


def _range_header(start, end, size):
    return f"bytes {start}-{end}/{size}"


def _read_response(response, destination, expected, notify, cancel, stop):
    received = 0
    with destination.open("wb") as output:
        while True:
            _check_cancel(cancel)
            _check_cancel(stop)
            data = response.read(CHUNK)
            if not data:
                break
            received += len(data)
            if received > expected:
                raise IOError("下载数据超出声明大小")
            output.write(data)
            notify(len(data))
    if received != expected:
        raise IOError("更新包下载不完整")


def download_package(release, destination, progress, cancel):
    """Four concurrent byte ranges when the official server supports them."""
    _check_size(release.size)
    if not TAG.fullmatch(release.tag) or release.url != _asset_url(release.tag):
        raise ValueError("更新包地址不匹配")
    destination = Path(destination)
    received = 0
    lock = Lock()
    stop = Event()

    def notify(delta):
        nonlocal received
        with lock:
            received += delta
            progress(received, release.size)

    def part_download(index, start, end, etag):
        headers = {"Range": f"bytes={start}-{end}"}
        if etag:
            headers["If-Range"] = etag
        with _request(release.url, headers=headers) as reply:
            _response_ok(reply)
            if reply.status != 206 or reply.headers.get("Content-Range") != _range_header(start, end, release.size):
                raise IOError("服务器未正确返回分段数据")
            if etag and reply.headers.get("ETag") != etag:
                raise IOError("更新包版本在下载期间发生变化")
            part = destination.with_name(destination.name + f".part{index}")
            _read_response(reply, part, end - start + 1, notify, cancel, stop)
            return part

    try:
        try:
            _check_cancel(cancel)
            with _request(release.url, headers={"Range": "bytes=0-0"}) as probe:
                _response_ok(probe)
                if probe.status != 206 or probe.headers.get("Content-Range") != _range_header(0, 0, release.size):
                    raise IOError("服务器不支持分段下载")
                etag = probe.headers.get("ETag", "")
                if etag.startswith("W/"):
                    etag = ""
            if release.size < 4 * 1024 * 1024:
                raise IOError("小文件使用单连接")
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(part_download, i, start, end, etag)
                           for i, (start, end) in enumerate(_ranges(release.size))]
                try:
                    parts = [future.result() for future in futures]
                except BaseException:
                    stop.set()
                    raise
            with destination.open("wb") as output:
                for part in parts:
                    _check_cancel(cancel)
                    with part.open("rb") as source:
                        shutil.copyfileobj(source, output, CHUNK)
        except (OSError, ValueError, Cancelled):
            _check_cancel(cancel)
            stop.clear()
            received = 0
            progress(0, release.size)
            with _request(release.url) as reply:
                _response_ok(reply)
                if reply.status != 200:
                    raise IOError("更新包请求失败")
                _read_response(reply, destination, release.size, notify, cancel, stop)
        _check_cancel(cancel)
        if destination.stat().st_size != release.size:
            raise IOError("更新包大小校验失败")
        if release.digest:
            algorithm, _, expected = release.digest.partition(":")
            if algorithm != "sha256" or not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
                raise ValueError("更新包摘要格式异常")
            with destination.open("rb") as stream:
                digest = hashlib.sha256()
                while data := stream.read(CHUNK):
                    _check_cancel(cancel)
                    digest.update(data)
            if digest.hexdigest().lower() != expected.lower():
                raise IOError("更新包 SHA-256 校验失败")
    finally:
        for index in range(4):
            destination.with_name(destination.name + f".part{index}").unlink(missing_ok=True)


def _extract_package(archive_path, stage, cancel):
    seen = set()
    total = 0
    with ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            _check_cancel(cancel)
            raw = entry.filename.rstrip("/")
            path = PurePosixPath(raw)
            if (not raw or "\\" in raw or path.is_absolute() or path.parts[0] != ROOT_NAME
                or any(part in ("", ".", "..") or ":" in part or part.endswith((".", " "))
                       or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.IGNORECASE)
                       for part in raw.split("/"))
                or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError("更新包包含不安全路径")
            relative = path.parts[1:]
            if not relative:
                if not entry.is_dir():
                    raise ValueError("更新包目录结构错误")
                continue
            key = "/".join(relative).casefold()
            if key in seen:
                raise ValueError("更新包包含重复路径")
            seen.add(key)
            target = stage.joinpath(*relative)
            total += entry.file_size
            if total > MAX_UNPACKED:
                raise ValueError("解压大小超过限制")
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as output:
                while data := source.read(CHUNK):
                    _check_cancel(cancel)
                    output.write(data)
    if not (stage / EXE).is_file() or not (stage / "_internal").is_dir():
        raise ValueError("更新包缺少便携程序或运行库")


def download_and_stage(release, progress, cancel, status=lambda _text: None):
    root = Path(mkdtemp(prefix=UPDATE_PREFIX))
    try:
        archive = root / "update.zip"
        stage = root / "package"
        stage.mkdir()
        download_package(release, archive, progress, cancel)
        status("正在校验并解压更新包…")
        _extract_package(archive, stage, cancel)
        version_file = stage / "_internal" / "assets" / "build-version.txt"
        if version_file.read_text(encoding="ascii").strip() != release.version:
            raise ValueError("更新包内部版本号不匹配")
        archive.unlink()
        return stage
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def _wait_process(pid):
    if sys.platform != "win32":
        raise OSError("仅支持 Windows 便携版原地更新")
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:
            return
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(handle, 180_000) != 0:
            raise TimeoutError("等待旧程序退出失败")
    finally:
        kernel.CloseHandle(handle)


def _spawn(exe, args, cwd):
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    return subprocess.Popen([str(exe), *map(str, args)], cwd=str(cwd), env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def can_install():
    return sys.platform == "win32" and getattr(sys, "frozen", False) and Path(sys.executable).name in {EXE, ENGINE}


def start_installer(stage):
    if not can_install():
        raise OSError("仅打包后的 Windows 便携版支持原地更新")
    stage = Path(stage).resolve()
    target = Path(sys.executable).resolve().parent
    if not (stage / EXE).is_file() or not (target / EXE).is_file():
        raise ValueError("更新路径无效")
    # Verify writable before closing the user's running application.
    probe = target / (".update-permission-" + str(os.getpid()))
    with probe.open("xb"):
        pass
    probe.unlink()
    _spawn(stage / EXE, ["--apply-update", os.getpid(), target, stage], stage)


def install_files(stage, target, launch):
    """Replace packaged files with rollback; never overwrite user rules/fonts."""
    stage, target = Path(stage), Path(target)
    backup = stage.parent / "backup"
    backup.mkdir()
    changed = []
    try:
        files = sorted((p for p in stage.rglob("*") if p.is_file()),
                       key=lambda p: p.name.casefold() == EXE.casefold())
        for source in files:
            relative = source.relative_to(stage)
            destination = target / relative
            if destination.exists() and (relative.parts[0].casefold() == "fonts"
                                         or relative.as_posix().casefold() == "rules.toml"):
                continue
            if not destination.resolve().is_relative_to(target.resolve()):
                raise ValueError("目标目录包含不安全的重定向路径")
            destination.parent.mkdir(parents=True, exist_ok=True)
            previous = backup / relative
            existed = destination.exists()
            if existed:
                previous.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, previous)
            # Stage each replacement beside its target so os.replace is atomic.
            from tempfile import NamedTemporaryFile
            with NamedTemporaryFile(prefix=".refracdraft-", dir=destination.parent, delete=False) as output:
                temporary = Path(output.name)
            try:
                with temporary.open("wb") as output, source.open("rb") as input_file:
                    shutil.copyfileobj(input_file, output, CHUNK)
                shutil.copystat(source, temporary)
                temporary.replace(destination)
                changed.append((destination, previous if existed else None))
            finally:
                temporary.unlink(missing_ok=True)
        launch()
    except BaseException:
        for destination, previous in reversed(changed):
            if previous is None:
                destination.unlink(missing_ok=True)
            else:
                shutil.copy2(previous, destination)
        raise


def apply_update(pid, target, stage):
    stage, target = Path(stage).resolve(), Path(target).resolve()
    if (Path(sys.executable).resolve() not in {stage / EXE, stage / ENGINE} or stage.name != "package"
        or not stage.parent.name.startswith(UPDATE_PREFIX)
        or not (target / EXE).is_file() or target.is_relative_to(stage.parent)):
        raise ValueError("更新参数异常")
    _wait_process(int(pid))
    install_files(stage, target, lambda: _spawn(
        target / EXE, ["--cleanup-update", stage.parent, os.getpid()], target))


def cleanup_update(root, pid):
    root = Path(root).resolve()
    from tempfile import gettempdir
    if root.parent != Path(gettempdir()).resolve() or not root.name.startswith(UPDATE_PREFIX):
        return
    _wait_process(int(pid))
    shutil.rmtree(root, ignore_errors=True)
