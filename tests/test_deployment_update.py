"""Exercise signed asset selection and service rollback without a live guest."""

import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="systemd guest updater")


@pytest.fixture
def updater():
    script = Path(__file__).parents[1] / "deploy" / "opennasr-update"
    loader = SourceFileLoader("opennasr_update", str(script))
    spec = spec_from_loader(loader.name, loader)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "failure", [None, "signature", "hash", "lock", "missing lock", "legacy"]
)
def test_verifies_signature_and_installation(updater, tmp_path, monkeypatch, failure):
    tag = "v2.0.0"
    names = [
        "opennasr-2.0.0-py3-none-any.whl",
        "opennasr_contract-0.1.0-py3-none-any.whl",
        "opennasr_api-0.1.0-py3-none-any.whl",
    ]
    lock = "api-dependencies.txt"
    payloads = {name: name.encode() for name in names}
    if failure not in ("missing lock", "legacy"):
        payloads[lock] = b"locked dependencies"
    downloads = {
        "manifest.json": json.dumps(
            {
                "schema": 1 if failure == "legacy" else 2,
                "version": tag,
                "repository": updater.REPOSITORY,
                "assets": {
                    name: hashlib.sha256(contents).hexdigest()
                    for name, contents in payloads.items()
                },
            }
        ).encode(),
        "manifest.json.sigstore.json": b"bundle",
        **payloads,
    }
    verified = False

    def download(url, path):
        assert url == f"{updater.GITHUB}/releases/download/{tag}/{path.name}"
        if path.name in payloads:
            assert verified
        path.write_bytes(
            b"corrupt"
            if (failure == "hash" and path.name == names[0])
            or (failure == "lock" and path.name == lock)
            else downloads[path.name]
        )

    def verify(command, *, check):
        nonlocal verified
        assert check and command[:2] == ["cosign", "verify-blob"]
        assert (
            f"{updater.GITHUB}/.github/workflows/release.yml@refs/tags/{tag}" in command
        )
        assert updater.ISSUER in command
        if failure == "signature":
            raise subprocess.CalledProcessError(1, command)
        verified = True

    monkeypatch.setattr(updater, "download", download)
    monkeypatch.setattr(updater.subprocess, "run", verify)
    if failure == "signature":
        with pytest.raises(subprocess.CalledProcessError):
            updater.verified_installation(tag, "api", tmp_path)
        assert not list(tmp_path.glob("*.whl"))
    elif failure in ("hash", "lock"):
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            updater.verified_installation(tag, "api", tmp_path)
    elif failure == "missing lock":
        with pytest.raises(ValueError, match="Missing api-dependencies.txt"):
            updater.verified_installation(tag, "api", tmp_path)
    else:
        requirements, lock_path = updater.verified_installation(tag, "api", tmp_path)
        if failure == "legacy":
            assert lock_path is None
        else:
            assert lock_path.read_bytes() == payloads[lock]
        assert [requirement.split(" @ ")[0] for requirement in requirements] == [
            "opennasr",
            "opennasr_contract[s3]",
            "opennasr_api",
        ]


def test_switch_restores_previous_executable_after_failed_readiness(
    updater, tmp_path, monkeypatch
):
    override = tmp_path / "systemd" / "50-signed-release.conf"
    previous = tmp_path / "previous-exec-start"
    unit = "openNASR-api.service"
    observed = []

    def activate(role, name, ready_url):
        observed.append(updater.read_override(override))
        if observed[-1] == "unhealthy":
            raise RuntimeError("not ready")

    monkeypatch.setattr(updater, "activate", activate)
    updater.switch("api", unit, "ready", override, previous, "first")
    assert previous.read_text() == ""

    with pytest.raises(RuntimeError, match="not ready"):
        updater.switch("api", unit, "ready", override, previous, "unhealthy")
    assert observed == ["first", "unhealthy", "first"]
    assert override.read_text() == "first"
    assert previous.read_text() == ""

    updater.switch("api", unit, "ready", override, previous, previous.read_text())
    assert not override.exists()
    assert previous.read_text() == "first"


@pytest.mark.parametrize("healthy", [True, False])
def test_archiver_install_checks_bucket_access_as_service_user(
    updater, tmp_path, monkeypatch, healthy
):
    monkeypatch.setattr(updater, "APP", tmp_path)
    pin = tmp_path / "duckdb-version"
    pin.write_text("1.5.6\n")
    monkeypatch.setattr(updater, "DUCKDB_VERSION_FILE", pin)
    lock = tmp_path / "archiver-dependencies.txt"
    monkeypatch.setattr(
        updater, "verified_installation", lambda *args: (["archiver-wheel"], lock)
    )
    commands = []

    def run(command, *, check, **kwargs):
        assert check
        commands.append(command)
        if command[0] == "systemd-run" and not healthy:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(updater.subprocess, "run", run)
    if healthy:
        executable = updater.install("v2.0.0", "archiver")
        assert executable.parent.parent.stat().st_mode & 0o777 == 0o755
    else:
        with pytest.raises(subprocess.CalledProcessError):
            updater.install("v2.0.0", "archiver")
        assert not list((tmp_path / "releases").iterdir())
    probe = commands[-1]
    assert probe[0] == "systemd-run"
    assert "--property=User=opennasr" in probe
    assert "--property=EnvironmentFile=/etc/openNASR/archiver.env" in probe
    assert probe[-2].name == "openNASR-archiver"
    assert probe[-1] == "status"
    assert all(command[0] != "systemctl" for command in commands)
    _, install_dependencies, install_wheels, *_ = commands
    assert (
        "--require-hashes" in install_dependencies and install_dependencies[-1] == lock
    )
    assert "--no-deps" in install_wheels and install_wheels[-2:] == [
        "duckdb==1.5.6",
        "archiver-wheel",
    ]


@pytest.mark.parametrize(
    "role, state",
    [("api", "active"), ("archiver", "inactive"), ("archiver", "activating")],
)
def test_pruning_preserves_active_and_rollback_releases(
    updater, tmp_path, monkeypatch, role, state
):
    monkeypatch.setattr(updater, "APP", tmp_path)
    releases = tmp_path / "releases"

    def make_release(name, service_role=role):
        directory = releases / name
        (directory / "bin").mkdir(parents=True)
        (directory / "pyvenv.cfg").touch()
        (directory / f"bin/openNASR-{service_role}").touch()
        return directory

    current = make_release(f"{role}-v2.0.3-12345678")
    previous = make_release(f"{role}-v2.0.2-12345678")
    effective = make_release(f"{role}-v2.0.1-12345678")
    stale = make_release(f"{role}-v2.0.0-12345678")
    other_role = "archiver" if role == "api" else "api"
    other = make_release(f"{other_role}-v2.0.0-12345678", other_role)
    unrelated = make_release(f"{role}-unknown-12345678")
    link = releases / f"{role}-v2.0.0-23456789"
    link.symlink_to(unrelated, target_is_directory=True)
    old = tmp_path / "previous"
    active = tmp_path / "override"
    command_suffix = " run" if role == "archiver" else ""
    for state_file, path in ((old, previous), (active, current)):
        state_file.write_text(
            f"[Service]\nExecStart=\nExecStart={path}/bin/openNASR-{role}{command_suffix}\n"
        )
    properties = {
        "ActiveState": state,
        "ExecStart": f"{{ path={effective}/bin/openNASR-{role} ; argv[]= ... }}",
    }
    monkeypatch.setattr(
        updater, "service_property", lambda unit, name: properties[name]
    )

    updater.prune_releases(role, f"openNASR-{role}.service", active, old)

    assert stale.exists() == (state == "activating")
    assert all(
        path.exists() for path in (current, previous, effective, other, unrelated)
    )
    assert link.is_symlink()


def _auto(updater, tmp_path, monkeypatch, *, latest, installed=None, **kwargs):
    monkeypatch.setattr(updater, "APP", tmp_path)
    monkeypatch.setattr(updater, "AUTO_DISABLED", tmp_path / "auto-update.disabled")
    monkeypatch.setattr(updater, "latest_release", lambda: latest)
    override = tmp_path / "50-signed-release.conf"
    if installed:
        override.write_text(f"# openNASR release {installed}\n[Service]\n")
    return updater.auto_target(
        "api", override, kwargs.pop("min_age", 0), now=kwargs.pop("now", 10_000)
    )


@pytest.mark.parametrize(
    "tag,installed,expected",
    [
        ("v2.1.41", "v2.1.40", "v2.1.41"),
        ("v2.1.41", None, "v2.1.41"),
        ("v2.1.10", "v2.1.9", "v2.1.10"),
        ("v2.1.40", "v2.1.40", None),
        ("v2.1.39", "v2.1.40", None),
        ("v2.1.41rc1", "v2.1.40", None),
    ],
)
def test_latest_only_moves_forward_to_plain_releases(
    updater, tmp_path, monkeypatch, tag, installed, expected
):
    got = _auto(updater, tmp_path, monkeypatch, latest=(tag, 0), installed=installed)

    assert got == expected


def test_latest_waits_for_the_minimum_release_age(updater, tmp_path, monkeypatch):
    latest = ("v2.1.41", 9_000)

    assert _auto(updater, tmp_path, monkeypatch, latest=latest, min_age=1800) is None
    assert (
        _auto(updater, tmp_path, monkeypatch, latest=latest, min_age=900) == "v2.1.41"
    )


def test_latest_respects_the_disable_file(updater, tmp_path, monkeypatch):
    (tmp_path / "auto-update.disabled").write_text("paused")

    assert _auto(updater, tmp_path, monkeypatch, latest=("v2.1.41", 0)) is None


def test_latest_does_not_retry_a_failed_release_until_it_ages_out(
    updater, tmp_path, monkeypatch
):
    failed = tmp_path / "api.auto-update-failed"
    failed.write_text("v2.1.41\n")
    os.utime(failed, (9_900, 9_900))

    assert _auto(updater, tmp_path, monkeypatch, latest=("v2.1.41", 0)) is None
    assert _auto(updater, tmp_path, monkeypatch, latest=("v2.1.42", 0)) == "v2.1.42"
    assert (
        _auto(updater, tmp_path, monkeypatch, latest=("v2.1.41", 0), now=100_000)
        == "v2.1.41"
    )


def _run_main(updater, tmp_path, monkeypatch, argv, *, install, switch):
    monkeypatch.setattr(updater, "APP", tmp_path)
    monkeypatch.setattr(updater, "UNIT_ROOT", tmp_path / "systemd")
    monkeypatch.setattr(updater, "AUTO_DISABLED", tmp_path / "auto-update.disabled")
    monkeypatch.setattr(updater, "latest_release", lambda: ("v2.1.41", 0))
    monkeypatch.setattr(updater.os, "geteuid", lambda: 0)
    monkeypatch.setattr(updater.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(updater, "install", install)
    monkeypatch.setattr(updater, "switch", switch)
    monkeypatch.setattr(updater, "prune_releases", lambda *a: None)
    monkeypatch.setattr(sys, "argv", ["opennasr-update", *argv])
    updater.main()


def test_a_failed_automatic_update_is_remembered(updater, tmp_path, monkeypatch):
    def broken(*args):
        raise RuntimeError("not ready")

    with pytest.raises(RuntimeError):
        _run_main(
            updater,
            tmp_path,
            monkeypatch,
            ["--role", "api", "--latest"],
            install=lambda tag, role: tmp_path / "bin",
            switch=broken,
        )

    assert (tmp_path / "api.auto-update-failed").read_text() == "v2.1.41\n"


def test_a_manual_rollback_pauses_automatic_updates(updater, tmp_path, monkeypatch):
    (tmp_path / "api.previous-exec-start").write_text("old")
    (tmp_path / "api.auto-update-failed").write_text("v2.1.41\n")

    _run_main(
        updater,
        tmp_path,
        monkeypatch,
        ["--role", "api", "--rollback"],
        install=None,
        switch=lambda *a: None,
    )

    assert (tmp_path / "auto-update.disabled").exists()
    assert not (tmp_path / "api.auto-update-failed").exists()


def test_a_successful_manual_update_does_not_pause_automatic_updates(
    updater, tmp_path, monkeypatch
):
    _run_main(
        updater,
        tmp_path,
        monkeypatch,
        ["--role", "api", "--version", "v2.1.41"],
        install=lambda tag, role: tmp_path / "bin",
        switch=lambda *a: None,
    )

    assert not (tmp_path / "auto-update.disabled").exists()
