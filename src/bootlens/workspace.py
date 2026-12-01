"""M2.3: bounded Linux workspace snapshots and deterministic input digests."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Iterable

from .contracts import ContractError, MAX_BYTES, MAX_LINE_BYTES, parse_contract

MAX_FILES = 32  # includes the contract
SCHEMA_VERSION = 1
PARSER_VERSION = 1  # grammar v1; parser implementation follows in M2.4
CONTRACT_SUFFIXES = frozenset({".json", ".yaml", ".yml"})
STARTUP_SUFFIXES = frozenset({".build", ".sh"})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: object) -> bytes:
    """Canonical encoding for already validated v1 data (not a validator)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass(frozen=True, slots=True)
class FileSnapshot:
    path: str  # normalized workspace-relative POSIX path
    data: bytes

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.data)

    @property
    def text(self) -> str:
        return self.data.decode("utf-8")


@dataclass(frozen=True, slots=True)
class InputSnapshot:
    contract_file: FileSnapshot
    startup_files: tuple[FileSnapshot, ...]
    canonical_contract: bytes

    @property
    def contract(self) -> dict:
        """Return a fresh decoded copy, never the stored mutable object."""
        return json.loads(self.canonical_contract)

    @property
    def contract_sha256(self) -> str:
        return sha256_bytes(self.canonical_contract)

    @property
    def config_manifest(self) -> list[dict[str, str]]:
        return [{"path": f.path, "sha256": f.sha256} for f in self.startup_files]

    @property
    def config_sha256(self) -> str:
        return sha256_bytes(canonical_json(self.config_manifest))

    @property
    def input_manifest(self) -> dict:
        """Input identity only; M4 adds the build and plan identity separately."""
        return {
            "schema_version": SCHEMA_VERSION,
            "parser_version": PARSER_VERSION,
            "contract_file": {"path": self.contract_file.path,
                              "sha256": self.contract_file.sha256},
            "contract_sha256": self.contract_sha256,
            "config_sha256": self.config_sha256,
            "startup_files": self.config_manifest,
        }

    @property
    def input_manifest_sha256(self) -> str:
        return sha256_bytes(canonical_json(self.input_manifest))


def _relative(root: Path, selected: str | Path, suffixes: frozenset[str]) -> str:
    if not isinstance(selected, (str, Path)):
        raise ContractError("INVALID_PATH", "Expected a workspace file path")
    raw = str(selected)
    if (not raw or "\\" in raw or any(not c.isprintable() for c in raw)
            or ".." in raw.split("/")):
        raise ContractError("INVALID_PATH", "Invalid path or traversal component")
    try:
        raw.encode("utf-8", errors="strict")
        p = Path(raw)
        if p.is_absolute():
            p = p.relative_to(root)
        if not p.parts or p.suffix not in suffixes:
            raise ValueError("Unsupported file type")
        return p.as_posix()
    except (ValueError, UnicodeError) as exc:
        raise ContractError("INVALID_PATH", "Path outside workspace or unsupported file type") from exc


def _fingerprint(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _read_file(root_fd: int, rel: str) -> FileSnapshot:
    """Pin the selected inode before opening for data; never follow user symlinks."""
    directory = os.dup(root_fd)
    pinned = data_fd = None
    try:
        parts = rel.split("/")
        for component in parts[:-1]:
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY |
                              os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
            os.close(directory)
            directory = next_fd
        # O_PATH avoids opening FIFOs, devices or sockets for data.
        pinned = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                         dir_fd=directory)
        before = os.fstat(pinned)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ContractError("INVALID_PATH", f"Not a single-link regular file: {rel}")
        if before.st_size > MAX_BYTES:
            raise ContractError("INPUT_LIMIT_EXCEEDED", f"File exceeds 256 KiB: {rel}")
        # Reopen the pinned inode, not the user-selected pathname. Linux /proc required.
        data_fd = os.open(f"/proc/self/fd/{pinned}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        if _fingerprint(os.fstat(data_fd)) != _fingerprint(before):
            raise ContractError("INVALID_INPUT", f"File changed before read: {rel}")
        chunks = bytearray()
        while len(chunks) <= MAX_BYTES:
            chunk = os.read(data_fd, min(65536, MAX_BYTES + 1 - len(chunks)))
            if not chunk:
                break
            chunks.extend(chunk)
            if len(chunks) > MAX_BYTES:
                raise ContractError("INPUT_LIMIT_EXCEEDED", f"File exceeds 256 KiB: {rel}")
        after = os.fstat(data_fd)
        if (_fingerprint(before) != _fingerprint(after) or len(chunks) != before.st_size):
            raise ContractError("INVALID_INPUT", f"File changed during read: {rel}")
        data = bytes(chunks)
        if any(len(line) > MAX_LINE_BYTES for line in data.split(b"\n")):
            raise ContractError("INPUT_LIMIT_EXCEEDED", f"Line exceeds 4096 bytes: {rel}")
        try:
            text = data.decode("utf-8", errors="strict")
            if "\x00" in text:
                raise ValueError("NUL")
        except (UnicodeError, ValueError) as exc:
            raise ContractError("INVALID_INPUT", f"Invalid UTF-8 or NUL: {rel}") from exc
        return FileSnapshot(rel, data)
    except OSError as exc:
        raise ContractError("INVALID_PATH", f"Cannot read permitted workspace file: {rel}") from exc
    finally:
        for fd in (data_fd, pinned, directory):
            if fd is not None:
                os.close(fd)


def snapshot_inputs(workspace: str | Path, contract: str | Path,
                    startup: Iterable[str | Path]) -> InputSnapshot:
    """Read selected files once. Sort startup paths; preserve within-file byte order.

    This is a local developer-workspace boundary, not an OS sandbox. Caller must
    control the workspace and not concurrently move its ancestor directories.
    No selected source is executed, and no output files are written here.
    """
    if not hasattr(os, "O_PATH") or not hasattr(os, "O_NOFOLLOW"):
        raise ContractError("INVALID_PATH", "Workspace snapshots require Linux file descriptors")
    try:
        root = Path(workspace).resolve(strict=True)
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        raise ContractError("INVALID_PATH", "Invalid workspace directory") from exc
    try:
        contract_path = _relative(root, contract, CONTRACT_SUFFIXES)
        if isinstance(startup, (str, Path, bytes)):
            raise ContractError("INVALID_PATH", "Expected a collection of startup paths")
        paths = []
        try:
            for item in startup:
                if len(paths) >= MAX_FILES - 1:
                    raise ContractError("INPUT_LIMIT_EXCEEDED", "At most 32 input files including contract")
                paths.append(_relative(root, item, STARTUP_SUFFIXES))
        except TypeError as exc:
            raise ContractError("INVALID_PATH", "Expected a collection of startup paths") from exc
        if not paths or len(set(paths)) != len(paths):
            raise ContractError("INVALID_PATH", "Select one or more unique startup files")
        contract_file = _read_file(root_fd, contract_path)
        validated = parse_contract(contract_file.data, Path(contract_path).suffix[1:])
        files = tuple(_read_file(root_fd, p) for p in sorted(paths))
        return InputSnapshot(contract_file, files, canonical_json(validated))
    finally:
        os.close(root_fd)
