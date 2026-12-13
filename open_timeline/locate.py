"""Document-relative bases and the managed-ID resolver (OCD-10e).

A locator finds candidate bytes; it supplies no bytes by itself
(Section 2) and this module supplies none either: it only reads the
local files a document or a registry names, inside an authorized
root, and checks their content identity. Nothing here imports,
probes or executes a producer, and nothing reads corpus expected
answers. ``open_timeline.resolve.media_directory`` routes through
:func:`media_source`, so publication reopening shares this
confinement.

Callable API, each mode also reachable as
``python -m open_timeline.locate``:

- :func:`document_base` is the document-relative base of a document
  path: the folder holding the document, never the working
  directory (Sections 3.4, 9.2).
- :func:`read_asset` admits one locator under a base (or, for a
  managed ID, through a registry), verifies its ``sha256:`` digest
  when one is expected, and otherwise raises :class:`LocateError`
  with a Section 11 diagnostic. There is no path fallback for a
  managed ID and no substitution of any other resource.
- :func:`load_registry` reads the independent managed-ID registry:
  one strict JSON file mapping each managed ID to a
  document-relative locator and digest, with revocation.
- :func:`media_source` is the mapping ``resolve.reopen`` consumes:
  a locator that cannot be admitted yields no bytes (``KeyError``),
  which reopening reports as ``UNRESOLVED``. No digest is checked
  here; reopening compares the frozen publication digest.
- :func:`asset_diagnostics` and :func:`verify_assets` check every
  member of a document; :func:`verify_manifest` checks a
  dependency manifest (Section 14.1 shape, extended in Decision 7)
  the same way. Verification collects every fault instead of
  stopping at the first.

Decisions
---------

The contract leaves the following open; each choice is the smallest
behaviour consistent with it.

1. Bases. A document-relative locator resolves against the folder
   holding the declaring document (:func:`document_base`), never
   the working directory; an explicit ``base`` argument overrides
   it. A registry entry locator resolves against the registry
   file's folder, which is the managed authorized root, so the
   resolver stays independent of any document folder. Reading a
   document from a decoded mapping needs an explicit base.
2. Confinement. The candidate path is fully resolved (symlinks
   included) and must stay inside the authorized root. A symlink
   that stays inside is allowed; one that leaves is refused at
   admission with ``EXECUTION_DENIED`` (Section 9.2). A locator
   that is malformed as wire shape (absolute, a ``..`` segment, a
   backslash, a URL scheme, a bad managed ID) is ``INVALID_SCHEMA``
   at the structure stage, mirroring ``open_timeline.identity``.
3. Content identity. Identity is ``sha256:`` over the exact bytes.
   The expected digest (the member digest, Section 4.3) is
   checked after reading. For a managed ID the registry digest is
   checked against the bytes first; the expected digest is then
   checked against the same bytes, so either mismatch is
   ``DIGEST_MISMATCH`` with the compared digests named.
4. Missing-resource behaviour. An absent or unreadable file, an
   unknown managed ID, and a managed ID with no resolver are
   ``UNRESOLVED`` at the resolution stage: the named resource
   simply is not there. A revoked managed ID is an admission
   refusal by its resolver, ``EXECUTION_DENIED`` at the operation
   stage (Section 9.2). Nothing falls forward: no other locator,
   member, default or pin is substituted, in this module or in
   reopening through :func:`media_source`.
5. Registry shape. ``{"schema_version": 0, "entries": {<managed
   ID>: {"locator": ..., "digest": ..., "revoked": ...}}}`` reads
   under the strict loader of ``open_timeline.inspect`` (duplicate
   keys and non-finite numbers are ``INVALID_SCHEMA``). Entry
   fields are exactly ``locator`` and ``digest``, plus optional
   boolean ``revoked`` (absent means not revoked). Revocation is
   recorded in the registry itself; editing it is how an ID is
   revoked or reinstated.
6. No implicit resolver. A managed ID resolves only when the
   caller passes a registry (or a manifest names one, Decision
   7). A sibling ``registry.json`` is never discovered silently.
7. Manifest shape. ``{"schema_version": 0, "profile_id": ...,
   "document": ..., "registry": ..., "media": [{"locator": ...,
   "digest": ...}]}`` with ``registry`` optional and every path
   relative to the manifest folder. Verification checks that the
   named document exists inside the folder and that every media
   digest matches the admitted bytes. Whether the manifest lists
   exactly the document's members is the caller's check; this
   module verifies bytes, not set equality.
8. Diagnostic paths. A standalone failure names the locator
   string itself; a document member failure names
   ``definitions[i]/members[j]/locator``; a manifest failure names
   ``media[i]/locator`` (or ``document``). Expected and actual
   carry locators and digests only, never absolute host paths or
   file contents (Section 11.1).
9. Scope. Member walking presupposes the Section 4 catalogue;
   shape faults found while walking are ``INVALID_SCHEMA``
   diagnostics, and full validation stays with
   ``open_timeline.text`` / ``open_timeline.identity``. This
   module performs identity and reading only: no selection, no
   clock arithmetic, no fall-through of any kind.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping

from open_timeline.identity import PROFILE_ID, SCHEMA_VERSION
from open_timeline.inspect import _reject_nonfinite, load_raw

__all__ = [
    "LocateError",
    "ManagedRegistry",
    "document_base",
    "load_registry",
    "read_asset",
    "media_source",
    "asset_diagnostics",
    "verify_assets",
    "verify_manifest",
    "main",
]

_MANAGED_RE = re.compile(r"^managed:[A-Za-z0-9][A-Za-z0-9._-]*$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class LocateError(ValueError):
    """A locator failure carrying Section 11 diagnostics.

    ``diagnostic`` is the first of ``diagnostics`` in sorted order.
    """

    def __init__(self, *diagnostics):
        self.diagnostics = list(diagnostics)
        self.diagnostic = self.diagnostics[0]
        super().__init__(
            f"{self.diagnostic['code']} {self.diagnostic['path']}: "
            f"{self.diagnostic['remedy']}")

    @property
    def code(self):
        return self.diagnostic["code"]


def _diag(stage, code, path, expected, actual, remedy):
    return {"stage": stage, "code": code, "path": path,
            "expected": expected, "actual": actual, "remedy": remedy}


def _sorted(diags):
    return sorted(
        diags,
        key=lambda d: (d["path"], d["code"], json.dumps(
            d["actual"], sort_keys=True, ensure_ascii=False, default=str)))


def _fail(stage, code, path, expected, actual, remedy):
    raise LocateError(_diag(stage, code, path, expected, actual, remedy))


def _check_relative(locator, path):
    """Section 3.4 document-relative grammar; returns the locator."""
    if not isinstance(locator, str) or not locator or "\x00" in locator:
        _fail("structure", "INVALID_SCHEMA", path,
              "a document-relative path or managed ID", locator,
              "name the resource with a portable locator")
    if locator.startswith("/") or "\\" in locator or "://" in locator \
            or ".." in locator.split("/"):
        _fail("structure", "INVALID_SCHEMA", path,
              "a document-relative path without '..' segments", locator,
              "keep the locator inside the authorized root")
    return locator


def _check_digest(value, path):
    if not isinstance(value, str) or not _DIGEST_RE.match(value):
        _fail("structure", "INVALID_SCHEMA", path,
              "sha256:<64 lowercase hex>", value,
              "record the sha256 digest of the exact bytes")
    return value


def document_base(document_path):
    """The folder holding ``document_path``, fully resolved.

    Relative locators of that document resolve here, never against
    the working directory (Sections 3.4, 9.2).
    """
    return Path(document_path).resolve().parent


def _root(base):
    """Authorized root directory for ``base`` (a document file path
    names its folder, as in :func:`document_base`)."""
    root = Path(base).resolve()
    return root.parent if root.is_file() else root


def _read_confined(root, locator, path):
    """Bytes of ``locator`` under ``root``, or a Section 11 refusal.

    The fully resolved path must stay inside ``root``: a symlink
    leaving it is ``EXECUTION_DENIED`` even when the bytes behind
    it would match. Absent or unreadable is ``UNRESOLVED``.
    """
    try:
        resolved = (root / locator).resolve()
    except (ValueError, RuntimeError, OSError):
        resolved = None
    if resolved is None or not resolved.is_relative_to(root):
        # A locator that cannot name a path at all (for example a
        # symlink loop) names no admitted resource.
        if resolved is not None:
            _fail("operation", "EXECUTION_DENIED", path,
                  "a path inside the authorized root", locator,
                  "admit explicitly or do not invoke")
        _fail("resolution", "UNRESOLVED", path,
              "readable bytes inside the authorized root", locator,
              "supply the named resource inside the authorized root")
    try:
        return resolved.read_bytes()
    except OSError:
        _fail("resolution", "UNRESOLVED", path,
              "readable bytes inside the authorized root", locator,
              "supply the named resource inside the authorized root")


@dataclass(frozen=True)
class ManagedRegistry:
    """A loaded managed-ID registry and its authorized root."""

    base: Path
    entries: dict

    def entry(self, managed_id):
        return self.entries.get(managed_id)


def _load_strict(source, kind):
    """One JSON object under the strict loader (Decision 5)."""
    try:
        return load_raw(source)
    except ValueError as exc:
        diagnostic = getattr(exc, "diagnostic", None)
        if diagnostic is None:
            _fail("structure", "INVALID_SCHEMA", kind,
                  "readable UTF-8 JSON object", "invalid text",
                  f"supply a strict JSON {kind}")
        if diagnostic["path"] == "document":
            diagnostic = {**diagnostic, "path": kind}
        raise LocateError(diagnostic) from exc


def load_registry(path):
    """Read and validate the managed-ID registry at ``path``.

    Strict JSON (duplicate keys and non-finite numbers refused).
    The registry folder becomes the managed authorized root.
    """
    raw = _load_strict(path, "registry")
    entries = {}
    if set(raw) != {"schema_version", "entries"}:
        _fail("structure", "INVALID_SCHEMA", "registry",
              "fields {schema_version, entries}", sorted(raw),
              "supply the registry shape of Decision 5")
    if raw["schema_version"] != SCHEMA_VERSION \
            or isinstance(raw["schema_version"], bool):
        _fail("structure", "INVALID_SCHEMA", "registry/schema_version",
              SCHEMA_VERSION, raw["schema_version"],
              "supply a version 0 registry")
    if not isinstance(raw["entries"], Mapping):
        _fail("structure", "INVALID_SCHEMA", "registry/entries",
              "an object mapping managed IDs to entries",
              type(raw["entries"]).__name__,
              "map each managed ID to its locator and digest")
    for managed_id in sorted(raw["entries"]):
        epath = f"registry/entries/{managed_id}"
        entry = raw["entries"][managed_id]
        if not _MANAGED_RE.match(managed_id):
            _fail("structure", "INVALID_SCHEMA", epath,
                  "managed:<id>", managed_id, "fix the managed ID")
        if not isinstance(entry, Mapping) \
                or not set(entry) <= {"locator", "digest", "revoked"} \
                or not {"locator", "digest"} <= set(entry):
            _fail("structure", "INVALID_SCHEMA", epath,
                  "fields {locator, digest, revoked?}", entry,
                  "record the locator and digest of the managed bytes")
        _check_relative(entry["locator"], f"{epath}/locator")
        if entry["locator"].startswith("managed:"):
            _fail("structure", "INVALID_SCHEMA", f"{epath}/locator",
                  "a document-relative path", entry["locator"],
                  "point the managed ID at local bytes, not an ID")
        _check_digest(entry["digest"], f"{epath}/digest")
        revoked = entry.get("revoked", False)
        if not isinstance(revoked, bool):
            _fail("structure", "INVALID_SCHEMA", f"{epath}/revoked",
                  "a boolean", revoked, "record revocation as a boolean")
        entries[managed_id] = {"locator": entry["locator"],
                               "digest": entry["digest"],
                               "revoked": revoked}
    return ManagedRegistry(base=document_base(path), entries=entries)


def _digest_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _fetch(base, locator, registry, path):
    """Admitted bytes for ``locator`` plus any registry digest.

    Returns ``(bytes, registry_digest_or_None)``. Every refusal is
    a :class:`LocateError` diagnostic; nothing is substituted
    (Decision 4). Digest comparison is the caller's step.
    """
    if not isinstance(locator, str) or not locator:
        _fail("structure", "INVALID_SCHEMA", path,
              "a document-relative path or managed ID", locator,
              "name the resource with a portable locator")
    if locator.startswith("managed:"):
        if not _MANAGED_RE.match(locator):
            _fail("structure", "INVALID_SCHEMA", path,
                  "managed:<id>", locator, "fix the managed ID")
        if registry is None:
            _fail("resolution", "UNRESOLVED", path,
                  "a named managed-ID resolver", locator,
                  "supply the registry that names this managed ID")
        entry = registry.entry(locator)
        if entry is None:
            _fail("resolution", "UNRESOLVED", path,
                  "an active managed ID in the registry", locator,
                  "register the managed ID or retarget the member")
        if entry["revoked"]:
            _fail("operation", "EXECUTION_DENIED", path,
                  "an active managed ID", locator,
                  "admit explicitly or do not invoke")
        data = _read_confined(Path(registry.base), entry["locator"], path)
        return data, entry["digest"]
    _check_relative(locator, path)
    return _read_confined(_root(base), locator, path), None


def read_asset(base, locator, expected_digest=None, *, registry=None):
    """Bytes for ``locator``, digest-checked when one is expected.

    ``base`` is the document base directory (a document file path
    also works, Decision 1). ``registry`` is required for a
    managed ID and ignored otherwise. Raises :class:`LocateError`
    with one Section 11 diagnostic on any refusal.
    """
    path = locator if isinstance(locator, str) and locator else "locator"
    if expected_digest is not None:
        _check_digest(expected_digest, path)
    data, registry_digest = _fetch(base, locator, registry, path)
    actual = _digest_of(data)
    if registry_digest is not None and actual != registry_digest:
        _fail("resolution", "DIGEST_MISMATCH", path,
              registry_digest, actual,
              "re-pin with the bytes the registry recorded")
    if expected_digest is not None and actual != expected_digest:
        _fail("resolution", "DIGEST_MISMATCH", path,
              expected_digest, actual,
              "re-pin with the member digest")
    return data


def media_source(base, registry=None):
    """Bytes by locator for ``resolve.reopen`` (Decision 9).

    A locator that cannot be admitted — absent, escaping through
    a symlink, an unknown or revoked managed ID — yields no bytes
    (``KeyError``), so reopening reports it ``UNRESOLVED`` and
    never falls forward. Digests are not checked here: reopening
    compares the frozen publication digest.
    """
    class _Source:
        def __getitem__(self, locator):
            try:
                data, _digest = _fetch(base, locator, registry, locator)
            except LocateError:
                raise KeyError(locator) from None
            return data

    return _Source()


def _load_source(source):
    """Decoded document plus its derived base, or one diagnostic.

    A path reads through the strict loader (duplicate keys and
    non-finite numbers refused); a mapping must already be plain
    finite JSON values. The derived base is ``None`` for a mapping.
    """
    if isinstance(source, Mapping):
        try:
            _reject_nonfinite(dict(source), "")
        except ValueError as exc:
            raise LocateError(exc.diagnostic) from exc
        return source, None
    if isinstance(source, (str, Path)):
        return _load_strict(source, "document"), document_base(source)
    _fail("structure", "INVALID_SCHEMA", "document",
          "decoded editable view object or .json path",
          type(source).__name__, "pass decoded JSON or a .json path")


def _member_rows(raw):
    """Walked members plus shape faults (see ``_check_rows``)."""
    rows, diags = [], []
    definitions = raw.get("definitions") if isinstance(raw, Mapping) else None
    if not isinstance(definitions, list):
        diags.append(_diag("structure", "INVALID_SCHEMA", "definitions",
                           "an array of definition revisions", definitions,
                           "supply an editable view per contract Section 4"))
        return rows, diags
    for i, defn in enumerate(definitions):
        members = defn.get("members") if isinstance(defn, Mapping) else None
        mpath = f"definitions[{i}]/members"
        if not isinstance(members, list):
            diags.append(_diag("structure", "INVALID_SCHEMA", mpath,
                               "an array of members", members,
                               "supply an editable view per contract Section 4"))
            continue
        for j, member in enumerate(members):
            path = f"{mpath}[{j}]/locator"
            if not isinstance(member, Mapping):
                diags.append(_diag("structure", "INVALID_SCHEMA", path,
                                   "a member object", member,
                                   "supply an editable view per contract Section 4"))
                continue
            rows.append((path, f"{mpath}[{j}]/digest",
                         member.get("locator"), member.get("digest")))
    return rows, diags


def _check_rows(rows, base, registry):
    """Diagnostics and verified rows for walked asset rows.

    Each row is ``(locator_path, digest_path, locator, digest)``.
    """
    diags, verified, seen = [], [], set()
    for path, digest_path, locator, digest in rows:
        try:
            _check_digest(digest, digest_path)
            data, registry_digest = _fetch(base, locator, registry, path)
            actual = _digest_of(data)
            if registry_digest is not None and actual != registry_digest:
                _fail("resolution", "DIGEST_MISMATCH", path,
                      registry_digest, actual,
                      "re-pin with the bytes the registry recorded")
            if actual != digest:
                _fail("resolution", "DIGEST_MISMATCH", path, digest,
                      actual, "re-pin with the member digest")
        except LocateError as exc:
            diags.append(exc.diagnostic)
            continue
        key = (locator, digest)
        if key not in seen:
            seen.add(key)
            verified.append({"locator": locator, "digest": digest,
                             "size": len(data)})
    return _sorted(diags), verified


def _check_document(source, base, registry):
    raw, derived = _load_source(source)
    root = base if base is not None else derived
    if root is None:
        return [_diag("structure", "INVALID_SCHEMA", "document",
                      "a document base directory", "none",
                      "pass the document path or an explicit base")], []
    rows, shape_diags = _member_rows(raw)
    diags, verified = _check_rows(rows, root, registry)
    return _sorted(diags + shape_diags), verified


def asset_diagnostics(source, *, base=None, registry=None):
    """Section 11 diagnostics for every member asset of a document.

    Empty means every member's bytes were admitted under the
    document base (or the registry, for a managed ID) and match
    the recorded digest. Faults are collected, never fallen
    forward from.
    """
    diags, _verified = _check_document(source, base, registry)
    return diags


def verify_assets(source, *, base=None, registry=None):
    """Verified asset rows for a document, or every fault raised.

    Each row is ``{"locator", "digest", "size"}`` for one distinct
    member asset, in document order.
    """
    diags, verified = _check_document(source, base, registry)
    if diags:
        raise LocateError(*diags)
    return verified


def verify_manifest(manifest_path, *, registry=None):
    """Verified media rows for a dependency manifest (Decision 7).

    The manifest, its document and registry names, and every
    media entry resolve under the manifest folder. Raises
    :class:`LocateError` with every fault collected.
    """
    raw = _load_strict(manifest_path, "manifest")
    base = document_base(manifest_path)
    diags = []
    allowed = {"schema_version", "profile_id", "document", "registry",
               "media"}
    required = {"schema_version", "profile_id", "document", "media"}
    if not required <= set(raw) or not set(raw) <= allowed:
        diags.append(_diag("structure", "INVALID_SCHEMA", "manifest",
                           "fields {schema_version, profile_id, document,"
                           " registry?, media}", sorted(raw),
                           "supply the manifest shape of Decision 7"))
    if raw.get("schema_version") != SCHEMA_VERSION \
            or isinstance(raw.get("schema_version"), bool):
        diags.append(_diag("structure", "INVALID_SCHEMA",
                           "manifest/schema_version", SCHEMA_VERSION,
                           raw.get("schema_version"),
                           "supply a version 0 manifest"))
    if raw.get("profile_id") != PROFILE_ID:
        diags.append(_diag("structure", "INVALID_SCHEMA",
                           "manifest/profile_id", PROFILE_ID,
                           raw.get("profile_id"),
                           "supply a manifest for this profile"))
    document_name = raw.get("document")
    try:
        _check_relative(document_name, "document")
        if document_name.startswith("managed:"):
            _fail("structure", "INVALID_SCHEMA", "document",
                  "a document-relative path", document_name,
                  "name the document file inside the manifest folder")
        _read_confined(base, document_name, "document")
    except LocateError as exc:
        diags.append(exc.diagnostic)
    active = registry
    if active is None and "registry" in raw:
        try:
            _check_relative(raw["registry"], "registry")
            if raw["registry"].startswith("managed:"):
                _fail("structure", "INVALID_SCHEMA", "registry",
                      "a document-relative path", raw["registry"],
                      "name the registry file inside the manifest folder")
            _read_confined(base, raw["registry"], "registry")
            active = load_registry(base / raw["registry"])
        except LocateError as exc:
            diags.append(exc.diagnostic)
            active = None
    rows = []
    media = raw.get("media")
    if not isinstance(media, list):
        diags.append(_diag("structure", "INVALID_SCHEMA", "media",
                           "an array of {locator, digest}", media,
                           "list every dependency with its digest"))
    else:
        for i, entry in enumerate(media):
            path = f"media[{i}]/locator"
            if not isinstance(entry, Mapping) \
                    or set(entry) != {"locator", "digest"}:
                diags.append(_diag(
                    "structure", "INVALID_SCHEMA", path,
                    "fields {locator, digest}", entry,
                    "list the locator and digest of each dependency"))
                continue
            rows.append((path, f"media[{i}]/digest",
                         entry["locator"], entry["digest"]))
    asset_diags, verified = _check_rows(rows, base, active)
    diags = _sorted(diags + asset_diags)
    if diags:
        raise LocateError(*diags)
    return verified


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="open-timeline locate",
        description="Verify the assets a document or manifest names.")
    parser.add_argument("path", help="editable view .json document, "
                        "or a dependency manifest with --manifest")
    parser.add_argument("--manifest", action="store_true",
                        help="treat PATH as a dependency manifest")
    parser.add_argument("--registry", metavar="PATH",
                        help="managed-ID registry file (named resolver)")
    parser.add_argument("--base", metavar="DIR",
                        help="explicit document base directory")
    parser.add_argument("--json", action="store_true",
                        help="emit one machine-readable object")
    return parser


def main(argv=None):
    """CLI entry point; returns 0 on success and 2 on a diagnostic."""
    args = _build_parser().parse_args(argv)
    try:
        registry = None if args.registry is None \
            else load_registry(args.registry)
        if args.manifest:
            rows = verify_manifest(args.path, registry=registry)
        else:
            rows = verify_assets(args.path, base=args.base,
                                 registry=registry)
    except LocateError as exc:
        if args.json:
            print(json.dumps(exc.diagnostic, ensure_ascii=False))
        else:
            for diagnostic in exc.diagnostics:
                print(f"{diagnostic['code']} {diagnostic['path']}: "
                      f"{diagnostic['remedy']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"assets": rows, "diagnostics": []},
                         ensure_ascii=False, indent=2))
    else:
        for row in rows:
            print(f"{row['locator']} {row['digest']} {row['size']} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
