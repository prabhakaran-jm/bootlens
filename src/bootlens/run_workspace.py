"""Private, exclusive host workspaces for the supported Linux execution path."""
from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import uuid


class WorkspaceError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RunWorkspace:
    run_id: str
    path: Path


def _absolute(path: Path) -> Path:
    p = Path(path).expanduser()
    if not p.is_absolute() or '..' in p.parts or str(p).startswith('//'):
        raise WorkspaceError('Work root must be an absolute path without parent traversal')
    return p


def _private(fd: int) -> None:
    s = os.fstat(fd)
    if s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700:
        raise WorkspaceError('Private directory must be owned by the current user and mode 0700')


@contextmanager
def _root_fd(work_root: Path, repo_root: Path):
    """No symlink components, no Git ancestor, create only the final root."""
    path = _absolute(work_root)
    repo = Path(repo_root).resolve(strict=True)
    if path == repo or repo in path.parents or path in repo.parents:
        raise WorkspaceError('Work root must be separate from the repository')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open('/', flags)
    try:
        for i, part in enumerate(path.parts[1:]):
            try:
                os.stat('.git', dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise WorkspaceError('Work root must not be inside a Git working tree')
            if i == len(path.parts)-2:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        try:
            os.stat('.git', dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise WorkspaceError('Work root must not be a Git working tree')
        _private(fd)
        yield path, fd
    except OSError as exc:
        raise WorkspaceError(f'Cannot access private work root (errno {exc.errno})') from exc
    finally:
        os.close(fd)


def create_workspace(work_root: Path, repo_root: Path, *, purpose: str = 'runs') -> RunWorkspace:
    if purpose not in ('runs', 'preflight'):
        raise WorkspaceError('Unsupported workspace purpose')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with _root_fd(work_root, repo_root) as (path, root):
        try:
            os.mkdir(purpose, 0o700, dir_fd=root)
        except FileExistsError:
            pass
        parent = os.open(purpose, flags, dir_fd=root)
        try:
            _private(parent)
            run_id = str(uuid.uuid4())
            # Fail closed on any collision; never reuse or overwrite.
            os.mkdir(run_id, 0o700, dir_fd=parent)
            child = os.open(run_id, flags, dir_fd=parent)
            try:
                _private(child)
                if purpose == 'runs':
                    for name in ('input', 'build', 'runtime'):
                        os.mkdir(name, 0o700, dir_fd=child)
                os.fsync(child)
            finally:
                os.close(child)
            return RunWorkspace(run_id, path / purpose / run_id)
        finally:
            os.close(parent)


def write_private(path: Path, data: bytes) -> None:
    """Create a new private file, never replace an existing path or symlink."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
