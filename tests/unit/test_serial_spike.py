"""Portable prototype tests; no actual SDK/QEMU/KVM needed."""
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest
from bootlens import serial_spike as s


def info(path):
    return {'format': 'vmdk', 'virtual-size': 1024,
            'format-specific': {'type': 'vmdk', 'data': {'parent-cid': 4294967295,
                'extents': [{'filename': str(path)}]}}}


@pytest.mark.parametrize('name', ['absolute', 'relative'])
def test_vmdk(tmp_path, name):
    p = tmp_path/'disk.vmdk'
    metadata = info(p)
    if name == 'relative':
        metadata['format-specific']['data']['extents'][0]['filename'] = p.name
    assert s.disk_format(metadata, p) == 'vmdk'


def test_raw(tmp_path):
    assert s.disk_format({'format': 'raw', 'virtual-size': 1024}, tmp_path/'disk') == 'raw'


@pytest.mark.parametrize('bad', ['backing', 'encrypted', 'parent', 'split', 'external', 'missing', 'qcow2', 'size', 'bool', 'huge'])
def test_unsupported(tmp_path, bad):
    p = tmp_path/'disk.vmdk'; m = info(p)
    d = m['format-specific']['data']
    if bad == 'backing': m['backing-filename'] = 'other'
    elif bad == 'encrypted': m['encrypted'] = True
    elif bad == 'parent': d['parent-cid'] = 123
    elif bad == 'split': d['extents'].append({'filename': str(p)})
    elif bad == 'external': d['extents'][0]['filename'] = 'other.vmdk'
    elif bad == 'missing': del d['extents']
    elif bad == 'qcow2': m['format'] = 'qcow2'
    elif bad == 'size': m['virtual-size'] = 0
    elif bad == 'bool': m['virtual-size'] = True
    elif bad == 'huge': m['virtual-size'] = s.MAX_IMAGE+1
    with pytest.raises(s.SpikeError): s.disk_format(m, p)


@pytest.mark.parametrize('network', ['none','restricted-user'])
def test_argv(network):
    a = s.argv_for('/usr/bin/qemu-system-x86_64','vmdk',network)
    assert a[a.index('-accel')+1] == 'kvm'
    assert a[a.index('-serial')+1] == 'stdio'
    assert a[a.index('-monitor')+1] == 'none'
    assert a[a.index('-display')+1] == 'none'
    assert a[a.index('-drive')+1] == 'file=runtime/disk-qemu.vmdk,if=ide,id=drv0,format=vmdk'
    nic = a[a.index('-nic')+1]
    assert nic == 'none' if network == 'none' else 'restrict=on' in nic
    assert not any(x in ' '.join(a) for x in ['hostfwd', 'guestfwd', 'bridge', 'mon:stdio', '-nographic'])


def test_copy(tmp_path):
    p = tmp_path/'src'; q = tmp_path/'dst'; p.write_bytes(b'test image')
    assert s.copy_image(p,q) == hashlib.sha256(p.read_bytes()).hexdigest()
    assert p.read_bytes() == q.read_bytes()
    assert q.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError): s.copy_image(p,q)


def test_source_paths(tmp_path):
    repo = tmp_path/'repo'; repo.mkdir(); p = repo/'disk'; p.write_bytes(b'1')
    with pytest.raises(s.SpikeError): s.source_file(p,repo)
    other = tmp_path/'disk'; other.write_bytes(b'1')
    assert s.source_file(other,repo) == other
    link = tmp_path/'link'; link.symlink_to(other)
    with pytest.raises(s.SpikeError): s.source_file(link,repo)


def test_open_image(tmp_path):
    p = tmp_path/'disk'; p.write_bytes(b'x')
    proc = subprocess.Popen([sys.executable,'-c','import sys,time; f=open(sys.argv[1],"rb"); print("ready",flush=True); time.sleep(30)',str(p)],stdout=subprocess.PIPE)
    try:
        assert proc.stdout.readline() == b'ready\n'
        with pytest.raises(s.SpikeError,match='open by local PID'): s.assert_offline(p)
    finally:
        proc.terminate(); proc.wait(timeout=5); proc.stdout.close()
    s.assert_offline(p)


def execute(tmp_path, code, timeout=2):
    return s.capture([sys.executable,'-u','-c',code],tmp_path,timeout)


def test_capture_success(tmp_path):
    r = execute(tmp_path, 'import sys,time; print("Startup complete",flush=True); print("diagnostic",file=sys.stderr,flush=True); time.sleep(10)')
    assert r['error'] is None and r['intentional_stop'] and r['reaped'] and r['term_sent'] and not r['kill_sent']
    assert r['completion_count'] == 1
    assert (tmp_path/'serial.log').read_bytes() == b'Startup complete\n'
    assert (tmp_path/'qemu.stderr.log').read_bytes() == b'diagnostic\n'
    with pytest.raises(ProcessLookupError): os.kill(r['pid'],0)


@pytest.mark.parametrize('code', [
    'import time; print("not Startup complete"); time.sleep(10)',
    'import sys,time; print("Startup complete",file=sys.stderr); time.sleep(10)',
    'import time; print("Startup complete\\nStartup complete"); time.sleep(10)',
    'print("Startup complete")',
    'import time; print("x"*4097); time.sleep(10)',
])
def test_capture_failure(tmp_path,code):
    r = execute(tmp_path,code,0.8)
    assert r['error'] and r['reaped']
    with pytest.raises(ProcessLookupError): os.kill(r['pid'],0)


def test_flood(tmp_path, monkeypatch):
    monkeypatch.setattr(s,'CAP',1024)
    r = execute(tmp_path,'import sys,time; sys.stderr.write("x"*10000); sys.stderr.flush(); time.sleep(10)')
    assert r['error'] and r['reaped']
    assert (tmp_path/'qemu.stderr.log').stat().st_size <= 1024


def test_forced_stop(tmp_path):
    r = execute(tmp_path,'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print("Startup complete"); time.sleep(10)')
    assert r['error'] and r['kill_sent'] and r['reaped'] and r['returncode'] == -signal.SIGKILL


def test_launch_error(tmp_path):
    r = s.capture(['/nonexistent/bootlens-test'],tmp_path,1)
    assert r['error'] and r['pid'] is None and not r['intentional_stop']
