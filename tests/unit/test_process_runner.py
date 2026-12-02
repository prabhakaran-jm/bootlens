"""Real Linux subprocesses; no SDK or guest needed."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest
from bootlens import process_runner as pr
from bootlens import vm_runner as vr
from bootlens import artifacts as ar
from test_artifacts import context, built, qemu, prep

ID={'run_id':'test-run','manifest_sha256':'a'*64}
TERMINAL=pr.PREFIX+json.dumps({'kind':'run_end',**ID,'summary':'FAIL'}).encode()+b'\n'
MARKERS=TERMINAL+b'Startup complete\n'

@pytest.fixture(autouse=True)
def short_graces(monkeypatch):
    monkeypatch.setattr(pr,'TERM_GRACE',0.35)
    monkeypatch.setattr(pr,'KILL_GRACE',0.75)
    monkeypatch.setattr(pr,'SETTLE',0.12)


def run(tmp_path, code, *, vm=False, **kw):
    return pr.capture([sys.executable,'-S','-c',code],tmp_path,dict(os.environ),tmp_path/'out',
                      tmp_path/'err' if vm else None,identity=ID if vm else None,
                      timeout=kw.pop('timeout',3),**kw)


def emit(data):
    return f'os.write(1,{data!r});'


def alive(pid):
    try:
        s=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()[0]
        return s not in ('Z','X','x')
    except FileNotFoundError:
        return False


def clean(r):
    assert r['cleanup']=='COMPLETE' and r['reaped'] and r['pipes_closed'] and r['group_empty']
    assert not alive(r['pid'])


def test_build_success(tmp_path):
    r=run(tmp_path,'import os;os.write(1,b"abc\\n");os.write(2,b"def\\n")')
    assert r['outcome']=='completed' and r['returncode']==0
    assert (tmp_path/'out').read_bytes()==b'abc\ndef\n'
    clean(r)


def test_build_nonzero(tmp_path):
    r=run(tmp_path,'raise SystemExit(7)')
    assert r['outcome']=='internal_error' and r['returncode']==7
    clean(r)


def test_launch_failure(tmp_path):
    r=pr.capture(['/missing/bootlens-tool'],tmp_path,{},tmp_path/'out',timeout=1)
    assert r['outcome']=='launch_error' and r['cleanup']=='NOT_STARTED' and not r['launched']
    assert (tmp_path/'out').read_bytes()==b''


def test_vm_completion(tmp_path):
    r=run(tmp_path,'import os,time;os.write(2,b"diagnostic\\n");'+emit(MARKERS)+ 'time.sleep(10)',vm=True)
    assert r['outcome']=='completed' and r['terminal_count']==r['completion_count']==1
    assert r['intentional_stop'] and r['term_sent'] and not r['kill_sent']
    assert (tmp_path/'out').read_bytes()==MARKERS and (tmp_path/'err').read_bytes()==b'diagnostic\n'
    clean(r)

@pytest.mark.parametrize('payload',[b'',TERMINAL,b'Startup complete\n',TERMINAL+TERMINAL+b'Startup complete\n',MARKERS+b'Startup complete\n',MARKERS+pr.PREFIX+b'{}\n',TERMINAL.replace(b'test-run',b'wrong')+b'Startup complete\n'])
def test_incomplete_or_conflicting(tmp_path,payload):
    r=run(tmp_path,'import os,time;'+emit(payload)+'time.sleep(10)',vm=True,timeout=0.6)
    assert r['outcome']!='completed'
    clean(r)


def test_early_exit_even_with_markers(tmp_path):
    r=run(tmp_path,'import os;'+emit(MARKERS)+'os._exit(0)',vm=True)
    assert r['outcome']=='internal_error' and not r['intentional_stop']
    clean(r)


def test_term_refusal(tmp_path):
    r=run(tmp_path,'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(20)',timeout=0.8)
    assert r['outcome']=='timeout' and r['term_sent'] and r['kill_sent'] and r['returncode']==-signal.SIGKILL
    clean(r)


def test_vm_term_refusal(tmp_path):
    r=run(tmp_path,'import os,signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);'+emit(MARKERS)+'time.sleep(20)',vm=True)
    assert r['outcome']=='internal_error' and r['kill_sent']
    clean(r)


def test_interrupted(tmp_path):
    start=time.monotonic()
    r=run(tmp_path,'import time;time.sleep(20)',cancelled=lambda:time.monotonic()-start>0.3)
    assert r['outcome']=='interrupted'
    clean(r)


def test_actual_signal_interrupt(tmp_path):
    # Child delivers signal to runner only; handler must stop owned child and restore host handler.
    old=signal.getsignal(signal.SIGINT)
    r=run(tmp_path,'import os,signal,time;time.sleep(0.1);os.kill(os.getppid(),signal.SIGINT);time.sleep(20)')
    assert r['outcome']=='interrupted' and signal.getsignal(signal.SIGINT)==old
    clean(r)


def test_cancel_before_launch(tmp_path):
    r=run(tmp_path,'raise AssertionError',cancelled=lambda:True)
    assert r['outcome']=='interrupted' and not r['launched']

@pytest.mark.parametrize('stream',[1,2])
def test_flood(tmp_path,stream):
    r=run(tmp_path,f'import os;\nwhile True: os.write({stream},b"x\\n"*4096)',vm=True,cap=16384)
    assert r['outcome']=='overflow' and r['serial_bytes']+r['diagnostic_bytes']==16384
    clean(r)

@pytest.mark.parametrize('stream',[1,2])
def test_long_line(tmp_path,stream):
    r=run(tmp_path,f'import os,time;os.write({stream},b"x"*5000);time.sleep(20)',vm=True)
    assert r['outcome']=='overflow' and 'line limit' in r['error']
    clean(r)


def test_concurrent_streams(tmp_path):
    r=run(tmp_path,'import os,time;\nfor i in range(200):\n os.write(1,b"x\\n"*1024);os.write(2,b"y\\n"*1024)\n'+emit(MARKERS)+'time.sleep(20)',vm=True)
    assert r['outcome']=='completed' and r['diagnostic_bytes']==409600
    clean(r)


def test_drain_after_term(tmp_path):
    r=run(tmp_path,'import os,time,signal;\ndef stop(*a):\n os.write(1,b"tail\\n");raise SystemExit(0)\nsignal.signal(signal.SIGTERM,stop);'+emit(MARKERS)+'time.sleep(20)',vm=True)
    assert r['outcome']=='completed' and (tmp_path/'out').read_bytes().endswith(b'tail\n')
    clean(r)


def test_duplicate_after_term(tmp_path):
    r=run(tmp_path,'import os,time,signal;\ndef stop(*a):\n os.write(1,'+TERMINAL.__repr__()+');raise SystemExit(0)\nsignal.signal(signal.SIGTERM,stop);'+emit(MARKERS)+'time.sleep(20)',vm=True)
    assert r['outcome']=='internal_error'
    clean(r)


def test_truncated_structured_tail(tmp_path):
    r=run(tmp_path,'import os,time;'+emit(MARKERS+pr.PREFIX+b'{')+'time.sleep(20)',vm=True)
    assert r['outcome']=='internal_error'
    clean(r)


def test_owned_descendant_and_unrelated_process(tmp_path):
    other=subprocess.Popen([sys.executable,'-S','-c','import time;time.sleep(20)'],start_new_session=True)
    try:
        r=run(tmp_path,'import subprocess,sys,time;p=subprocess.Popen([sys.executable,"-S","-c","import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(20)"]);print(p.pid,flush=True);time.sleep(20)',timeout=2.0)
        child=int((tmp_path/'out').read_text())
        assert r['kill_sent'] and not alive(child) and other.poll() is None
        clean(r)
    finally:
        other.terminate();other.wait(timeout=3)


def test_leader_early_exit_with_descendant(tmp_path):
    r=run(tmp_path,'import os,subprocess,sys;p=subprocess.Popen([sys.executable,"-S","-c","import time;time.sleep(20)"]);print(p.pid,flush=True);os._exit(0)',vm=True)
    assert r['outcome']=='internal_error' and not alive(int((tmp_path/'out').read_text()))
    clean(r)


def test_existing_log_no_overwrite(tmp_path):
    (tmp_path/'out').write_bytes(b'old')
    with pytest.raises(FileExistsError):run(tmp_path,'raise AssertionError')
    assert (tmp_path/'out').read_bytes()==b'old'

@pytest.mark.parametrize('argv',['echo hello',['relative'],[],[sys.executable,'\0']])
def test_bad_argv(tmp_path,argv):
    with pytest.raises(ValueError):pr.capture(argv,tmp_path,{},tmp_path/'out')


def test_vm_binding_and_postlaunch(context,monkeypatch):
    root,_=built(context,monkeypatch);qemu(monkeypatch);record=prep(context,root)
    def fake(argv,cwd,env,out,err,**kw):
        assert argv==record['launch_argv'] and kw['identity']['run_id']==root.name
        pr_result=pr.capture([sys.executable,'-S','-c','import os,time;'+emit(pr.PREFIX+json.dumps({'kind':'run_end',**kw['identity']}).encode()+b'\nStartup complete\n')+'time.sleep(20)'],cwd,env,out,err,timeout=3,identity=kw['identity'])
        with (root/ar.DISK).open('r+b') as f:f.write(b'Z')
        return pr_result
    monkeypatch.setattr(vr,'capture',fake)
    r=vr.run_vm(context[0],root,context[2],env=context[3])
    assert r['status']=='CAPTURED' and r['runtime_verified'] is False and r['postlaunch_integrity']
    assert r['final_disk_sha256']!=r['initial_disk_sha256']
    assert (root/'runner.json').exists()
    with pytest.raises(ar.ArtifactError):vr.run_vm(context[0],root,context[2],env=context[3])


def test_terminal_only_on_stderr(tmp_path):
    r=run(tmp_path,'import os,time;os.write(2,'+MARKERS.__repr__()+');time.sleep(20)',vm=True,timeout=1)
    assert r['outcome']=='timeout' and r['terminal_count']==0 and r['completion_count']==0
    clean(r)


def test_actual_sigterm_interrupt(tmp_path):
    old=signal.getsignal(signal.SIGTERM)
    r=run(tmp_path,'import os,signal,time;time.sleep(0.15);os.kill(os.getppid(),signal.SIGTERM);time.sleep(20)')
    assert r['outcome']=='interrupted' and signal.getsignal(signal.SIGTERM)==old
    clean(r)


def test_build_descendant_holds_pipe(tmp_path):
    r=run(tmp_path,'import os,subprocess,sys;p=subprocess.Popen([sys.executable,"-S","-c","import time;time.sleep(20)"]);print(p.pid,flush=True);os._exit(0)',timeout=2)
    assert r['outcome']=='timeout' and not alive(int((tmp_path/'out').read_text()))
    clean(r)


def test_vm_rejects_mutated_source(context,monkeypatch):
    root,_=built(context,monkeypatch);qemu(monkeypatch);prep(context,root)
    (root/ar.IFS).write_bytes(b'changed')
    with pytest.raises(ar.ArtifactError):vr.run_vm(context[0],root,context[2],env=context[3])
    assert not (root/'runner-start.json').exists()
