import hashlib
import json
import os
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
import yaml

from bootlens.contracts import ContractError
from bootlens.workspace import canonical_json, snapshot_inputs, sha256_bytes


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    example = Path(__file__).resolve().parents[2] / "examples/contracts/startup.json"
    (root / "contract.json").write_bytes(example.read_bytes())
    (root / "a.build").write_bytes(b"[+script] .script = {\n/proc/boot/bl-config healthy &\n}\n")
    (root / "b.sh").write_bytes(b"# bootlens:ready config\n")
    return root


def snap(root, startup=("a.build", "b.sh"), contract="contract.json"):
    return snapshot_inputs(root, contract, startup)


def reject(root, code, startup=("a.build",), contract="contract.json"):
    with pytest.raises(ContractError) as exc:
        snap(root, startup, contract)
    assert exc.value.code == code


def test_golden_digests(workspace):
    s = snap(workspace)
    expected_contract = json.dumps(json.loads((workspace / "contract.json").read_bytes()),
                                   sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    expected_manifest = [{"path": n, "sha256": hashlib.sha256((workspace/n).read_bytes()).hexdigest()}
                         for n in ("a.build", "b.sh")]
    assert s.canonical_contract == expected_contract
    assert s.contract_sha256 == hashlib.sha256(expected_contract).hexdigest()
    assert s.config_manifest == expected_manifest
    assert s.config_sha256 == hashlib.sha256(json.dumps(expected_manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert s.input_manifest["schema_version"] == s.input_manifest["parser_version"] == 1
    assert s.input_manifest_sha256 == sha256_bytes(canonical_json(s.input_manifest))


def test_order_and_absolute_path_equivalence(workspace):
    a = snap(workspace)
    b = snap(workspace, (workspace / "b.sh", "./a.build"), workspace / "contract.json")
    assert a == b


def test_equivalent_json_yaml(workspace):
    a = snap(workspace)
    (workspace / "contract.yaml").write_text(yaml.safe_dump(a.contract, sort_keys=False))
    b = snap(workspace, contract="contract.yaml")
    assert a.contract_sha256 == b.contract_sha256
    assert a.config_sha256 == b.config_sha256
    assert a.input_manifest_sha256 != b.input_manifest_sha256


def test_contract_key_order(workspace):
    a = snap(workspace)
    (workspace / "contract.json").write_text(json.dumps(a.contract, sort_keys=True, indent=2))
    b = snap(workspace)
    assert a.contract_sha256 == b.contract_sha256
    assert a.contract_file.sha256 != b.contract_file.sha256


def test_contract_array_order(workspace):
    a = snap(workspace)
    obj = a.contract
    obj["services"].reverse()
    (workspace / "contract.json").write_text(json.dumps(obj))
    assert snap(workspace).contract_sha256 != a.contract_sha256


def test_config_byte_change(workspace):
    a = snap(workspace)
    (workspace / "a.build").write_bytes(a.startup_files[0].data.replace(b"healthy", b"broken"))
    b = snap(workspace)
    assert a.contract_sha256 == b.contract_sha256
    assert a.config_sha256 != b.config_sha256
    assert b.input_manifest_sha256 != a.input_manifest_sha256


def test_config_rename(workspace):
    a = snap(workspace)
    (workspace / "a.build").rename(workspace / "c.build")
    assert snap(workspace, ("b.sh", "c.build")).config_sha256 != a.config_sha256


def test_snapshot_immutable(workspace):
    a = snap(workspace)
    digest = a.input_manifest_sha256
    a.contract["services"].clear()
    a.config_manifest.clear()
    a.input_manifest.clear()
    (workspace / "a.build").unlink()
    assert a.startup_files[0].text.startswith("[+script]")
    assert len(a.contract["services"]) == 2
    assert a.input_manifest_sha256 == digest
    with pytest.raises(FrozenInstanceError):
        a.startup_files[0].data = b"modified"
    with pytest.raises(FrozenInstanceError):
        a.canonical_contract = b"modified"


@pytest.mark.parametrize("selected", ["../a.build", "sub/../a.build", "/etc/passwd", "", ".", "a.txt", "a.BUILD", "a\\.build", "a\n.build", "a\x00.build", "missing.sh", "a\ud800.build"])
def test_invalid_startup_path(workspace, selected):
    reject(workspace, "INVALID_PATH", (selected,))


@pytest.mark.parametrize("selected", ["../contract.json", "contract.txt", "missing.json", "a.build"])
def test_invalid_contract_path(workspace, selected):
    reject(workspace, "INVALID_PATH", contract=selected)


@pytest.mark.parametrize("selected", [(), ("a.build", "./a.build"), "a.build", None, (1,)])
def test_invalid_selection(workspace, selected):
    reject(workspace, "INVALID_PATH", selected)


def test_root_missing(workspace):
    reject(workspace / "missing", "INVALID_PATH")


def test_root_is_file(workspace):
    reject(workspace / "a.build", "INVALID_PATH")


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize("directory", [False, True])
def test_symlinks_rejected(workspace, outside, directory):
    target = workspace.parent if outside else workspace
    (target / "target.sh").write_text("# data\n")
    if directory:
        (workspace / "alias").symlink_to(target, target_is_directory=True)
        selected = "alias/target.sh"
    else:
        (workspace / "alias.sh").symlink_to(target / "target.sh")
        selected = "alias.sh"
    reject(workspace, "INVALID_PATH", (selected,))


def test_dangling_symlink(workspace):
    (workspace / "alias.sh").symlink_to(workspace / "missing.sh")
    reject(workspace, "INVALID_PATH", ("alias.sh",))


def test_hardlink_rejected(workspace):
    os.link(workspace / "a.build", workspace / "copy.build")
    reject(workspace, "INVALID_PATH", ("copy.build",))


def test_fifo_rejected_without_blocking(workspace):
    os.mkfifo(workspace / "pipe.sh")
    reject(workspace, "INVALID_PATH", ("pipe.sh",))


def test_directory_rejected(workspace):
    (workspace / "directory.sh").mkdir()
    reject(workspace, "INVALID_PATH", ("directory.sh",))


@pytest.mark.parametrize("data,code", [(b"\xff", "INVALID_INPUT"), (b"\x00", "INVALID_INPUT"), (b"#" * 4097, "INPUT_LIMIT_EXCEEDED"), (b"#\n" * 131073, "INPUT_LIMIT_EXCEEDED")])
def test_startup_byte_limits(workspace, data, code):
    (workspace / "a.build").write_bytes(data)
    reject(workspace, code)


@pytest.mark.parametrize("data", [b"#" * 4096, b"#\n" * 131072, b"# caf\xc3\xa9\r\n", b""])
def test_startup_boundary_bytes(workspace, data):
    (workspace / "a.build").write_bytes(data)
    assert snap(workspace, ("a.build",)).startup_files[0].data == data


def test_file_count(workspace):
    names = [f"test-{i:02d}.sh" for i in range(32)]
    for name in names:
        (workspace / name).write_text("#\n")
    assert len(snap(workspace, names[:31]).startup_files) == 31
    reject(workspace, "INPUT_LIMIT_EXCEEDED", names)


def test_invalid_contract_propagates(workspace):
    (workspace / "contract.json").write_text('{"a":1,"a":2}')
    reject(workspace, "INVALID_INPUT")


def test_shell_input_never_executes(workspace):
    marker = workspace / "marker"
    text = f"touch {marker}; $(touch {marker})\n"
    (workspace / "a.build").write_text(text)
    assert snap(workspace).startup_files[0].text == text
    assert not marker.exists()


def test_detect_mutation_during_read(workspace, monkeypatch):
    target = workspace / "a.build"
    inode = target.stat().st_ino
    original = os.read
    changed = False
    def mutate(fd, count):
        nonlocal changed
        result = original(fd, count)
        if not changed and os.fstat(fd).st_ino == inode:
            changed = True
            with target.open("ab") as stream:
                stream.write(b"# modified\n")
        return result
    monkeypatch.setattr(os, "read", mutate)
    reject(workspace, "INVALID_INPUT")
    assert changed


def test_canonical_encoding():
    assert canonical_json({"z": [2, 1], "a": "é"}) == b'{"a":"\xc3\xa9","z":[2,1]}'
    with pytest.raises(ValueError):
        canonical_json({"value": float("nan")})
