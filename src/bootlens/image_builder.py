"""M4.4: construct and inspect a fresh QNX image; never boot it."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import time

from .build_manifest import (VARIANTS, PreparedRun, environment_from_preflight,
                             prepare_run, verify_prepared)
from .preflight import preflight, _elf_x86_64
from .run_workspace import _root_fd, write_private
from .workspace import canonical_json

BINARIES = ('bl-config', 'bl-worker', 'bl-probe', 'bl-supervisor')
FILES = (*BINARIES, 'bootlens.plan')
INVOCATION = '/proc/boot/bl-supervisor || :'
LINKAGE = '/system/etc/startup/post_startup.sh'
IMAGE_OPTIONS = ('--type=qemu', '--arch=x86_64', '--build', '--ssh-ident=none')
OUTPUT_CAP = 4 * 1024 * 1024


class BuildError(RuntimeError):
    pass


def _file(path: Path, limit: int = 32 * 1024**3) -> Path:
    s = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISREG(s.st_mode) or
            s.st_uid != os.geteuid() or s.st_nlink != 1 or not 0 < s.st_size <= limit):
        raise BuildError('Invalid generated file: ' + path.name)
    return path


def _digest(path: Path) -> str:
    with _file(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _text(path: Path) -> str:
    return _file(path, OUTPUT_CAP).read_text(encoding='utf-8')


def _command(argv: list[str], cwd: Path, env: dict[str, str], log: Path, timeout: float) -> None:
    """Trusted tools, bounded combined logs, dedicated group, no shell or stdin."""
    data = bytearray()
    p = None
    try:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=True, umask=0o077)
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            assert p.stdout is not None
            selector.register(p.stdout, selectors.EVENT_READ)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BuildError('Build tool timed out: ' + log.name)
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 8192)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    else:
                        available = OUTPUT_CAP - len(data)
                        data.extend(chunk[:available])
                        if len(chunk) > available:
                            raise BuildError('Build tool output limit: ' + log.name)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BuildError('Build tool timed out: ' + log.name)
            try:
                rc = p.wait(timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                raise BuildError('Build tool timed out: ' + log.name) from exc
            if rc:
                raise BuildError(f'Build tool exited {rc}: {log.name}')
    finally:
        try:
            if p is not None:
                if p.returncode is None:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired as exc:
                        raise BuildError('Build tool cleanup unconfirmed') from exc
                if p.stdout:
                    p.stdout.close()
        finally:
            write_private(log, bytes(data))


def mapping_lines(prepared: PreparedRun) -> tuple[str, ...]:
    root = prepared.workspace.path
    # Absolute buildfile host paths must be literal and unambiguous.
    if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(root)):
        raise BuildError('Unsupported workspace path characters for IFS mappings')
    return tuple(
        f'[uid=0 gid=0 perms={"0444" if name == "bootlens.plan" else "0755"} +raw] '
        f'/proc/boot/{name}={root / ("input" if name == "bootlens.plan" else "build/native-bin") / name}'
        for name in FILES
    )


def verify_scripts(build: Path, mappings: tuple[str, ...]) -> None:
    generated = build/'output/build'
    def active(name):
        return [line.strip() for line in _text(generated/name).splitlines()
                if line.strip() and not line.lstrip().startswith('#')]
    post = [line for line in active('post_startup.sh') if 'bl-supervisor' in line]
    startup = [line for line in active('startup.sh') if 'post_startup.sh' in line]
    if post != [INVOCATION] or startup != [LINKAGE]:
        raise BuildError('Unexpected generated foreground startup linkage')
    lines = active('ifs.build')
    for name, expected in zip(FILES, mappings, strict=True):
        found = [line for line in lines if re.search(r'(?<![\w.-])(?:/proc/boot/)?'+re.escape(name)+r'(?![\w.-])', line)]
        if found != [expected]:
            raise BuildError('Unexpected generated IFS mapping: ' + name)


def verify_listing(text: str) -> dict:
    """Parse only the exact target rows in the observed SDP dumpifs -vv format."""
    lines = text.splitlines()
    result = {}
    for name in FILES:
        path = 'proc/boot/' + name
        hits = [i for i, line in enumerate(lines)
                if re.search(r'(?:^|\s)' + re.escape(path) + r'(?:\s|$)', line)]
        if len(hits) != 1:
            raise BuildError('Missing or duplicate IFS entry: ' + name)
        i = hits[0]
        if not re.fullmatch(r'\s*[0-9a-fA-F]+\s+[0-9a-fA-F]+\s+----\s+' + re.escape(path) + r'\s*', lines[i]):
            raise BuildError('Unexpected IFS file row: ' + name)
        meta = re.fullmatch(r'\s*gid=(\d+) uid=(\d+) mode=([0-7]{4}) ino=\d+ mtime=[0-9a-fA-F]+\s*', lines[i+1] if i+1 < len(lines) else '')
        mode = '0444' if name == 'bootlens.plan' else '0755'
        if meta is None or meta.groups() != ('0', '0', mode):
            raise BuildError('Unexpected IFS ownership or permissions: ' + name)
        result[name] = {'uid': 0, 'gid': 0, 'mode': mode}
    return result


def inspect_build(prepared: PreparedRun) -> dict:
    """Check retained inspection outputs; does not execute a guest or SDK tool."""
    build = prepared.workspace.path/'build'
    verify_scripts(build, mapping_lines(prepared))
    result = verify_listing(_text(build/'inspection/ifs-listing.txt'))
    for name in FILES:
        source = (prepared.workspace.path/'input/bootlens.plan' if name == 'bootlens.plan'
                  else build/'native-bin'/name)
        _file(source)
        if name in BINARIES and not _elf_x86_64(source):
            raise BuildError('Invalid native ELF: ' + name)
        embedded = build/'inspection/extracted/proc/boot'/name
        if _digest(source) != _digest(embedded):
            raise BuildError('Embedded bytes mismatch: ' + name)
        result[name]['sha256'] = _digest(source)
    return result


def build_image(repo_root: Path, run_path: Path, report: dict, *, env: dict[str, str] | None = None) -> dict:
    """Trusted caller supplies fresh preflight. Never reuse an attempted build."""
    prepared = verify_prepared(Path(run_path))
    root = prepared.workspace.path
    manifest = prepared.manifest
    environment = environment_from_preflight(report)
    if environment != manifest['environment']:
        raise BuildError('Build environment differs from prepared manifest')
    env = dict(os.environ if env is None else env)
    for key, field in (('QNX_HOST', 'host'), ('QNX_TARGET', 'target')):
        if not env.get(key) or str(Path(env[key]).resolve()) != environment['sdk'][field]:
            raise BuildError('SDK environment changed: ' + key)
    with _root_fd(root.parent.parent, repo_root):
        pass
    mappings = mapping_lines(prepared)
    build = root/'build'
    if any(build.iterdir()) or any((root/'runtime').iterdir()) or os.path.lexists(root/'build-result.json'):
        raise BuildError('Build requires an unused run workspace')
    # Exclusive first allocation; any attempted build (including failure) is retained.
    (build/'native-bin').mkdir(mode=0o700)
    (build/'local').mkdir(mode=0o700)
    snippets = build/'local/snippets'
    snippets.mkdir(mode=0o700)
    (build/'inspection').mkdir(mode=0o700)
    extracted = build/'inspection/extracted'
    for p in (extracted, extracted/'proc', extracted/'proc/boot'):
        p.mkdir(mode=0o700)
    write_private(snippets/'ifs_files.bootlens', ('\n'.join(mappings)+'\n').encode())
    write_private(snippets/'post_start.bootlens', (INVOCATION+'\n').encode())
    native = root/'input/native'
    tools = environment['tools']
    flags = [tools['qcc']['path'], *manifest['build_policy']['compiler_flags'], '-I', str(native)]
    commands = []
    def run(argv, log, timeout):
        commands.append({'argv': argv, 'log': log, 'timeout_seconds': timeout})
        _command(argv, build, env, build/log, timeout)
    write_private(build/'build-start.json', canonical_json(prepared.binding))
    for name, defines, sources in (
        ('bl-config', ['-DBL_SERVICE_ID="config"'], ['service.c', 'protocol.c']),
        ('bl-worker', ['-DBL_SERVICE_ID="worker"'], ['service.c', 'protocol.c']),
        ('bl-probe', [], ['probe.c', 'protocol.c']),
        ('bl-supervisor', [], ['event_main.c', 'plan.c', 'supervisor.c']),
    ):
        run([*flags, *defines, *(str(native/s) for s in sources), '-o', 'native-bin/'+name], 'compile-'+name+'.log', 60)
        if not _elf_x86_64(_file(build/'native-bin'/name)):
            raise BuildError('Invalid native ELF: ' + name)
    binary_hashes = {name: _digest(build/'native-bin'/name) for name in BINARIES}
    run([tools['mkqnximage']['path'], *IMAGE_OPTIONS], 'mkqnximage-build.log', manifest['build_policy']['build_timeout_seconds'])
    ifs = _file(build/'output/ifs.bin')
    for filename in ('disk-qemu.vmdk', 'disk-qemu'):
        _file(build/'output'/filename)
    ifs_sha = _digest(ifs)
    disk_sources = {name: _digest(build/'output'/name) for name in ('disk-qemu.vmdk', 'disk-qemu')}
    run([tools['dumpifs']['path'], '-vv', 'output/ifs.bin'], 'inspection/ifs-listing.txt', 60)
    run([tools['dumpifs']['path'], '-d', str(extracted),
         *(arg for name in FILES for arg in ('-f', 'proc/boot/'+name)), 'output/ifs.bin'],
        'inspection/extract.log', 60)
    embedded = inspect_build(prepared)
    if any(embedded[n]['sha256'] != binary_hashes[n] for n in BINARIES):
        raise BuildError('Compiled binary changed during image build')
    if _digest(ifs) != ifs_sha or verify_prepared(root) != prepared:
        raise BuildError('IFS or retained inputs changed during build')
    if any(_digest(build/'output'/n) != h for n, h in disk_sources.items()):
        raise BuildError('Disk source changed during image inspection')
    for name, expected in [('ifs_files.bootlens', '\n'.join(mappings)+'\n'), ('post_start.bootlens', INVOCATION+'\n')]:
        if _text(snippets/name) != expected:
            raise BuildError('Generated snippet changed during build')
    result = {'schema_version': 1, 'scope': 'image_build_only', 'status': 'PASS', 'exit_code': 0,
              'runtime_verified': False, 'release_authorised': False,
              **prepared.binding, 'workspace': str(root), 'variant': manifest['variant'],
              'ifs_sha256': ifs_sha, 'disk_sources': disk_sources, 'embedded_files': embedded,
              'generated_scripts': {n: _digest(build/'output/build'/n) for n in ('ifs.build', 'startup.sh', 'post_startup.sh')},
              'commands': commands, 'source_plan_sha256': manifest['plan_manifest_sha256'],
              'disk_layout': 'descriptor_and_extent_pending_artifact_validation'}
    write_private(root/'build-result.json', canonical_json(result))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description='M4.4 fresh image construction only; no guest boot')
    parser.add_argument('--variant', required=True, choices=tuple(VARIANTS))
    parser.add_argument('--work-root', type=Path, default=Path.home()/'bootlens-local')
    args = parser.parse_args()
    path = None
    try:
        repo = Path.cwd()
        report = preflight(repo, args.work_root)
        prepared = prepare_run(repo, args.work_root, args.variant, report)
        path = prepared.workspace.path
        print('BUILD_DIR: '+str(path), flush=True)
        result = build_image(repo, path, report)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        result = {'status': 'ERROR', 'exit_code': 2, 'scope': 'image_build_only',
                  'workspace': str(path) if path else None, 'message': str(exc),
                  'runtime_verified': False, 'release_authorised': False}
    print(json.dumps(result, indent=2, sort_keys=True))
    return result['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())
