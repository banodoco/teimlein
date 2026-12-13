"""Support-policy docs match the code (OCD-10).

Expectations are derived from the code and the spec, never copied from
the documents under test: frozen values come from
``open_timeline.identity`` (cross-checked in ``corpus``), wire
operations from ``edit.WIRE_OPERATIONS``, the module inventory from the
``open_timeline/`` directory, licence files from ``LICENSE.md``, the
platform strings from the CI workflow, and diagnostic codes from the
Section 11.2 catalogue in ``spec/contract.md``.
"""

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from open_timeline import compose, corpus, edit, identity, otio_profile, producers, text  # noqa: E402

COMPAT = ROOT / "docs" / "COMPATIBILITY.md"
VERSIONING = ROOT / "docs" / "VERSIONING.md"
RELEASE = ROOT / "docs" / "RELEASE-CHECKLIST.md"
CLARIFICATIONS = ROOT / "docs" / "CLARIFICATIONS.md"
POLICY_DOCS = (COMPAT, VERSIONING, RELEASE, CLARIFICATIONS)
SPEC = ROOT / "spec" / "contract.md"
LICENSE = ROOT / "LICENSE.md"
WORKFLOW = ROOT / ".github" / "workflows" / "focused-proof.yml"

BACKTICK_PATH = re.compile(r"`([^`\s]+)`")
PATH_WITH_EXT = re.compile(
    r"^[\w./-]+\.(py|mjs|d\.ts|md|txt|json|yml|yaml)$")


def read(path):
    return path.read_text(encoding="utf-8")


def section(text, heading):
    start = text.index(heading)
    rest = text[start + len(heading):]
    end = rest.find("\n## ")
    return rest if end < 0 else rest[:end]


def table_rows(text):
    rows = []
    for line in text.splitlines():
        if line.startswith("|") and "---" not in line:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append([c.strip("`") for c in cells])
    return rows


def table_first_cells(text):
    return [row[0] for row in table_rows(text)]


def frozen_row(text, name):
    match = re.search(r"^\| `?" + re.escape(name) + r"`? \| `([^`]+)` \|",
                      text, re.MULTILINE)
    assert match, f"no frozen row for {name}"
    return match.group(1)


def spec_section_one():
    text = read(SPEC)
    start = text.index("## 1. Frozen names and versions")
    return text[start:text.index("## 2.", start)]


def spec_codes():
    text = read(SPEC)
    catalogue = text[text.index("### 11.2 Code catalogue"):]
    catalogue = catalogue[:catalogue.index("\n## ", 10)]
    return set(re.findall(r"^\| `([A-Z_]+)` \|", catalogue, re.MULTILINE))


def test_frozen_versions_match_code_and_spec():
    doc = read(COMPAT)
    frozen = section(doc, "## Frozen versions")
    assert frozen_row(frozen, "schema_version") == str(
        identity.SCHEMA_VERSION)
    assert frozen_row(frozen, "profile_id") == identity.PROFILE_ID
    assert frozen_row(frozen, "otio_version") == identity.OTIO_VERSION
    assert frozen_row(frozen, "Batch protocol version") == str(
        identity.SCHEMA_VERSION)
    # The same constants, restated in the other two policy docs.
    for path in (VERSIONING, RELEASE):
        text = read(path)
        assert identity.PROFILE_ID in text
        assert identity.OTIO_VERSION in text
    assert frozen_row(read(VERSIONING), "schema_version") == str(
        identity.SCHEMA_VERSION)
    assert frozen_row(read(VERSIONING), "profile_id") == identity.PROFILE_ID
    assert frozen_row(read(VERSIONING), "otio_version") == \
        identity.OTIO_VERSION
    assert frozen_row(read(VERSIONING),
                      "Producer declaration schema") == str(
        producers.DECLARATION_SCHEMA_VERSION)
    # Code-internal agreement and the spec Section 1 values.
    assert corpus.PROFILE_ID == identity.PROFILE_ID
    assert corpus.OTIO_PIN == identity.OTIO_VERSION
    assert producers.DECLARATION_SCHEMA_VERSION == identity.SCHEMA_VERSION
    sec1 = spec_section_one()
    assert identity.PROFILE_ID in sec1
    assert identity.OTIO_VERSION in sec1
    assert corpus.SCHEMA_VERSION == identity.SCHEMA_VERSION \
        if hasattr(corpus, "SCHEMA_VERSION") else True


def test_wire_operations_match_edit_catalogue():
    doc = read(COMPAT)
    ops_section = section(doc, "## Documented wire operations")
    documented = [c for c in table_first_cells(ops_section)
                  if c != "op"]
    assert set(documented) == set(edit.WIRE_OPERATIONS)
    assert len(documented) == len(edit.WIRE_OPERATIONS)
    # The callable-only operation is named as not wire, not listed above.
    assert "move_use" not in documented
    assert "move_use" not in edit.WIRE_OPERATIONS
    assert "windows" in doc


def test_module_inventory_matches_directory():
    doc = read(COMPAT)
    inventory = section(doc, "## Module inventory")
    listed = [row[1] for row in table_rows(inventory)
              if len(row) > 1 and row[1].endswith(".py")]
    on_disk = {f"open_timeline/{p.name}"
               for p in (ROOT / "open_timeline").glob("*.py")}
    assert set(listed) == on_disk
    for rel in listed:
        assert (ROOT / rel).is_file(), rel


def test_every_cited_path_exists():
    for path in POLICY_DOCS:
        for token in BACKTICK_PATH.findall(read(path)):
            if PATH_WITH_EXT.match(token) and "/" in token \
                    and "*" not in token:
                assert (ROOT / token).is_file(), f"{path.name}: {token}"


def test_licence_files_cited_exist_and_match_license_md():
    compat = section(read(COMPAT), "## Licences")
    cited = set(re.findall(r"`(LICENSES/[^`]+)`", compat))
    in_license = set(re.findall(r"\((LICENSES/[^)]+)\)", read(LICENSE)))
    assert cited == in_license
    assert cited
    for rel in cited:
        assert (ROOT / rel).is_file(), rel


def test_maintainers_and_governance_cited():
    sentence = ("Owner: banodoco (repository owner). Interim technical "
                "maintainer: the Plan 129 orchestrator, until the owner "
                "appoints a permanent maintainer (pending owner "
                "decision).")
    for path in (COMPAT, VERSIONING, RELEASE):
        text = read(path)
        assert sentence in text, path.name
        assert "GOVERNANCE.md" in text, path.name
        assert "LICENSE.md" in text or "LICENSES/" in text, path.name


def test_unknown_feature_codes_are_catalogued():
    doc = read(COMPAT)
    codes = spec_codes()
    for code in ("INVALID_SCHEMA", "UNSUPPORTED_EFFECT",
                 "UNSUPPORTED_PRODUCER", "EXECUTION_DENIED",
                 "PRESERVATION_REQUIRED"):
        assert code in codes, code
        assert code in doc, code


def test_minimum_reader_and_known_limitations_present():
    doc = read(COMPAT)
    reader = section(doc, "## Minimum reader")
    for number in range(1, 9):
        assert re.search(rf"^{number}\. ", reader, re.MULTILINE), number
    limitations = section(doc, "## Known limitations")
    release_gate = section(read(RELEASE), "## Known limitations")
    markers = [
        "adapter pin swap between hash and exec",
        "a detached grandchild survives a successful run",
        "a relative admission root resolves against cwd",
        "a setsid child escapes and admission is not a sandbox",
        "stronger overlay and flattening proofs (OCD-10c condition 4)",
        "INVALID_MEDIA, OUTPUT_EXISTS and INVALID_RANGE-for-timeout",
        "must be reconciled with §11.2 (OCD-10c condition 5)",
        "does not wrap timeout or missing-interpreter errors in ClientError and has no output cap",
        "clients do not guard '-'-prefixed arguments",
        "expected_reads do not bind to the operation target",
        "a §12.3 addendum for `windows`",
        "compose validation reports in object order rather than §7 stage order",
        "teimlein.compose is an implementation extension, not a v0 wire claim",
        "UF-6 (approved limitation, disclosed)",
        "Winter as shipped refuses to render",
        "media synthesized by the trial, not on shipped bytes",
        "never reach pixels in the reference renderer",
    ]
    for marker in markers:
        assert marker in limitations, marker
        assert marker in release_gate, marker
    assert compose.NAMESPACE in doc
    assert compose.NAMESPACE == "teimlein.compose"


def test_platform_evidence_matches_workflow_and_code():
    release = read(RELEASE)
    workflow = read(WORKFLOW)
    runner = re.search(r"runs-on: (\S+)", workflow).group(1)
    python_version = re.search(r"python-version: '([^']+)'",
                               workflow).group(1)
    assert runner in release
    assert python_version in release
    # Node evidence is recorded in the client decision document.
    decision = read(ROOT / "clients" / "DECISION.md")
    assert re.search(r"Node v22\.", decision)
    assert "Node 22" in release
    # Stock OTIO is an optional, guarded test dependency only.
    interchange = read(ROOT / "tests" / "test_interchange.py")
    assert 'importorskip("opentimelineio")' in interchange
    assert identity.OTIO_VERSION in release
    # Production imports are standard-library only.
    stdlib = sys.stdlib_module_names
    for module_path in sorted((ROOT / "open_timeline").glob("*.py")):
        tree = ast.parse(module_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 \
                    and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                assert name in stdlib or name == "open_timeline", \
                    f"{module_path.name} imports non-stdlib {name}"


def _subcommand_choices(parser):
    for action in parser._actions:
        if getattr(action, "choices", None) and \
                isinstance(action.choices, dict):
            return set(action.choices)
    return set()


def test_documented_cli_subcommands_exist():
    documented = set()
    for path in POLICY_DOCS:
        documented.update(re.findall(
            r"open_timeline\.([a-z_]+)\s+"
            r"(write|check|read|export-flattened|validate|format|batch)\b",
            read(path)))
    # The OTIO profile CLI (UF-1) is documented in both policy docs.
    assert {("otio_profile", sub) for sub in
            ("write", "check", "read", "export-flattened")} <= documented
    # Code-derived parser choices for the subcommand modules.
    parsers = {"text": text._build_parser(),
               "otio_profile": otio_profile._build_parser()}
    assert _subcommand_choices(parsers["text"]) == {"validate", "format"}
    assert _subcommand_choices(parsers["otio_profile"]) == {
        "write", "check", "read", "export-flattened"}
    for module, subcommand in sorted(documented):
        if module in parsers:
            assert subcommand in _subcommand_choices(parsers[module]), \
                (module, subcommand)
        proc = subprocess.run(
            [sys.executable, "-m", f"open_timeline.{module}",
             subcommand, "--help"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        assert proc.returncode == 0, (module, subcommand, proc.stderr)


def test_documented_diagnostic_codes_are_catalogued():
    codes = spec_codes()
    mentioned = set()
    for path in POLICY_DOCS:
        mentioned.update(re.findall(
            r"`([A-Z]+(?:_[A-Z]+)+)`", read(path)))
    # Python constant names cited in the docs are not diagnostic codes.
    constants = set()
    for module_path in (ROOT / "open_timeline").glob("*.py"):
        for node in ast.parse(module_path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id.isupper():
                        constants.add(target.id)
    mentioned -= constants
    assert {"INVALID_SCHEMA", "PRESERVATION_REQUIRED",
            "UNSUPPORTED_PRODUCER"} <= mentioned
    assert mentioned <= codes, sorted(mentioned - codes)


def test_applied_edit_canonical_rewrite_documented():
    text = read(CLARIFICATIONS)
    assert "is rewritten canonically on an applied edit" in text
    assert "format --check" in text
    assert "keep a copy" in text


def test_ocd11b_doc_dispositions():
    compat = read(COMPAT)
    # CC0 row follows LICENSE.md wording; interim authority is limited
    # to the one delegated branch in every policy doc.
    licences = section(compat, "## Licences")
    assert "synthetic fixtures and synthetic sample media" in licences
    limit = "limited to `release/18/plan-129` per `GOVERNANCE.md`"
    for path in (COMPAT, VERSIONING, RELEASE):
        assert limit in read(path), path.name
    # A Node-absent skip is not a pass.
    assert 'A Node-absent skip is "not a pass"' in read(RELEASE)
    # Open item (f): the borrowed codes live in render and adapters.
    for path in (COMPAT, RELEASE):
        gate = section(read(path), "## Known limitations")
        start = gate.index("- (f) borrowed")
        end = gate.index("\n- (", start + 1)
        borrowed = gate[start:end]
        assert "open_timeline/producers.py" not in borrowed
        assert "open_timeline/render.py" in borrowed
        assert "open_timeline/adapters.py" in borrowed
