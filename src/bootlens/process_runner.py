"""Linux owned-session capture. Transport completion is not a readiness verdict."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time

LOG_CAP = 8 * 1024 * 1024
LINE_CAP = 4096
TERM_GRACE = 2.0
KILL_GRACE = 2.0
SETTLE = 0.5
PREFIX = b'BOOTLENS/1 '
MARKER = b'Startup complete'


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate field')
        obj[key] = value
    return obj


class Completion:
    """Only a stop trigger. M4.7/8 must independently parse the entire raw log."""
    def __init__(self, identity):
        self.identity = identity
        self.terminal_count = 0
        self.completion_count = 0
        self.after_terminal = False
        self.error = None

    def line(self, line):
        line = line.removesuffix(b'\r')
        if line == MARKER:
            self.completion_count += 1
            if self.completion_count != 1 or self.terminal_count != 1:
                self.error = 'Startup completion missing preceding terminal or duplicated'
        if not line.startswith(PREFIX):
            return
        if self.terminal_count:
            self.after_terminal = True
            self.error = 'Structured record after terminal'
        try:
            obj = json.loads(line[len(PREFIX):].decode('utf-8'), object_pairs_hook=_unique)
        except (ValueError, UnicodeError, RecursionError):
            return  # preserve bytes for strict parser; not a stop trigger
        if type(obj) is not dict or obj.get('kind') != 'run_end':
            return
        if any(obj.get(k) != v for k, v in self.identity.items()):
            self.error = 'Terminal identity mismatch'
            return
        self.terminal_count += 1
        if self.terminal_count != 1:
            self.error = 'Duplicate terminal event'

    @property
    def ready(self):
        return self.terminal_count == self.completion_count == 1 and not self.error


@contextmanager
def _cancellation():
    # Cooperative handling closes the spawn-to-ownership interruption window.
    # In a worker thread, caller must supply cancellation or handle signals itself.
    state = [False]
    old = {}
    def handler(signum, frame):
        state[0] = True
    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                old[sig] = signal.signal(sig, handler)
        yield lambda: state[0]
    finally:
        for sig, value in old.items():
            signal.signal(sig, value)


def _live_members(pgid):
    """Linux /proc, group and session both match our unreaped session leader.

    Exited zombies are not running. Other sessions are never signalled.
    """
    live = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            fields = (entry/'stat').read_text().rsplit(')', 1)[1].split()
            if int(fields[2]) == pgid and int(fields[3]) == pgid and fields[0] not in ('Z', 'X', 'x'):
                live.append(int(entry.name))
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, IndexError):
            continue
    return live


def _open_log(stack, path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    return stack.enter_context(os.fdopen(fd, 'wb', buffering=0))


def capture(argv, cwd, env, stdout_path, stderr_path=None, *, timeout=90,
            identity=None, cap=LOG_CAP, line_cap=LINE_CAP, cancelled=None):
    """Run trusted argv. Separate stderr for VM; combined log for build tools.

    Never poll/reap before last group signal: waitid(WNOWAIT) observes exit while
    reserving the leader PID. No global process scans for name-based kills.
    """
    if (type(argv) is not list or not argv or not all(type(a) is str and '\0' not in a for a in argv)
            or not Path(argv[0]).is_absolute() or type(timeout) not in (int, float)
            or not math.isfinite(timeout) or not 0 < timeout <= 300
            or type(cap) is not int or not 0 < cap <= LOG_CAP
            or type(line_cap) is not int or not 0 < line_cap <= LINE_CAP
            or (identity is not None and stderr_path is None)):
        raise ValueError('Invalid capture arguments')
    result = dict(outcome='internal_error', cleanup='NOT_STARTED', returncode=None,
                  pid=None, launched=False, intentional_stop=False, term_sent=False,
                  kill_sent=False, reaped=False, pipes_closed=False, group_empty=False,
                  serial_bytes=0, diagnostic_bytes=0, terminal_count=0, completion_count=0,
                  error=None, cleanup_error=None)
    tracker = Completion(identity) if identity is not None else None
    start = time.monotonic()
    p = None
    total = 0
    pending = {}
    overflow = False
    ownership = True
    def fail(outcome, message):
        # Keep first failure; cleanup failure is recorded separately.
        if result['error'] is None:
            result['error'] = message
            result['outcome'] = outcome
    with _cancellation() as signalled, ExitStack() as stack:
        out = _open_log(stack, stdout_path)
        err = _open_log(stack, stderr_path) if stderr_path is not None else None
        sel = stack.enter_context(selectors.DefaultSelector())
        def interrupted():
            return signalled() or (cancelled is not None and cancelled())
        def exited():
            nonlocal ownership
            try:
                return os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
            except ChildProcessError:
                ownership = False
                raise RuntimeError('Child ownership lost')
        def send(sig):
            if not ownership:
                return
            try:
                os.killpg(p.pid, sig)
                result['term_sent' if sig == signal.SIGTERM else 'kill_sent'] = True
            except ProcessLookupError:
                pass
        def drain(delay):
            nonlocal total, overflow
            for key, _ in sel.select(max(0, delay)):
                chunk = os.read(key.fd, 8192)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                file, count = key.data
                remaining = cap-total
                keep = chunk[:remaining]
                if keep:
                    if file.write(keep) != len(keep):
                        raise OSError("Short log write")
                    result[count] += len(keep)
                    total += len(keep)
                if len(chunk) > remaining:
                    overflow = True
                    fail('overflow', 'Capture output limit exceeded')
                if overflow:
                    continue
                data = pending.get(count, b'') + chunk
                lines = data.split(b'\n')
                pending[count] = lines.pop()
                if len(pending[count]) > line_cap or any(len(line.removesuffix(b'\r')) > line_cap for line in lines):
                    overflow = True
                    fail('overflow', 'Capture line limit exceeded')
                    pending.clear()
                    continue
                if tracker and count == 'serial_bytes':
                    for line in lines:
                        tracker.line(line)
                    if tracker.error:
                        fail('internal_error', tracker.error)
        try:
            if interrupted():
                fail('interrupted', 'Cancelled before launch')
            else:
                try:
                    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE if err else subprocess.STDOUT,
                                         start_new_session=True, umask=0o077)
                except OSError as exc:
                    fail('launch_error', f'Launch failed: {exc}')
                if p is not None:
                    result.update(pid=p.pid, launched=True, cleanup='FAILED')
                    for pipe, file, count in ((p.stdout, out, 'serial_bytes'), (p.stderr, err, 'diagnostic_bytes')):
                        if pipe is not None:
                            stack.callback(pipe.close)
                            sel.register(pipe, selectors.EVENT_READ, (file, count))
                    deadline = start + timeout
                    settle_at = None
                    while result['error'] is None:
                        now = time.monotonic()
                        if interrupted():
                            fail('interrupted', 'Execution interrupted')
                            break
                        if now >= deadline:
                            fail('timeout', 'Process timed out')
                            break
                        done = exited()
                        if tracker and (done or not sel.get_map()):
                            fail('internal_error', 'QEMU exited before intentional stop')
                            break
                        if not tracker and done and not sel.get_map():
                            if _live_members(p.pid):
                                fail('internal_error', 'Build left owned processes running')
                            break
                        if tracker and tracker.ready:
                            if settle_at is None:
                                settle_at = now+SETTLE
                            if now >= settle_at:
                                result['intentional_stop'] = True
                                break
                        drain(min(0.05, deadline-now))
        except KeyboardInterrupt:
            fail('interrupted', 'Execution interrupted')
        except (OSError, RuntimeError, ValueError) as exc:
            fail('internal_error', str(exc))
        finally:
            if p is not None:
                try:
                    if ownership and (not exited() or sel.get_map() or _live_members(p.pid)):
                        send(signal.SIGTERM)
                    def finish(grace):
                        end = time.monotonic()+grace
                        while time.monotonic()<end:
                            if exited() and not sel.get_map() and not _live_members(p.pid):
                                return True
                            try:
                                drain(min(0.05, max(0, end-time.monotonic())))
                            except (OSError, ValueError) as exc:
                                fail('internal_error', 'Capture drain failed: '+str(exc))
                                # Still enforce termination even when a log write failed.
                        return exited() and not sel.get_map() and not _live_members(p.pid)
                    if ownership and not finish(TERM_GRACE):
                        send(signal.SIGKILL)
                        finish(KILL_GRACE)
                    if ownership:
                        result['group_empty'] = not _live_members(p.pid)
                        result['pipes_closed'] = not bool(sel.get_map())
                        # No group signals after wait; only immediate child can be reaped.
                        if exited():
                            result['returncode'] = p.wait(timeout=0.1)
                            result['reaped'] = True
                    if result['group_empty'] and result['pipes_closed'] and result['reaped']:
                        result['cleanup'] = 'COMPLETE'
                    else:
                        result['cleanup_error'] = 'Owned group, pipes or child reap unconfirmed'
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
                    result['cleanup_error'] = str(exc) or type(exc).__name__
                if result['cleanup'] != 'COMPLETE':
                    fail('internal_error', 'Process cleanup unconfirmed')
                if interrupted():
                    fail('interrupted', 'Execution interrupted')
                if tracker:
                    if (not tracker.ready or not result['intentional_stop'] or not result['term_sent']
                            or result['kill_sent'] or result['returncode'] not in (0,-signal.SIGTERM)):
                        fail('internal_error', 'Required completion or clean intentional stop not established')
                elif result['returncode'] != 0:
                    fail('internal_error', f'Build tool exited {result["returncode"]}')
                if result['error'] is None:
                    result['outcome'] = 'completed'
        if tracker:
            result['terminal_count'] = tracker.terminal_count
            result['completion_count'] = tracker.completion_count
        if pending.get('serial_bytes', b'').startswith(PREFIX) and tracker:
            fail('internal_error', 'Truncated structured record')
        for file in (out, err):
            if file:
                os.fsync(file.fileno())
    result['elapsed_seconds'] = round(time.monotonic()-start, 3)
    return result
