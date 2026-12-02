"""Host-only preparation tests. Fake preflight metadata is not actual evidence."""
import json
from pathlib import Path
import shutil
import stat

import pytest
from bootlens import build_manifest as bm
from bootlens.workspace import canonical_json, sha256_bytes

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture
def inputs(tmp_path):
    repo = tmp_path/'repo'
    for name in ('examples', 'native'):
        shutil.copytree(ROOT/name, repo/name)
    report = {'schema_version': 1, 'scope': 'host_preflight_only', 'status': 'PASS',
              'exit_code': 0, 'target_arch': 'x86_64', 'runtime_verified': False,
              'release_authorised': False, 'checks': [{'check': c, 'status': 'PASS'} for c in sorted(bm.CHECKS)],
              'host': {'system': 'Linux', 'machine': 'x86_64', 'kernel': 'test', 'python': '3.12.3'},
              'sdk': {'host': '/sdk/host/linux/x86_64', 'target': '/sdk/target/qnx', 'package_version': 'unknown'},
              'tools': {n: {'path': '/tools/'+n, 'version': 'test'} for n in bm.SDK_TOOLS+bm.HOST_TOOLS},
              'acceleration': {'required': 'kvm', 'initialised': True, 'api_version': 12,
                               'method': 'create_vm_and_vcpu_no_guest_execution'}}
    return repo, tmp_path/'private', report


def prepare(inputs, variant='baseline', **kwargs):
    repo, work, report = inputs
    return bm.prepare_run(repo, work, variant, report, **kwargs)

@pytest.mark.parametrize('variant,mode', [('baseline','healthy'),('corrected','healthy'),('faulty','broken'),('delayed','delayed'),('missing','missing'),('early-launch','healthy')])
def test_variant_mapping(inputs, variant, mode):
    p = prepare(inputs, variant, startup=bm.VARIANTS[variant])
    m = p.manifest
    assert m['variant'] == variant and m['input_manifest']['startup_files'][0]['path'] == bm.VARIANTS[variant]
    assert m['vm'] == dict(bm.VM)
    plan = json.loads((p.workspace.path/'input/fixture-plan.json').read_bytes())
    assert plan['operations'][0]['argv'] == [mode]
    assert plan['operations'][1]['kind'] == ('launch' if variant == 'early-launch' else 'probe')
    assert bm.verify_prepared(p.workspace.path) == p
    assert p.bound_plan.splitlines()[0].decode().split() == ['BLRUN/1',p.workspace.run_id,p.manifest_sha256,m['contract_sha256'],m['config_sha256']]
    assert p.bound_plan.split(b'\n',1)[1] == (p.workspace.path/'input/fixture-plan.bin').read_bytes()
    assert m['plan_sha256'] == sha256_bytes(p.bound_plan.split(b'\n',1)[1])


def test_abc_comparable_distinct(inputs):
    a,b,c = (prepare(inputs,v) for v in ('baseline','faulty','corrected'))
    assert len({p.workspace.run_id for p in (a,b,c)}) == 3
    assert len({p.manifest_sha256 for p in (a,b,c)}) == 3
    assert len({p.binding['bound_plan_sha256'] for p in (a,b,c)}) == 3
    for k in ('scenario_id','contract_sha256','environment','vm','native_sources','build_policy'):
        assert a.manifest[k] == b.manifest[k] == c.manifest[k]
    assert a.manifest['config_sha256'] == c.manifest['config_sha256'] != b.manifest['config_sha256']
    assert a.manifest['plan_sha256'] == c.manifest['plan_sha256'] != b.manifest['plan_sha256']
    assert not any(k in a.manifest for k in ('ifs_sha256','manifest_sha256','bound_plan_sha256','source_kind'))
    for p in (a,b,c):
        assert not list((p.workspace.path/'build').iterdir())
        assert not list((p.workspace.path/'runtime').iterdir())


def test_exact_native_copy_and_private_permissions(inputs):
    p = prepare(inputs)
    for row in p.manifest['native_sources']:
        source = inputs[0]/row['path']; copy = p.workspace.path/'input'/row['path']
        assert source.read_bytes() == copy.read_bytes()
        assert row['sha256'] == sha256_bytes(copy.read_bytes())
    for file in p.workspace.path.rglob('*'):
        assert stat.S_IMODE(file.stat().st_mode) == (0o700 if file.is_dir() else 0o600)


def test_source_mutation_after_snapshot(inputs):
    p = prepare(inputs)
    (inputs[0]/bm.VARIANTS['baseline']).write_text('invalid')
    (inputs[0]/bm.NATIVE_FILES[0]).write_text('changed')
    assert bm.verify_prepared(p.workspace.path) == p
    with pytest.raises(ValueError): prepare(inputs)


def test_fresh_dict_and_immutable_bytes(inputs):
    p=prepare(inputs); m=p.manifest; m['vm']['ram_mib']=256
    assert p.manifest['vm']['ram_mib']==1024
    assert p.manifest_sha256 == sha256_bytes(p.manifest_bytes)

@pytest.mark.parametrize('variant,startup', [('unknown',None),('baseline',bm.VARIANTS['faulty']),('corrected','examples/startup/healthy.build'),('baseline','../healthy.sh'),('baseline','/tmp/healthy.sh')])
def test_unregistered_selection(inputs,variant,startup):
    with pytest.raises(bm.ManifestError): prepare(inputs,variant,startup=startup)
    assert not inputs[1].exists()

@pytest.mark.parametrize('variant,replacement', [('faulty','baseline'),('baseline','faulty'),('early-launch','baseline'),('baseline','early-launch')])
def test_mislabeled_content(inputs,variant,replacement):
    repo=inputs[0]; (repo/bm.VARIANTS[variant]).write_bytes((repo/bm.VARIANTS[replacement]).read_bytes())
    with pytest.raises(bm.ManifestError): prepare(inputs,variant)
    assert not inputs[1].exists()

@pytest.mark.parametrize('filename', ['manifest.json','plan-binding.json','input/fixture-plan.json','input/fixture-plan.bin','input/bootlens.plan','input/contract.canonical.json','input/'+bm.CONTRACT,'input/'+bm.VARIANTS['baseline'],'input/'+bm.NATIVE_FILES[0]])
def test_mutation_rejected(inputs, filename):
    p = prepare(inputs); path=p.workspace.path/filename
    # A valid changed native or startup byte is still a mismatch.
    path.write_bytes(path.read_bytes()+b'\n')
    with pytest.raises(ValueError): bm.verify_prepared(p.workspace.path)


def test_missing_binding(inputs):
    p=prepare(inputs); (p.workspace.path/'plan-binding.json').unlink()
    with pytest.raises(OSError): bm.verify_prepared(p.workspace.path)


def test_mixed_run_binding(inputs):
    a,b=prepare(inputs),prepare(inputs)
    (a.workspace.path/'plan-binding.json').write_bytes((b.workspace.path/'plan-binding.json').read_bytes())
    with pytest.raises(bm.ManifestError): bm.verify_prepared(a.workspace.path)


def test_mixed_run_manifest(inputs):
    a,b=prepare(inputs),prepare(inputs)
    (a.workspace.path/'manifest.json').write_bytes(b.manifest_bytes)
    with pytest.raises(bm.ManifestError): bm.verify_prepared(a.workspace.path)


def test_duplicate_manifest_key_rejected(inputs):
    p=prepare(inputs); (p.workspace.path/'manifest.json').write_bytes(b'{"variant":"baseline",'+p.manifest_bytes[1:])
    with pytest.raises(bm.ManifestError): bm.verify_prepared(p.workspace.path)


def test_native_symlink_rejected(inputs):
    source=inputs[0]/bm.NATIVE_FILES[0]; source.unlink(); source.symlink_to(ROOT/bm.NATIVE_FILES[0])
    with pytest.raises(ValueError): prepare(inputs)


def test_retained_symlink_rejected(inputs):
    p=prepare(inputs); path=p.workspace.path/'input/bootlens.plan'; path.unlink(); path.symlink_to(p.workspace.path/'input/fixture-plan.bin')
    with pytest.raises(OSError): bm.verify_prepared(p.workspace.path)


def test_retained_permissions_rejected(inputs):
    p=prepare(inputs); (p.workspace.path/'manifest.json').chmod(0o644)
    with pytest.raises(bm.ManifestError): bm.verify_prepared(p.workspace.path)

@pytest.mark.parametrize('mutation', ['status','exit_code','checks','duplicate_check','bad_check','acceleration','version','extra_tool_field','relative_path','runtime_verified'])
def test_reject_bad_environment(inputs,mutation):
    r=inputs[2]
    if mutation=='status': r['status']='ERROR'
    elif mutation=='exit_code': r['exit_code']=False
    elif mutation=='checks': r['checks'].pop()
    elif mutation=='duplicate_check': r['checks'][0]=r['checks'][1]
    elif mutation=='bad_check': r['checks'][0]['status']='ERROR'
    elif mutation=='acceleration': r['acceleration']['api_version']=12.0
    elif mutation=='version': r['tools']['qemu-img']['version']='unknown'
    elif mutation=='extra_tool_field': r['tools']['qcc']['secret']='test'
    elif mutation=='relative_path': r['tools']['qcc']['path']='qcc'
    else: r['runtime_verified']=True
    with pytest.raises(bm.ManifestError): prepare(inputs)
    assert not inputs[1].exists()


def test_contract_mutation_changes_digest(inputs):
    a=prepare(inputs); path=inputs[0]/bm.CONTRACT
    m=json.loads(path.read_bytes()); m['services'][0]['probe']['expected']=41; path.write_bytes(canonical_json(m))
    b=prepare(inputs,'faulty')
    assert a.manifest['contract_sha256'] != b.manifest['contract_sha256']


def test_cli_prepared_not_actual(inputs,monkeypatch,capsys):
    import sys
    repo,work,report=inputs
    monkeypatch.chdir(repo); monkeypatch.setattr(bm,'preflight',lambda *_: report)
    monkeypatch.setattr(sys,'argv',['build_manifest','--variant','baseline','--work-root',str(work)])
    assert bm.main()==0
    result=json.loads(capsys.readouterr().out)
    assert result['status']=='PREPARED' and result['release_authorised'] is False and result['runtime_verified'] is False


def test_cli_failed_preflight(inputs,monkeypatch,capsys):
    import sys
    repo,work,report=inputs; report['status']='ERROR'
    monkeypatch.chdir(repo); monkeypatch.setattr(bm,'preflight',lambda *_: report)
    monkeypatch.setattr(sys,'argv',['build_manifest','--variant','baseline','--work-root',str(work)])
    assert bm.main()==2
    assert json.loads(capsys.readouterr().out)['status']=='ERROR'
    assert not work.exists()
