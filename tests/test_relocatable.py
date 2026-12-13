"""Relocatability tests for ``open_timeline.locate`` (OCD-10e; contract
Sections 2, 3.4, 8, 9.2, 11).

Expectations are computed independently of the module under test:
digests come straight from ``hashlib`` over the bundle bytes,
source ranges from the Section 8 arithmetic written out below
(``in`` 24 plus duration 72 at speed 1 over a 96-frame member), and
the bundle is read with the plain ``json`` module. The resolver is
only ever the thing being checked, never the oracle.

The bundle under ``examples/relocatable/`` is copied to fresh
temporary folders; moving it must preserve the verified and
resolved results, and a mismatched digest, an absent resource, a
symlink escape and a revoked managed ID must each be rejected with
a Section 11 diagnostic, never by falling forward to another
member, default or pin.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from open_timeline import locate as L
from open_timeline import resolve as R

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BUNDLE = ROOT / "examples" / "relocatable"

DIGEST_A = "sha256:" + hashlib.sha256(
    b"open-timeline relocatable plate A\n").hexdigest()
DIGEST_M = "sha256:" + hashlib.sha256(
    b"open-timeline relocatable managed plate\n").hexdigest()
U1, U2 = "R0/picture/u1", "R0/picture/u2"
_RANGE = {"start": {"num": "24", "den": "1", "unit": "frames"},
          "duration": {"num": "72", "den": "1", "unit": "frames"},
          "unit": "frames"}
EXPECTED = [
    {"placement": U1, "family": "picture", "definition": "plate",
     "revision": 1, "member": "A", "digest": DIGEST_A,
     "selection_source": "family-default", "status": "resolved",
     "source_range": _RANGE},
    {"placement": U2, "family": "picture", "definition": "plate",
     "revision": 1, "member": "M", "digest": DIGEST_M,
     "selection_source": "local-pin", "status": "resolved",
     "source_range": dict(_RANGE)},
]


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def copy_bundle(tmp_path, name="moved"):
    dest = tmp_path / name
    shutil.copytree(BUNDLE, dest)
    return dest


def digest_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def assert_no_host_paths(diags, tmp_path):
    for diag in diags:
        assert set(diag) == {"stage", "code", "path", "expected",
                             "actual", "remedy"}
        assert str(tmp_path) not in json.dumps(diag, ensure_ascii=False)


# ---------------------------------------------------------------------------
# The committed bundle, checked without the module under test
# ---------------------------------------------------------------------------

def test_bundle_digests_match_the_bytes_independently():
    doc = read_json(BUNDLE / "document.json")
    manifest = read_json(BUNDLE / "manifest.json")
    registry = read_json(BUNDLE / "registry.json")
    members = {m["id"]: m for m in doc["definitions"][0]["members"]}
    assert members["A"]["digest"] == digest_of(
        (BUNDLE / "media/plate-a.bin").read_bytes()) == DIGEST_A
    managed = registry["entries"]["managed:relocatable-plate"]
    assert managed["digest"] == digest_of(
        (BUNDLE / managed["locator"]).read_bytes()) == DIGEST_M
    assert members["M"]["locator"] == "managed:relocatable-plate"
    assert members["M"]["digest"] == DIGEST_M
    listed = {entry["locator"]: entry["digest"]
              for entry in manifest["media"]}
    assert listed == {"media/plate-a.bin": DIGEST_A,
                      "managed:relocatable-plate": DIGEST_M}
    assert registry["entries"]["managed:relocatable-revoked"]["revoked"] is True
    # The controlled missing-media example names a file that is absent.
    missing = read_json(BUNDLE / "missing-media.json")
    locator = missing["definitions"][0]["members"][0]["locator"]
    assert locator == "media/plate-absent.bin"
    assert not (BUNDLE / locator).exists()


# ---------------------------------------------------------------------------
# Moving the folder preserves the result
# ---------------------------------------------------------------------------

def test_relocation_preserves_verified_and_resolved_results(tmp_path, monkeypatch):
    first = copy_bundle(tmp_path, "first")
    second = copy_bundle(tmp_path, "second/deeper")
    # A decoy tree in the working directory must never be consulted.
    decoy = tmp_path / "cwd"
    (decoy / "media").mkdir(parents=True)
    (decoy / "media/plate-a.bin").write_bytes(b"decoy bytes")
    monkeypatch.chdir(decoy)

    reg_first = L.load_registry(first / "registry.json")
    reg_second = L.load_registry(second / "registry.json")
    rows_first = L.verify_assets(first / "document.json", registry=reg_first)
    rows_second = L.verify_assets(second / "document.json",
                                  registry=reg_second)
    assert rows_first == rows_second == [
        {"locator": "media/plate-a.bin", "digest": DIGEST_A, "size": 34},
        {"locator": "managed:relocatable-plate", "digest": DIGEST_M,
         "size": 40}]
    assert L.asset_diagnostics(second / "document.json",
                               registry=reg_second) == []
    assert L.verify_manifest(second / "manifest.json") == rows_second
    assert R.resolve(first / "document.json") == EXPECTED
    assert R.resolve(second / "document.json") == EXPECTED


def test_reopen_after_move_uses_the_new_base_and_registry(tmp_path):
    first = copy_bundle(tmp_path, "first")
    second = copy_bundle(tmp_path, "second")
    publication = R.publish(first / "document.json")
    registry = L.load_registry(second / "registry.json")
    source = L.media_source(second, registry=registry)
    assert R.reopen(second / "document.json", publication, source) == EXPECTED
    # Without a named resolver the managed member yields no bytes and
    # does not fall back to the local file or the default member.
    results = {r["placement"]: r for r in R.reopen(
        second / "document.json", publication, R.media_directory(second))}
    assert results[U1]["status"] == "resolved"
    assert (results[U2]["status"], results[U2]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert results[U2]["member"] is None


# ---------------------------------------------------------------------------
# Rejections: mismatched digest, absent resource, symlink, revoked ID
# ---------------------------------------------------------------------------

def test_mismatched_digest_is_rejected_without_fall_forward(tmp_path):
    moved = copy_bundle(tmp_path)
    tampered = b"open-timeline relocatable plate A\ntampered"
    (moved / "media/plate-a.bin").write_bytes(tampered)
    registry = L.load_registry(moved / "registry.json")
    diags = L.asset_diagnostics(moved / "document.json", registry=registry)
    assert diags == [{"stage": "resolution", "code": "DIGEST_MISMATCH",
                      "path": "definitions[0]/members[0]/locator",
                      "expected": DIGEST_A, "actual": digest_of(tampered),
                      "remedy": "re-pin with the member digest"}]
    assert_no_host_paths(diags, tmp_path)
    with pytest.raises(L.LocateError) as excinfo:
        L.verify_assets(moved / "document.json", registry=registry)
    assert excinfo.value.code == "DIGEST_MISMATCH"
    assert excinfo.value.diagnostics == diags
    with pytest.raises(L.LocateError) as excinfo:
        L.verify_manifest(moved / "manifest.json")
    assert excinfo.value.diagnostic["code"] == "DIGEST_MISMATCH"
    assert excinfo.value.diagnostic["path"] == "media[0]/locator"
    # Reopening reports the mismatch for that placement only: the
    # pinned managed placement is unaffected, nothing falls forward.
    publication = R.publish(read_json(BUNDLE / "document.json"))
    results = {r["placement"]: r for r in R.reopen(
        moved / "document.json", publication,
        L.media_source(moved, registry=registry))}
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "DIGEST_MISMATCH")
    assert results[U1]["member"] is None
    assert results[U2]["status"] == "resolved"


def test_absent_resource_is_unresolved(tmp_path):
    moved = copy_bundle(tmp_path)
    registry = L.load_registry(moved / "registry.json")
    path = moved / "missing-media.json"
    diags = L.asset_diagnostics(path, registry=registry)
    assert diags == [{"stage": "resolution", "code": "UNRESOLVED",
                      "path": "definitions[0]/members[0]/locator",
                      "expected": "readable bytes inside the authorized root",
                      "actual": "media/plate-absent.bin",
                      "remedy": "supply the named resource inside the "
                                "authorized root"}]
    assert_no_host_paths(diags, tmp_path)
    with pytest.raises(L.LocateError) as excinfo:
        L.verify_assets(path, registry=registry)
    assert excinfo.value.code == "UNRESOLVED"
    # Identity resolution still names the default member, but no bytes
    # are substituted for it on reopening.
    publication = R.publish(path)
    results = {r["placement"]: r for r in R.reopen(
        path, publication, L.media_source(moved, registry=registry))}
    assert (results[U1]["status"], results[U1]["code"],
            results[U1]["selection_source"]) == \
        ("unresolved", "UNRESOLVED", "family-default")
    assert results[U2]["status"] == "resolved"


def test_symlink_outside_the_root_is_rejected_even_when_bytes_match(tmp_path):
    moved = copy_bundle(tmp_path)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"open-timeline relocatable plate A\n")
    target = moved / "media/plate-a.bin"
    target.unlink()
    target.symlink_to(outside)
    assert target.read_bytes() == b"open-timeline relocatable plate A\n"
    registry = L.load_registry(moved / "registry.json")
    diags = L.asset_diagnostics(moved / "document.json", registry=registry)
    assert [d["code"] for d in diags] == ["EXECUTION_DENIED"]
    assert diags[0]["stage"] == "operation"
    assert diags[0]["path"] == "definitions[0]/members[0]/locator"
    assert diags[0]["actual"] == "media/plate-a.bin"
    assert_no_host_paths(diags, tmp_path)
    with pytest.raises(KeyError):
        R.media_directory(moved)["media/plate-a.bin"]
    publication = R.publish(moved / "document.json")
    results = {r["placement"]: r for r in R.reopen(
        moved / "document.json", publication,
        L.media_source(moved, registry=registry))}
    assert (results[U1]["status"], results[U1]["code"]) == \
        ("unresolved", "UNRESOLVED")
    assert results[U2]["status"] == "resolved"


def test_symlink_staying_inside_the_root_is_admitted(tmp_path):
    moved = copy_bundle(tmp_path)
    link = moved / "media/link-inside.bin"
    link.symlink_to(moved / "media/plate-a.bin")
    doc = read_json(moved / "document.json")
    doc["definitions"][0]["members"][0]["locator"] = "media/link-inside.bin"
    path = moved / "document.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    registry = L.load_registry(moved / "registry.json")
    assert L.asset_diagnostics(path, registry=registry) == []
    assert L.read_asset(moved, "media/link-inside.bin", DIGEST_A) == \
        b"open-timeline relocatable plate A\n"


def test_revoked_and_unknown_managed_ids_are_rejected(tmp_path):
    moved = copy_bundle(tmp_path)
    registry = L.load_registry(moved / "registry.json")
    # The revoked entry points at bytes whose digest matches member M's
    # recorded digest, so revocation alone is what rejects it.
    with pytest.raises(L.LocateError) as excinfo:
        L.read_asset(moved, "managed:relocatable-revoked", DIGEST_M,
                     registry=registry)
    assert excinfo.value.diagnostic == {
        "stage": "operation", "code": "EXECUTION_DENIED",
        "path": "managed:relocatable-revoked",
        "expected": "an active managed ID",
        "actual": "managed:relocatable-revoked",
        "remedy": "admit explicitly or do not invoke"}
    for locator, kwargs in [("managed:relocatable-unknown",
                             {"registry": registry}),
                            ("managed:relocatable-plate", {})]:
        with pytest.raises(L.LocateError) as excinfo:
            L.read_asset(moved, locator, DIGEST_M, **kwargs)
        assert excinfo.value.code == "UNRESOLVED"
        assert excinfo.value.diagnostic["stage"] == "resolution"
    # The same rejection at document level, with no fall-forward to A.
    doc = read_json(moved / "document.json")
    doc["definitions"][0]["members"][1]["locator"] = \
        "managed:relocatable-revoked"
    path = moved / "document.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    diags = L.asset_diagnostics(path, registry=registry)
    assert [(d["code"], d["path"]) for d in diags] == \
        [("EXECUTION_DENIED", "definitions[0]/members[1]/locator")]
    assert_no_host_paths(diags, tmp_path)
    publication = R.publish(path)
    results = {r["placement"]: r for r in R.reopen(
        path, publication, L.media_source(moved, registry=registry))}
    assert (results[U1]["status"], results[U1]["member"]) == ("resolved", "A")
    assert (results[U2]["status"], results[U2]["code"]) == \
        ("unresolved", "UNRESOLVED")


# ---------------------------------------------------------------------------
# Malformed locators, registry and manifest are structure faults
# ---------------------------------------------------------------------------

def test_malformed_locators_and_digests_are_invalid_schema(tmp_path):
    moved = copy_bundle(tmp_path)
    for locator in ("../outside.bin", "/abs.bin", "media\\plate-a.bin",
                    "https://example.invalid/x.bin", "managed:", ""):
        with pytest.raises(L.LocateError) as excinfo:
            L.read_asset(moved, locator)
        assert excinfo.value.code == "INVALID_SCHEMA", locator
        assert excinfo.value.diagnostic["stage"] == "structure"
    with pytest.raises(L.LocateError) as excinfo:
        L.read_asset(moved, "media/plate-a.bin", "sha256:XYZ")
    assert excinfo.value.code == "INVALID_SCHEMA"


def test_registry_and_manifest_strictness(tmp_path):
    moved = copy_bundle(tmp_path)
    duplicate = moved / "dup-registry.json"
    duplicate.write_text(
        '{"schema_version": 0, "schema_version": 0, "entries": {}}',
        encoding="utf-8")
    with pytest.raises(L.LocateError) as excinfo:
        L.load_registry(duplicate)
    assert excinfo.value.code == "INVALID_SCHEMA"
    assert str(tmp_path) not in json.dumps(excinfo.value.diagnostic)

    bad = moved / "bad-registry.json"
    bad.write_text(json.dumps({
        "schema_version": 0,
        "entries": {"managed:x": {"locator": "media/plate-a.bin",
                                  "digest": DIGEST_A, "surprise": True}}}),
        encoding="utf-8")
    with pytest.raises(L.LocateError) as excinfo:
        L.load_registry(bad)
    assert excinfo.value.code == "INVALID_SCHEMA"
    assert excinfo.value.diagnostic["path"] == "registry/entries/managed:x"

    manifest = moved / "manifest.json"
    text = manifest.read_text(encoding="utf-8").replace(
        '"schema_version": 0', '"schema_version": NaN')
    manifest.write_text(text, encoding="utf-8")
    with pytest.raises(L.LocateError) as excinfo:
        L.verify_manifest(manifest)
    assert excinfo.value.code == "INVALID_SCHEMA"


def test_cli_verifies_a_relocated_bundle_from_another_folder(tmp_path):
    moved = copy_bundle(tmp_path, "elsewhere/bundle")
    elsewhere = tmp_path / "elsewhere"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run(
        [sys.executable, "-m", "open_timeline.locate",
         str(moved / "manifest.json"), "--manifest", "--json"],
        cwd=str(elsewhere), env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    payload = json.loads(done.stdout)
    assert payload["diagnostics"] == []
    assert [(a["locator"], a["digest"]) for a in payload["assets"]] == \
        [("media/plate-a.bin", DIGEST_A),
         ("managed:relocatable-plate", DIGEST_M)]

    missing = subprocess.run(
        [sys.executable, "-m", "open_timeline.locate",
         str(moved / "missing-media.json"),
         "--registry", str(moved / "registry.json"), "--json"],
        cwd=str(elsewhere), env=env, capture_output=True, text=True)
    assert missing.returncode == 2
    diag = json.loads(missing.stdout)
    assert diag["code"] == "UNRESOLVED"
    assert diag["path"] == "definitions[0]/members[0]/locator"
    assert str(tmp_path) not in missing.stdout
