"""Durable per-file replacement, rollback journal, and truthful install progress."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile

ROOT = ".refracdraft-update"
ACTIVE = "active"
BACKUP = "backup"
JOURNAL = "journal.jsonl"
PACKAGE = "package"
COMPLETE = "completed"
EXE = "RefracDraft-Standard.exe"
ENGINE = "RefracDraft-Engine.exe"
CHUNK = 1024 * 1024


def _notify(_phase, _completed, _total, _detail):
    pass


def _safety(path, directory):
    if not path.resolve().is_relative_to(directory.resolve()):
        raise ValueError("更新目录包含不安全的重定向路径")
    return path


def _atomic_copy(source, destination):
    """Keep destination old or new if killed during copy. Flush data before rename."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".refracdraft-", dir=destination.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with source.open("rb") as reader, temporary.open("wb") as writer:
            shutil.copyfileobj(reader, writer, CHUNK)
            writer.flush()
            os.fsync(writer.fileno())
        shutil.copystat(source, temporary)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _planned_files(package, target):
    # Install bootstrap first, then confirm the old engine is not still running.
    # It guards any new launch before a library is replaced.
    def order(p):
        name = p.relative_to(package).as_posix().casefold()
        return (-2 if name == EXE.casefold() else -1 if name == ENGINE.casefold() else 0, name)
    files = []
    for source in sorted((p for p in package.rglob("*") if p.is_file()), key=order):
        relative = source.relative_to(package)
        if relative.parts[0].casefold() in {ROOT.casefold(), ".refracdraft-install.lock", ".refracdraft-running.lock"}:
            raise ValueError("更新包包含保留的安装路径")
        destination = _safety(target / relative, target)
        if destination.exists() and (relative.parts[0].casefold() == "fonts"
                                     or relative.as_posix().casefold() == "rules.toml"):
            continue
        files.append(relative)
    return files


def _mark(path):
    with path.open("xb") as stream:
        stream.write(b"RefracDraft update transaction\n")
        stream.flush()
        os.fsync(stream.fileno())


def _records(journal):
    if not journal.exists():
        return []
    records = []
    for line in journal.read_bytes().splitlines(keepends=True):
        # Incomplete tail means fsync() didn't complete; no target was changed.
        if not line.endswith(b"\n"):
            break
        record = json.loads(line)
        relative = Path(record["path"])
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError("安装恢复记录损坏")
        records.append((relative, bool(record["existed"])))
    return records


def rollback(root, target, progress=_notify):
    """Idempotent even if terminated during recovery; keep all backups on error."""
    journal, backup = root / JOURNAL, root / BACKUP
    records = _records(journal)
    progress("rollback", 0, len(records), "正在恢复安装前版本")
    for done, (relative, existed) in enumerate(reversed(records), 1):
        destination = _safety(target / relative, target)
        if existed:
            previous = _safety(backup / relative, backup)
            if not previous.is_file():
                raise OSError(f"找不到恢复文件：{relative}")
            # If the failure was a locked file that was never replaced, do not
            # try to overwrite it just to restore identical content.
            if not destination.is_file() or not same_file(previous, destination):
                _atomic_copy(previous, destination)
        elif destination.exists():
            destination.unlink()
        progress("rollback", done, len(records), str(relative))
    # Remove journal only when every rollback operation has succeeded; marker
    # remains while a retry is still pending.
    journal.unlink(missing_ok=True)
    if backup.exists():
        shutil.rmtree(backup)


def same_file(first, second):
    if first.stat().st_size != second.stat().st_size:
        return False
    with first.open("rb") as actual, second.open("rb") as expected:
        while True:
            block = actual.read(CHUNK)
            if block != expected.read(CHUNK):
                return False
            if not block:
                return True


def prepare_package(source, root, progress=_notify):
    """Copy recovery runtime into durable installation directory *before* mutation."""
    package = root / PACKAGE
    if source.resolve() == package.resolve():
        return package
    temporary = root / "prepare"
    if temporary.exists():
        shutil.rmtree(temporary)
    files = [p for p in source.rglob("*") if p.is_file()]
    for done, current in enumerate(files, 1):
        relative = current.relative_to(source)
        destination = _safety(temporary / relative, temporary)
        _atomic_copy(current, destination)
        progress("prepare", done, len(files), str(relative))
    if not (temporary / EXE).is_file() or not (temporary / ENGINE).is_file():
        raise ValueError("更新包缺少原生启动器或程序引擎")
    if package.exists():
        shutil.rmtree(package)
    temporary.replace(package)
    return package


def install_transaction(package, target, root, progress=_notify, *, before_engine=lambda: None,
                        on_verified=lambda: None, retain_on_failure=False):
    """Caller holds OS locks. Journal and marker constitute a recovery transaction."""
    package, target, root = Path(package), Path(target), Path(root)
    marker, journal, backup = root / ACTIVE, root / JOURNAL, root / BACKUP
    files = _planned_files(package, target)
    (root / COMPLETE).unlink(missing_ok=True)
    if marker.exists():
        rollback(root, target, progress)
    else:
        _mark(marker)
    try:
        backup.mkdir(exist_ok=True)
        # A durable record precedes every mutation. On crash, replay restores
        # the full original version, including files which did not yet exist.
        with journal.open("ab") as log:
            progress("install", 0, len(files), "正在替换程序文件")
            for done, relative in enumerate(files, 1):
                source = package / relative
                destination = _safety(target / relative, target)
                if relative.as_posix().casefold() == ENGINE.casefold():
                    before_engine()
                existed = destination.exists()
                if existed:
                    _atomic_copy(destination, _safety(backup / relative, backup))
                record = json.dumps({"path": relative.as_posix(), "existed": existed}, ensure_ascii=False)
                log.write((record + "\n").encode("utf-8"))
                log.flush()
                os.fsync(log.fileno())
                _atomic_copy(source, destination)
                progress("install", done, len(files), str(relative))
        progress("verify", 0, len(files), "正在逐项校验已安装文件")
        for done, relative in enumerate(files, 1):
            if not same_file(package / relative, target / relative):
                raise OSError(f"安装后校验不一致：{relative}")
            progress("verify", done, len(files), str(relative))
        on_verified()
        # Commit point: all installed files verified. Never block a good
        # runtime because housekeeping of an old backup later failed.
        _mark(root / COMPLETE)
        marker.unlink()
    except BaseException as problem:
        (root / COMPLETE).unlink(missing_ok=True)
        try:
            rollback(root, target, progress)
            # The complete older version is safe again; retry from the still
            # intact recovery package. Keep active only if rollback failed.
            marker.unlink(missing_ok=True)
        except BaseException as recovery:
            raise OSError(f"安装中断，恢复尚未完成（请重试）：{recovery}") from problem
        if not retain_on_failure:
            try:
                shutil.rmtree(backup)
            except OSError:
                pass
        raise
    else:
        try:
            journal.unlink(missing_ok=True)
            shutil.rmtree(backup)
        except OSError:
            pass
