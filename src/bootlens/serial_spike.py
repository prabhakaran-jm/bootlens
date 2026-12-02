"""M4.2 direct QEMU feasibility spike, not release evidence or the M4.6 runner."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import time

from .preflight import command, PreflightError
from .run_workspace import create_workspace, write_private, WorkspaceError

CAP = 8 * 1024 * 1024
LINE_CAP = 4096
MAX_IMAGE = 32 * 1024**3
MARKER = b'Startup complete'


class SpikeError(RuntimeError):
    pass


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found or not Path(found).is_absolute():
        raise SpikeError(f'{name} not found on absolute PATH')
    return str(Path(found).resolve(strict=True))


def source_file(path: Path, repo: Path) -> Path:
    path = path.absolute()
    if path.resolve(strict=True) != path or path.is_symlink():
        raise SpikeError('Image paths must not contain symlinks or traversal')
    if path == repo or repo in path.parents:
        raise SpikeError('Source images must be outside Git repository')
    s = path.stat()
    if not stat.S_ISREG(s.st_mode) or not 0 < s.st_size <= MAX_IMAGE:
        raise SpikeError('Expected a bounded regular source image')
    return path


def disk_format(info: dict, path: Path) -> str:
    """Accept only a standalone VMDK extent or raw disk; no external backing."""
    if not isinstance(info, dict) or any(info.get(k) for k in (
            'backing-filename', 'full-backing-filename', 'backing-filename-format', 'encrypted')):
        raise SpikeError('External backing or encryption is unsupported')
    fmt = info.get('format')
    size = info.get('virtual-size')
    if type(size) is not int or not 0 < size <= MAX_IMAGE:
        raise SpikeError('Unsupported disk virtual size')
    if fmt == 'raw':
        return fmt
    specific = info.get('format-specific')
    if fmt != 'vmdk' or not isinstance(specific, dict) or specific.get('type') != 'vmdk':
        raise SpikeError('Expected raw or self-contained VMDK image')
    data = specific.get('data')
    if not isinstance(data, dict):
        raise SpikeError('Missing VMDK metadata')
    extents = data.get('extents')
    if not isinstance(extents, list) or len(extents) != 1 or not isinstance(extents[0], dict):
        raise SpikeError('Split or unknown VMDK extents are unsupported')
    name = extents[0].get('filename')
    if not isinstance(name, str) or not name or (path.parent / name).resolve() != path:
        raise SpikeError('VMDK references another extent file')
    if data.get('parent-cid') not in (None, 4294967295):
        raise SpikeError('VMDK parent dependency is unsupported')
    return fmt


def assert_offline(path: Path) -> None:
    """Best-effort check of open file descriptors of same-user processes.

    Not an atomic reservation: caller must keep the trusted source offline.
    """
    wanted = path.stat()
    for proc in Path('/proc').iterdir():
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            if proc.stat().st_uid != os.geteuid():
                continue
            for fd in (proc/'fd').iterdir():
                try:
                    st = fd.stat()
                except FileNotFoundError:
                    continue
                if (st.st_dev, st.st_ino) == (wanted.st_dev, wanted.st_ino):
                    raise SpikeError(f'Source image is open by local PID {proc.name}')
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            # Other processes may vanish or prohibit descriptor inspection.
            continue


def digest(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def copy_image(source: Path, target: Path) -> str:
    """Exclusive byte copy of caller-confirmed offline image, detect ordinary changes."""
    def signature(s):
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
    initial = source.stat()
    if shutil.disk_usage(target.parent).free < initial.st_size + 64 * 1024**2:
        raise SpikeError('Insufficient private disk space')
    h = hashlib.sha256()
    with source.open('rb') as src, target.open('xb') as dst:
        os.fchmod(dst.fileno(), 0o600)
        if signature(os.fstat(src.fileno())) != signature(initial):
            raise SpikeError('Source changed before copy')
        while chunk := src.read(1024 * 1024):
            h.update(chunk)
            dst.write(chunk)
        dst.flush()
        os.fsync(dst.fileno())
        if signature(os.fstat(src.fileno())) != signature(initial):
            raise SpikeError('Source changed during copy')
    value = h.hexdigest()
    if signature(source.stat()) != signature(initial) or digest(source) != value or digest(target) != value:
        raise SpikeError('Image copy equality check failed')
    return value


def argv_for(qemu: str, fmt: str, network: str) -> list[str]:
    if fmt not in ('raw', 'vmdk') or network not in ('none', 'restricted-user'):
        raise SpikeError('Unsupported disk format or network mode')
    argv = [qemu, '-smp', '2', '-accel', 'kvm', '-cpu', 'host', '-m', '1G',
            '-drive', f'file=runtime/disk-qemu.vmdk,if=ide,id=drv0,format={fmt}',
            '-kernel', 'build/ifs.bin', '-display', 'none', '-monitor', 'none', '-serial', 'stdio']
    if network == 'none':
        argv += ['-nic', 'none']
    else:
        argv += ['-nic', 'user,model=virtio-net-pci,restrict=on,net=10.0.2.0/24,mac=52:54:00:42:00:01']
    return argv + ['-object', 'rng-random,filename=/dev/urandom,id=rng0', '-device', 'virtio-rng-pci,rng=rng0']


def capture(argv: list[str], root: Path, timeout: float) -> dict:
    """Bounded spike capture; the general runner and event validation follow later."""
    result = {'pid': None, 'returncode': None, 'intentional_stop': False,
              'term_sent': False, 'kill_sent': False, 'reaped': False,
              'serial_bytes': 0, 'diagnostic_bytes': 0, 'completion_count': 0,
              'error': None}
    start = time.monotonic()
    p = None
    pending = b''
    stop_at = None
    total = 0
    with (root/'serial.log').open('xb') as serial, (root/'qemu.stderr.log').open('xb') as diag:
        os.fchmod(serial.fileno(), 0o600); os.fchmod(diag.fileno(), 0o600)
        with selectors.DefaultSelector() as sel:
            def drain(wait: float):
                nonlocal pending, total, stop_at
                for key, _ in sel.select(wait):
                    chunk = os.read(key.fd, 8192)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        continue
                    total += len(chunk)
                    if total > CAP:
                        raise SpikeError('Capture byte limit exceeded')
                    stream, counter = key.data
                    stream.write(chunk)
                    result[counter] += len(chunk)
                    if stream is serial:
                        pending += chunk
                        while b'\n' in pending:
                            line, pending = pending.split(b'\n', 1)
                            if len(line) > LINE_CAP:
                                raise SpikeError('Serial line limit exceeded')
                            if line.rstrip(b'\r') == MARKER:
                                result['completion_count'] += 1
                                if stop_at is None:
                                    stop_at = time.monotonic() + 0.5
                        if len(pending) > LINE_CAP:
                            raise SpikeError('Serial line limit exceeded')
            def send(sig):
                # No poll/reap before signalling a still-owned child in cleanup.
                if p.returncode is None:
                    try:
                        os.killpg(p.pid, sig)
                    except ProcessLookupError:
                        return
                    result['term_sent' if sig == signal.SIGTERM else 'kill_sent'] = True
            try:
                p = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     start_new_session=True)
                result['pid'] = p.pid
                sel.register(p.stdout, selectors.EVENT_READ, (serial, 'serial_bytes'))
                sel.register(p.stderr, selectors.EVENT_READ, (diag, 'diagnostic_bytes'))
                deadline = start + timeout
                while True:
                    now = time.monotonic()
                    if p.poll() is not None:
                        raise SpikeError('QEMU exited before intentional stop')
                    if result['completion_count'] > 1:
                        raise SpikeError('Duplicate boot completion marker')
                    if now >= deadline:
                        raise SpikeError('Boot deadline exceeded')
                    if stop_at is not None and now >= stop_at:
                        result['intentional_stop'] = True
                        break
                    drain(min(0.05, deadline-now))
            except (OSError, SpikeError, KeyboardInterrupt) as exc:
                result['error'] = str(exc) or type(exc).__name__
            finally:
                if p is not None:
                    send(signal.SIGTERM)
                    end = time.monotonic() + 2
                    while p.poll() is None and time.monotonic() < end:
                        try:
                            drain(0.05)
                        except (OSError, SpikeError) as exc:
                            result['error'] = str(exc)
                            break
                    if p.returncode is None:
                        send(signal.SIGKILL)
                    try:
                        result['returncode'] = p.wait(timeout=2)
                        result['reaped'] = True
                    except subprocess.TimeoutExpired:
                        result['error'] = 'QEMU reap not confirmed'
                    end = time.monotonic() + 1
                    try:
                        while sel.get_map() and time.monotonic() < end:
                            drain(0.05)
                        if sel.get_map():
                            result['error'] = 'Capture pipes did not close'
                    except (OSError, SpikeError) as exc:
                        result['error'] = str(exc)
                    for pipe in (p.stdout, p.stderr):
                        if pipe is not None:
                            pipe.close()
    if result['completion_count'] != 1 or not result['intentional_stop'] or not result['reaped'] or result['kill_sent'] or not result['term_sent'] or result['returncode'] not in (0, -signal.SIGTERM):
        result['error'] = result['error'] or 'Completion or clean owned stop not established'
    result['elapsed_seconds'] = round(time.monotonic()-start, 3)
    return result


def run(image_dir: Path, work_root: Path, network: str, timeout: int) -> dict:
    repo = Path.cwd().resolve()
    ws = create_workspace(work_root, repo)
    root = ws.path
    print(f'SPIKE_DIR: {root}', file=sys.stderr, flush=True)
    report = {'schema_version': 1, 'scope': 'serial_boot_prototype', 'run_id': ws.run_id,
              'workspace': str(root), 'status': 'ERROR', 'exit_code': 2,
              'runtime_verified': False, 'release_authorised': False,
              'network': network, 'acceleration': 'kvm', 'boot_timeout_seconds': timeout}
    try:
        if not 5 <= timeout <= 180:
            raise SpikeError('Boot timeout must be 5–180 seconds')
        ifs = source_file(image_dir/'ifs.bin', repo)
        disk = source_file(image_dir/'disk-qemu.vmdk', repo)
        assert_offline(disk)
        qemu, img = tool('qemu-system-x86_64'), tool('qemu-img')
        # No -U/force-share: do not override QEMU's image locking.
        info = json.loads(command([img, 'info', '--output=json', str(disk)], root, dict(os.environ)))
        fmt = disk_format(info, disk)
        report['disk_format'] = fmt
        report['source_ifs'] = str(ifs); report['source_disk'] = str(disk)
        report['qemu_version'] = command([qemu, '--version'], root, dict(os.environ)).decode(errors='replace').splitlines()[0]
        write_private(root/'disk-info.json', json.dumps(info, sort_keys=True, indent=2).encode()+b'\n')
        report['ifs_sha256'] = copy_image(ifs, root/'build/ifs.bin')
        assert_offline(disk)
        report['initial_disk_sha256'] = copy_image(disk, root/'runtime/disk-qemu.vmdk')
        assert_offline(disk)
        copied_info = json.loads(command([img, 'info', '--output=json', str(root/'runtime/disk-qemu.vmdk')], root, dict(os.environ)))
        if disk_format(copied_info, root/'runtime/disk-qemu.vmdk') != fmt:
            raise SpikeError('Disposable disk format mismatch')
        argv = argv_for(qemu, fmt, network)
        report['argv'] = argv
        write_private(root/'launch.json', json.dumps(report, sort_keys=True, indent=2).encode()+b'\n')
        report['runner'] = capture(argv, root, timeout)
        report['serial_sha256'] = digest(root/'serial.log')
        report['diagnostic_sha256'] = digest(root/'qemu.stderr.log')
        report['source_unchanged'] = digest(ifs) == report['ifs_sha256'] and digest(disk) == report['initial_disk_sha256']
        if not report['source_unchanged']:
            raise SpikeError('Original source images changed')
        if report['runner']['error']:
            raise SpikeError(report['runner']['error'])
        report['status'] = 'PASS'; report['exit_code'] = 0
    except (OSError, ValueError, SpikeError, PreflightError, KeyboardInterrupt) as exc:
        report['error'] = str(exc) or type(exc).__name__
    write_private(root/'spike-result.json', json.dumps(report, sort_keys=True, indent=2).encode()+b'\n')
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image-dir', type=Path, required=True, help='Offline known-good output directory')
    parser.add_argument('--work-root', type=Path, required=True)
    parser.add_argument('--confirm-offline', action='store_true', required=True, help='Confirm source is inactive and will remain so')
    parser.add_argument('--network', choices=('none', 'restricted-user'), default='none')
    parser.add_argument('--timeout', type=int, default=90)
    args = parser.parse_args()
    try:
        report = run(args.image_dir, args.work_root, args.network, args.timeout)
    except (WorkspaceError, OSError, ValueError) as exc:
        print(f'SERIAL_SPIKE: ERROR: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    print(f"SERIAL_SPIKE: {report['status']}")
    return report['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())
