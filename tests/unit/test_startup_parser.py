from pathlib import Path
from dataclasses import FrozenInstanceError
import pytest

from bootlens.contracts import ContractError
from bootlens.startup_parser import parse_startup, parse_snapshot
from bootlens.workspace import FileSnapshot, snapshot_inputs

ROOT = Path(__file__).resolve().parents[2]


def records(text, name='startup.sh'):
    return parse_startup(FileSnapshot(name, text.encode()))


@pytest.mark.parametrize('line,path,argv,bg', [
    ('/proc/boot/bl-config', '/proc/boot/bl-config', (), False),
    (' /proc/boot/bl-config healthy & ', '/proc/boot/bl-config', ('healthy',), True),
    ('/proc/boot/bl-config healthy&', '/proc/boot/bl-config', ('healthy',), True),
    ('/proc/boot/bl-config&', '/proc/boot/bl-config', (), True),
    ('\t/usr/bin/app\t--arg=x /dev/null -1', '/usr/bin/app', ('--arg=x','/dev/null','-1'), False),
    ('/a/.hidden --flag', '/a/.hidden', ('--flag',), False),
])
def test_launch(line, path, argv, bg):
    r, = records(line)
    assert (r.kind,r.executable_or_path,r.argv,r.background) == ('launch',path,argv,bg)
    assert (r.file,r.line_start,r.line_end,r.service_id,r.blocking) == ('startup.sh',1,1,None,False)


@pytest.mark.parametrize('line,seconds', [('waitfor /dev/name',()), ('waitfor /dev/name 1',('1',)), (' waitfor\t/dev/name 0.25 ',('0.25',)), ('waitfor /dev/name 001',('001',))])
def test_waitfor(line, seconds):
    r, = records(line)
    assert (r.kind,r.executable_or_path,r.argv,r.background,r.service_id)==('waitfor','/dev/name',seconds,False,None)


@pytest.mark.parametrize('line', ['# bootlens:ready config',' \t# bootlens:ready\tconfig  '])
def test_barrier(line):
    r, = records(line)
    assert r.kind == 'barrier' and r.service_id == 'config' and not r.blocking


@pytest.mark.parametrize('line', [
    'foo', '/a//b', '/a/../b', '/a/./b', '/a/', '/', '/a/é', '/a "hello"', "/a 'x'", '/a $VAR', '/a ${VAR}', '/a $(id)', '/a `id`', '/a *', '/a ?', '/a [x]', '/a > /tmp/out', '/a < /tmp/in', '/a | /b', '/a ; /b', '/a && /b', '/a || /b', '/a & /b', '/a &&', '/a \\', '/a # comment', '/a (x)', 'if true; then', 'for x in y', 'function x()', 'source /a', '. /a', '<slm>', 'waitfor', 'waitfor /a -1', 'waitfor /a 1e2', 'waitfor /a 1.', 'waitfor /a .1', 'waitfor /a 1 &', 'waitfor /a 1 2', 'waitfor relative', '# bootlens:ready', '# bootlens:ready CONFIG', '# bootlens:ready config extra', '#bootlens:ready config', '# bootlens:unknown config', '# bootlens:ready x/y', '#!/bin/bash', '/a\r/b', '/a\varg', '/a\u00a0arg', '/a\x7f',
])
def test_unknown(line):
    r, = records(line)
    assert r.kind == 'unsupported' and r.blocking and r.code == 'UNSUPPORTED_STARTUP'
    assert r.line_start == r.line_end == 1 and r.executable_or_path is None


def test_line_provenance_and_metadata():
    rs = records('#!/bin/sh\r\n\r\n# comment\r\n/a &\r\n# bootlens:ready a\r\n')
    assert [r.kind for r in rs] == ['shebang','blank','comment','launch','barrier']
    assert [r.line_start for r in rs] == list(range(1,6))
    assert all(r.line_start == r.line_end for r in rs)
    with pytest.raises(FrozenInstanceError):
        rs[3].background = False


def test_late_shebang_and_bare_cr():
    assert records('\n#!/bin/sh')[1].blocking
    assert records('/a\r')[0].blocking


def test_buildfile():
    rs = records('# comment\n[perms=0755] bl-a=/local/a\n[+script] .script={\n /a &\n # bootlens:ready a\n}\nfoo=/local/b\n', 'x.build')
    assert [r.kind for r in rs] == ['comment','out_of_scope','script_begin','launch','barrier','script_end','out_of_scope']
    assert rs[3].line_start == 4 and rs[4].service_id == 'a'


@pytest.mark.parametrize('text', ['foo=/a', '[+script] .script = {\n/a', '}\n[+script] .script = {\n}', '[+script] .script = {\n[+script] .script = {\n}\n}', '[+script] .script = {\n}\n[+script] .script = {\n}', '[+script] other={\n/a\n}', '[+script] .script = { /a }', 'include /a\n[+script] .script = {\n}', '#include /a\n[+script] .script = {\n}', '# bootlens:ready a\n[+script] .script = {\n}', '[+script] .script = {\n}\n/a', '[+script] .script = {\n}\n.script=/a', '[+script] .script = {\nif true; then\n/a\nfi\n}', '[+script] .script = {\n}\nfoo=$(id)', '[+script] .script = {\n}\nfoo=../a'])
def test_buildfile_unknown(text):
    rs = records(text, 'x.build')
    assert any(r.blocking for r in rs)


@pytest.mark.parametrize('name', ['healthy.sh','healthy.build'])
def test_examples(name):
    path = ROOT / 'examples/startup' / name
    rs = parse_startup(FileSnapshot('examples/startup/'+name,path.read_bytes()))
    assert not any(r.blocking for r in rs)
    active = [r for r in rs if r.kind in {'launch','barrier'}]
    assert [r.kind for r in active] == ['launch','barrier','launch','barrier']
    assert [r.executable_or_path for r in active[::2]] == ['/proc/boot/bl-config','/proc/boot/bl-worker']
    assert [r.service_id for r in active[1::2]] == ['config','worker']
    assert all(r.background and r.argv == ('healthy',) for r in active[::2])


def test_snapshot_order_and_no_reopen(tmp_path):
    (tmp_path/'contract.json').write_bytes((ROOT/'examples/contracts/startup.json').read_bytes())
    (tmp_path/'z.sh').write_text('/z\n')
    (tmp_path/'a.sh').write_text('/a\n')
    s = snapshot_inputs(tmp_path, 'contract.json', ['z.sh','a.sh'])
    (tmp_path/'a.sh').unlink()
    assert [r.executable_or_path for r in parse_snapshot(s)] == ['/a','/z']


def test_no_execution(tmp_path):
    target = tmp_path/'never-created'
    r, = records(f'/bin/touch {target}; /bin/echo unsafe')
    assert r.blocking and not target.exists()


@pytest.mark.parametrize('data,code', [(b'\xff','INVALID_INPUT'),(b'\0','INVALID_INPUT'),(b'x'*4097,'INPUT_LIMIT_EXCEEDED'),(b'\n'*262145,'INPUT_LIMIT_EXCEEDED')])
def test_input_limits(data,code):
    with pytest.raises(ContractError) as err:
        parse_startup(FileSnapshot('x.sh',data))
    assert err.value.code == code


def test_invalid_suffix():
    with pytest.raises(ContractError) as err:
        parse_startup(FileSnapshot('x.xml',b''))
    assert err.value.code == 'INVALID_PATH'


@pytest.mark.parametrize('directive', ['#include /a', '# if FOO', '#else', '#endif', '#define A B'])
def test_directive_inside_buildfile(directive):
    rs = records('[+script] .script = {\n' + directive + '\n/a\n}', 'x.build')
    assert rs[1].blocking
