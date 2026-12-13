"""Composition evaluation over the decoded editable view (OCD-8c).

``compose(source, frames=())`` reads one editable-view document and
returns an evaluation plan: the picture layer order, every placement's
first and last film frame with its local and source time there, the
scoped effects with the placements each one targets, the transitions
with their explicit source-handle regions, and one plan per requested
film frame listing the contributing layers bottom to top with exact
local time, source index, opacity and transform.

Identity comes from :mod:`open_timeline.identity`, track and body
time from :mod:`open_timeline.clock`, and the strict reader and parsed
context from :mod:`open_timeline.inspect`.  Nothing here reads OTIO
structures or corpus expected answers, and nothing executes a
producer.  Run as ``python -m open_timeline.compose PATH --at 192``.

Decisions
---------
Nothing in the frozen contract (Sections 4 and 9) carries opacity,
transforms, curves, effect targets or transitions, so they live in one
namespaced extension envelope, ``extensions["teimlein.compose"]``,
which the profile reader preserves untouched.  Other extension keys
are inert and preserved.  Inside this namespace every field is
catalogued: an unknown or malformed field is ``INVALID_SCHEMA``.

- **Wire rationals.**  Every number inside the envelope is a Section
  3.1 wire rational.  Time and length (effect ranges, curve frame
  keys, handles, positions) carry unit ``frames``; opacity and effect
  values carry unit ``linear``.  A curve is
  ``{"keys": [{"frame": ..., "value": ...}]}`` keyed in whole local
  frames; a vector value is a two-component list.
- **Layer order.**  Picture tracks stack in film order: the first
  track in ``film.tracks`` is the bottom layer and every later track
  draws above the ones before it, as in the Section 5.1 OTIO Stack.
  Plans list layers bottom to top.  Audio tracks mix independently of
  picture order.
- **Overlap.**  A track stays sequential (Section 6.3), so overlapping
  layers are separate tracks.  A gap inside a nested body is a
  transparent hole in that layer only: lower layers show through and
  higher layers are untouched (isolated compositing).
- **Local time.**  A placement's local time is its position in the
  selected definition body, ``in + (film time - placement start) *
  speed``; source time follows Section 6.1 through the body clip.
  Curves on a placement are keyed in its local time in whole frames.
- **Curves.**  Linear interpolation between neighbouring keys, exact
  rationals, hold the first key before and the last key after.
- **Opacity and transform.**  ``opacity`` is a wire rational or curve
  in ``[0, 1]`` and defaults to 1; ``transform.position`` is a
  two-component vector or curve in frame units and defaults to
  ``[0, 0]``.  Evaluation reports them; it does not draw pixels.
- **Effective status.**  Only ``output`` contributors render (Section
  6.5).  A ``draft`` or ``guide`` use or body clip is never a layer
  and never contributes to a dissolve; a resolved draft or guide
  placement is reported with that status, not as unresolved.
- **Scoped effects.**  A film-level effect has a target: one track,
  one placement path, or the whole composition, whose family must be
  the effect's family.  Its curve is keyed in film time from the
  effect start, so it continues across cuts; its range lies inside
  the film.  ``color-grade`` is the one admitted kind; any other
  kind, disabled or not, is ``UNSUPPORTED_EFFECT``.  Disabled effects
  are preserved and never listed.
- **Unknown profile effects.**  A Section 9.1 effect of any kind other
  than ``gain`` on a use or body clip, enabled or not, is
  ``UNSUPPORTED_EFFECT`` at the capability stage; nothing is
  evaluated.
- **Transitions.**  A ``dissolve`` joins two adjacent placements on
  one picture track.  ``handles.from`` and ``handles.to`` are the
  source media the outgoing and incoming sides offer beyond their own
  placement, in whole film frames; the region is
  ``[cut - handles.to, cut + handles.from)``.  Both inputs contribute
  in the region with linear weights and the ordinary layers of that
  track yield to them.  Ordinary (non-transition) contributors follow
  the half-open placement windows of Sections 3.2 and 6.1: a placement
  is listed at a frame only when ``start <= frame < end``.  Inside a
  transition region the two dissolve inputs are instead listed as
  labelled transition contributors (``role`` is
  ``"transition_contributor"``, with ``transition_id``,
  ``handle_local`` and ``in_placement_window``), so a handle input
  outside its own window (the outgoing side at or after the cut, the
  incoming side before it) is never mistaken for an ordinary layer.
  Two transitions on one track with overlapping
  regions, one cut twice included, are ``INVALID_SCHEMA``.  A missing
  or fractional handle is ``INVALID_SCHEMA`` / ``INVALID_TIME``; a
  handle that runs past the body or member is
  ``RANGE_EXCEEDS_MEMBER``; an unknown transition kind is
  ``UNSUPPORTED_EFFECT``; a transition naming no picture placement is
  ``UNRESOLVED`` at the resolution stage.
- **Envelopes elsewhere.**  A ``teimlein.compose`` envelope on a
  track, a track gap or a body clip has no catalogued fields: any
  field in it is ``INVALID_SCHEMA``.
- **Requested frames.**  A frame outside ``[0, film duration)`` is
  ``INVALID_TIME``, never an empty plan.
- **Nesting.**  One definition level (Section 6.4).  A use inside a
  body is reported as ``NESTING_TOO_DEEP`` and a reference cycle as
  ``REFERENCE_CYCLE`` before any evaluation.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from fractions import Fraction

from open_timeline.clock import boundary
from open_timeline.identity import Effect, reference_diagnostics
from open_timeline.inspect import InspectionError, _Context, _diagnostic

__all__ = ["NAMESPACE", "compose", "main"]

NAMESPACE = "teimlein.compose"
_EFFECT_KINDS = ("color-grade",)
_TRANSITION_KINDS = ("dissolve",)
_PROFILE_EFFECT_KINDS = ("gain",)
_SCOPES = ("track", "placement", "composition")
_INT_STRING = re.compile(r"-?(0|[1-9][0-9]*)")
_DEN_STRING = re.compile(r"[1-9][0-9]*")
_ZERO = {"num": "0", "den": "1", "unit": "frames"}


class ComposeError(InspectionError):
    """A composition refusal carrying one Section 11 diagnostic."""


def _fail(stage, code, path, expected, actual, remedy, paths=None):
    raise ComposeError(_diagnostic(stage, code, path, expected, actual,
                                   remedy, paths))


def _check(condition, stage, code, path, expected, actual, remedy,
           paths=None):
    if not condition:
        _fail(stage, code, path, expected, actual, remedy, paths)


def _wire(value, path, unit):
    """Section 3.1 wire rational in ``unit``, as an exact rational."""
    ok = (isinstance(value, dict) and set(value) == {"num", "den", "unit"}
          and isinstance(value["num"], str)
          and _INT_STRING.fullmatch(value["num"])
          and isinstance(value["den"], str)
          and _DEN_STRING.fullmatch(value["den"]))
    _check(ok, "structure", "INVALID_SCHEMA", path,
           "a wire rational", value, "supply {num, den, unit}")
    _check(value["unit"] == unit, "structure", "INVALID_SCHEMA",
           f"{path}/unit", f"unit {unit}", value["unit"],
           f"write the value in {unit}")
    return Fraction(int(value["num"]), int(value["den"]))


def _wire_of(value, unit):
    """Diagnostic form of an exact rational (Section 11.1)."""
    return {"num": str(value.numerator), "den": str(value.denominator),
            "unit": unit}


def _fields(obj, path, required, optional=()):
    _check(isinstance(obj, dict), "structure", "INVALID_SCHEMA", path,
           "an object", obj, "supply an object")
    keys = set(obj)
    required, optional = set(required), set(optional)
    _check(required <= keys and keys <= required | optional,
           "structure", "INVALID_SCHEMA", path,
           "fields " + ", ".join(sorted(required | optional)),
           sorted(keys), "keep exactly the catalogued fields")


def _components(value, path, unit, vector):
    """One wire rational, or a two-component vector of them."""
    if not vector:
        return _wire(value, path, unit)
    _check(isinstance(value, list) and len(value) == 2, "structure",
           "INVALID_SCHEMA", path, "a two-component vector", value,
           "supply [x, y]")
    return tuple(_wire(c, f"{path}[{i}]", unit)
                 for i, c in enumerate(value))


def _bounded(value, path, unit, vector, bounds):
    item = _components(value, path, unit, vector)
    if bounds is not None:
        _check(bounds[0] <= item <= bounds[1], "structure", "INVALID_SCHEMA",
               path, f"a value in [{bounds[0]}, {bounds[1]}]", value,
               "keep the value within its range")
    return item


def _anim(value, path, unit, vector=False, bounds=None):
    """A wire constant or curve as :class:`_Anim` keys."""
    if isinstance(value, dict) and "keys" in value:
        _fields(value, path, ("keys",))
        _check(isinstance(value["keys"], list) and value["keys"],
               "structure", "INVALID_SCHEMA", f"{path}/keys",
               "at least one keyframe", value["keys"],
               "supply at least one keyframe")
        keys = []
        for i, key in enumerate(value["keys"]):
            kpath = f"{path}/keys[{i}]"
            _fields(key, kpath, ("frame", "value"))
            frame = _wire(key["frame"], f"{kpath}/frame", "frames")
            _check(frame.denominator == 1 and frame >= 0, "structure",
                   "INVALID_SCHEMA", f"{kpath}/frame",
                   "a nonnegative whole-frame key", key["frame"],
                   "key each frame with a whole number of frames")
            keys.append((frame, _bounded(key["value"], f"{kpath}/value",
                                         unit, vector, bounds)))
        keys.sort()
        _check(len({frame for frame, _v in keys}) == len(keys), "structure",
               "INVALID_SCHEMA", path, "distinct frame keys",
               [str(frame) for frame, _v in keys],
               "keep one value per frame key")
        return _Anim(tuple(keys), vector)
    return _Anim(((Fraction(0), _bounded(value, path, unit, vector, bounds)),),
                 vector)


def _sample(keys, t):
    """Linear interpolation with holds outside the keyed range."""
    (t0, v0), (t1, v1) = keys[0], keys[-1]
    for (a, va), (b, vb) in zip(keys, keys[1:]):
        if a <= t <= b:
            t0, v0, t1, v1 = a, va, b, vb
            break
    if t <= t0:
        return v0
    if t >= t1:
        return v1
    mix = (t - t0) / (t1 - t0)
    if isinstance(v0, tuple):
        return tuple(a + (b - a) * mix for a, b in zip(v0, v1))
    return v0 + (v1 - v0) * mix


class _Anim:
    """A constant or curve value evaluated at an exact local time."""

    def __init__(self, keys, vector):
        self.keys = keys
        self.vector = vector

    def at(self, t):
        value = _sample(self.keys, t)
        if self.vector:
            return [str(c) for c in value]
        return str(value)


_DEFAULT_STYLE = {
    "opacity": _anim({"num": "1", "den": "1", "unit": "linear"},
                     "opacity", "linear", bounds=(0, 1)),
    "position": _anim([_ZERO, _ZERO], "position", "frames", vector=True)}


class _Composer:
    """Parsed context plus the validated compose envelope."""

    def __init__(self, source):
        self.ctx = _Context(source)
        self.film_id = self.ctx.document.film.id
        self.frame_count = boundary(self.ctx.clock.native(
            self.ctx.raw["film"]["duration"], "picture"))
        self._bodies = {}
        self._validate()

    # -- validation -----------------------------------------------------

    def _validate(self):
        for diag in reference_diagnostics(self.ctx.document):
            raise ComposeError(diag.to_dict())
        self.ctx.layouts()
        film_ext = self.ctx.document.film.extensions
        self.spec = film_ext.get(NAMESPACE, {}) \
            if isinstance(film_ext, dict) else {}
        _fields(self.spec, f"film/extensions/{NAMESPACE}", (), ("effects", "transitions"))
        base = f"film/extensions/{NAMESPACE}"
        self.effects = tuple(self._effect(e, i, f"{base}/effects[{i}]")
                             for i, e in enumerate(self.spec.get("effects", [])))
        self.item_style = {}
        for placement in self.ctx.index.placements:
            style = self._style(placement)
            if style is not None:
                self.item_style[placement.path] = style
        owners = self._owners()
        for item, path in owners:
            ext = item.get("extensions")
            # Use envelopes are catalogued by _style; the rest carry no fields.
            if item["kind"] != "use" and isinstance(ext, dict) and NAMESPACE in ext:
                _fields(ext[NAMESPACE], f"{path}/extensions/{NAMESPACE}", ())
        for ti, track in enumerate(self.ctx.raw["film"]["tracks"]):
            ext = track.get("extensions")
            if isinstance(ext, dict) and NAMESPACE in ext:
                _fields(ext[NAMESPACE],
                        f"film/tracks[{ti}]/extensions/{NAMESPACE}", ())
        self.transitions = tuple(self._transition(t, i, f"{base}/transitions[{i}]")
                                 for i, t in enumerate(self.spec.get("transitions", [])))
        for label, records in (("effect", self.effects), ("transition", self.transitions)):
            seen = {}
            for record in records:
                _check(record["id"] not in seen, "identity", "DUPLICATE_ID",
                       record["path"], "a unique id within the film", record["id"],
                       "rename or remove the duplicate")
                seen[record["id"]] = True
        for later_i, later in enumerate(self.transitions):
            for earlier in self.transitions[:later_i]:
                if earlier["track_index"] == later["track_index"] \
                        and later["region"][0] < earlier["region"][1] \
                        and earlier["region"][0] < later["region"][1]:
                    _fail("structure", "INVALID_SCHEMA", later["path"],
                          "non-overlapping transitions on one track",
                          {"track": later["track_id"],
                           "transitions": [earlier["id"], later["id"]],
                           "regions": [[earlier["region"][0], earlier["region"][1]],
                                       [later["region"][0], later["region"][1]]]},
                          "shorten the handles or keep one transition per cut",
                          paths=[earlier["path"], later["path"]])
        for item, path in owners:
            for k, effect in enumerate(item.get("effects", ())):
                _check(effect["kind"] in _PROFILE_EFFECT_KINDS, "capability",
                       "UNSUPPORTED_EFFECT", f"{path}/effects[{k}]/kind",
                       "one of " + ", ".join(_PROFILE_EFFECT_KINDS),
                       effect["kind"],
                       "remove the effect or use a conforming renderer claim without it")
        for record in self.transitions:
            self._handle_media(record)

    def _owners(self):
        """``(item, path)`` for every track item and body clip in document order."""
        owners = [(item, f"film/tracks[{ti}]/items[{ij}]")
                  for ti, track in enumerate(self.ctx.raw["film"]["tracks"])
                  for ij, item in enumerate(track["items"])]
        return owners + [
            (item, f"definitions[{di}]/body/items[{ij}]")
            for di, defn in enumerate(self.ctx.raw["definitions"])
            for ij, item in enumerate(defn["body"]["items"])]

    def _style(self, placement):
        ext = placement.use.extensions
        if not isinstance(ext, dict) or NAMESPACE not in ext:
            return None
        path = f"film/tracks[{placement.track_index}]/items[{placement.item_index}]/extensions/{NAMESPACE}"
        spec = ext[NAMESPACE]
        _fields(spec, path, (), ("opacity", "transform"))
        style = dict(_DEFAULT_STYLE)
        if "opacity" in spec:
            style["opacity"] = _anim(spec["opacity"], f"{path}/opacity", "linear",
                                     bounds=(0, 1))
        if "transform" in spec:
            _fields(spec["transform"], f"{path}/transform", ("position",))
            style["position"] = _anim(spec["transform"]["position"],
                                      f"{path}/transform/position", "frames",
                                      vector=True)
        return style

    def _effect(self, obj, i, path):
        _fields(obj, path, ("id", "kind", "family", "target", "range", "value", "enabled"))
        target = obj["target"]
        _fields(target, f"{path}/target", ("scope", "id"))
        _check(target["scope"] in _SCOPES, "structure", "INVALID_SCHEMA",
               f"{path}/target/scope", "track, placement or composition",
               target["scope"], "name a catalogued target scope")
        family = obj["family"]
        _check(family in ("picture", "audio"), "structure", "INVALID_SCHEMA",
               f"{path}/family", "picture or audio", family, "name a family")
        if target["scope"] == "track":
            track = next((t for t in self.ctx.document.film.tracks
                          if t.id == target["id"]), None)
            _check(track is not None, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", "an existing track id", target["id"],
                   "target an existing track")
            _check(track.family == family, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", f"a {family} track", target["id"],
                   "target a track of the effect's family")
        elif target["scope"] == "placement":
            placement = (self.ctx.index.placement(target["id"])
                         if isinstance(target["id"], str) else None)
            _check(placement is not None, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", "an existing placement path", target["id"],
                   "target an existing placement")
            _check(placement.track_family == family, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", f"a {family} placement", target["id"],
                   "target a placement of the effect's family")
        else:
            _check(target["id"] is None, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", "null for the whole composition", target["id"],
                   "set id to null for scope composition")
        _check(type(obj["enabled"]) is bool, "structure", "INVALID_SCHEMA",
               f"{path}/enabled", "a boolean", obj["enabled"], "supply true or false")
        span = obj["range"]
        _fields(span, f"{path}/range", ("start", "duration"))
        start = _wire(span["start"], f"{path}/range/start", "frames")
        duration = _wire(span["duration"], f"{path}/range/duration", "frames")
        _check(0 <= start <= self.frame_count and duration > 0
               and start + duration <= self.frame_count, "time", "INVALID_TIME",
               f"{path}/range", "a range inside the film",
               [_wire_of(start, "frames"), _wire_of(duration, "frames")],
               "keep the effect range within [0, film duration)")
        _check(obj["kind"] in _EFFECT_KINDS, "capability", "UNSUPPORTED_EFFECT",
               f"{path}/kind", "one of " + ", ".join(_EFFECT_KINDS), obj["kind"],
               "remove the effect or use an admitted kind")
        value = _anim(obj["value"], f"{path}/value", "linear")
        return {"id": obj["id"], "kind": obj["kind"], "family": family,
                "scope": target["scope"], "target": target["id"],
                "start": start, "end": start + duration, "value": value,
                "enabled": obj["enabled"], "path": path}

    def _transition(self, obj, i, path):
        _fields(obj, path, ("id", "kind", "from", "to", "handles"))
        for side in ("from", "to"):
            _check(isinstance(obj[side], str)
                   and self.ctx.index.placement(obj[side]) is not None
                   and self.ctx.index.placement(obj[side]).track_family == "picture",
                   "resolution", "UNRESOLVED", f"{path}/{side}",
                   "an existing picture placement path", obj[side],
                   "retarget to an existing picture placement")
        _fields(obj["handles"], f"{path}/handles", ("from", "to"))
        handles = {side: _wire(obj["handles"][side], f"{path}/handles/{side}", "frames")
                   for side in ("from", "to")}
        for side, handle in handles.items():
            _check(handle.denominator == 1 and handle > 0, "time", "INVALID_TIME",
                   f"{path}/handles/{side}", "a positive whole number of frames",
                   _wire_of(handle, "frames"),
                   "declare a positive whole-frame handle for each input")
        _check(obj["kind"] in _TRANSITION_KINDS, "capability", "UNSUPPORTED_EFFECT",
               f"{path}/kind", "one of " + ", ".join(_TRANSITION_KINDS), obj["kind"],
               "remove the transition or use an admitted kind")
        out = self.ctx.index.placement(obj["from"])
        into = self.ctx.index.placement(obj["to"])
        source = self.ctx.layouts()[out.track_index][out.item_index]
        target = self.ctx.layouts()[into.track_index][into.item_index]
        _check(out.track_index == into.track_index
               and source.parent.end == target.parent.start, "structure",
               "INVALID_SCHEMA", path, "adjacent placements on one track",
               [obj["from"], obj["to"]],
               "join the outgoing placement to the one that follows it")
        cut = boundary(source.parent.end)
        region = (cut - int(handles["to"]), cut + int(handles["from"]))
        return {"id": obj["id"], "kind": obj["kind"], "from": obj["from"],
                "to": obj["to"], "cut": cut, "region": region, "path": path,
                "track_index": out.track_index, "track_id": out.track_id}

    def _handle_media(self, record):
        """Explicit handles are source media: each side must reach them."""
        layouts = self.ctx.layouts()
        for placement in (self.ctx.index.placement(record["from"]),
                          self.ctx.index.placement(record["to"])):
            laid = layouts[placement.track_index][placement.item_index]
            side = "from" if placement.path == record["from"] else "to"
            for frame in range(*record["region"]):
                local, index, clip = self._map(placement, laid, Fraction(frame),
                                               output_only=False)
                _check(index is not None, "resolution", "RANGE_EXCEEDS_MEMBER",
                       f"{record['path']}/handles",
                       "source media under the whole handle region",
                       {"frame": frame, "side": side, "local": str(local),
                        "clip": clip},
                       "shorten the handle or extend the source")

    # -- time -----------------------------------------------------------

    def _body(self, placement):
        who = self.ctx.resolution(placement)
        key = (who.definition, who.revision)
        if key not in self._bodies:
            _, defn = self.ctx.raw_definition(*key)
            member = next(m for m in defn["members"] if m["id"] == who.member)
            extent = self.ctx.clock.native(member.get("frames") or member.get("samples"),
                                           placement.track_family)
            self._bodies[key] = (self.ctx.clock.body(defn["body"], placement.track_family), extent)
        return self._bodies[key]

    def _map(self, placement, laid, position, output_only=True):
        """``(local time, source index or None, clip id or None)`` at a native position."""
        local = laid.map_position(position)
        clips, extent = self._body(placement)
        for clip in clips:
            if clip.kind == "clip" and clip.parent.start <= local < clip.parent.end:
                if output_only and clip.status != "output":
                    break
                source = clip.map_position(local)
                index = boundary(source) if source < extent else None
                return local, index, clip.item_id
        return local, None, None

    # -- evaluation -----------------------------------------------------

    def _entry(self, placement, laid, position, weight=None,
               transition_id=None):
        entry = {"placement": placement.path, "track_id": placement.track_id,
                 "family": placement.track_family}
        who = self.ctx.resolution(placement)
        if who.status != "resolved":
            return dict(entry, status="unresolved", code=who.code)
        local, index, clip = self._map(placement, laid, position)
        entry.update(definition=who.definition, revision=who.revision,
                     member=who.member, status="output",
                     local=str(local), clip_id=clip, source_index=index)
        if transition_id is not None:
            # A dissolve input inside the transition region.  It may
            # sit outside its own half-open placement window (handle
            # media), so label it and state the handle-local time and
            # the window fact explicitly instead of presenting it as
            # an ordinary contributor.
            entry.update(role="transition_contributor",
                         transition_id=transition_id,
                         handle_local=str(local),
                         in_placement_window=bool(
                             laid.parent.start <= position
                             < laid.parent.end))
        if placement.track_family == "picture":
            style = self.item_style.get(placement.path, _DEFAULT_STYLE)
            entry["opacity"] = style["opacity"].at(local)
            entry["position"] = style["position"].at(local)
            if weight is not None:
                entry["weight"] = str(weight)
        else:
            gain = Fraction(1)
            for effect in placement.use.effects:
                if isinstance(effect, Effect) and effect.kind == "gain" and effect.enabled:
                    gain *= effect.value.value
            entry["gain"] = str(gain)
        return entry

    def _frame(self, frame):
        position = Fraction(frame)
        layers, audio = [], []
        transitions = [t for t in self.transitions if t["region"][0] <= frame < t["region"][1]]
        picture = [ti for ti, t in enumerate(self.ctx.document.film.tracks)
                   if t.family == "picture"]
        # Film order: later picture tracks draw above earlier ones.
        for ti in picture:
            yielded = False
            for tr in transitions:
                into = self.ctx.index.placement(tr["to"])
                if into.track_index != ti:
                    continue
                yielded = True
                span = tr["region"][1] - tr["region"][0]
                mix = Fraction(frame - tr["region"][0], span)
                for side, weight in (("from", 1 - mix), ("to", mix)):
                    placement = self.ctx.index.placement(tr[side])
                    laid = self.ctx.layouts()[ti][placement.item_index]
                    if laid.status == "output":
                        layers.append(self._entry(
                            placement, laid, position, weight,
                            transition_id=tr["id"]))
            if yielded:
                continue
            for laid in self.ctx.layouts()[ti]:
                if laid.kind == "use" and laid.parent.start <= position < laid.parent.end \
                        and laid.status == "output":
                    placement = self.ctx.index.placement(
                        f"{self.film_id}/{self.ctx.document.film.tracks[ti].id}/{laid.item_id}")
                    layers.append(self._entry(placement, laid, position))
        sample_rate = self.ctx.clock.sample_rate
        for ti, track in enumerate(self.ctx.document.film.tracks):
            if track.family != "audio":
                continue
            position = boundary(Fraction(frame) * Fraction(sample_rate) / self.ctx.clock.fps)
            for laid in self.ctx.layouts()[ti]:
                if laid.kind == "use" and laid.parent.start <= position < laid.parent.end \
                        and laid.status == "output":
                    placement = self.ctx.index.placement(f"{self.film_id}/{track.id}/{laid.item_id}")
                    audio.append(self._entry(placement, laid, position))
        effects = []
        for effect in self.effects:
            if effect["enabled"] and effect["start"] <= frame < effect["end"]:
                local = Fraction(frame) - effect["start"]
                effects.append({"id": effect["id"], "kind": effect["kind"],
                                "family": effect["family"],
                                "target": {"scope": effect["scope"], "id": effect["target"]},
                                "local": str(local),
                                "value": effect["value"].at(local),
                                "layers": self._targets(effect, layers, audio)})
        return {"frame": frame, "layers": layers, "transitions": [
            {"id": t["id"], "kind": t["kind"]} for t in transitions],
            "effects": effects, "audio": audio}

    def _targets(self, effect, layers, audio):
        entries = layers if effect["family"] == "picture" else audio
        if effect["scope"] == "composition":
            return [e["placement"] for e in entries]
        if effect["scope"] == "placement":
            return [e["placement"] for e in entries if e["placement"] == effect["target"]]
        return [e["placement"] for e in entries if e["track_id"] == effect["target"]]

    def plan(self, frames):
        for frame in frames:
            _check(0 <= frame < self.frame_count, "time", "INVALID_TIME",
                   "frames", f"a film frame in [0, {self.frame_count})",
                   {"frame": frame}, "request frames inside the film")
        picture = [t for t in self.ctx.document.film.tracks if t.family == "picture"]
        placements = []
        for placement in self.ctx.index.placements:
            laid = self.ctx.layouts()[placement.track_index][placement.item_index]
            who = self.ctx.resolution(placement)
            to_frames = Fraction(1)
            if placement.track_family == "audio":
                to_frames = self.ctx.clock.fps / self.ctx.clock.sample_rate
            entry = {"placement": placement.path, "track_id": placement.track_id,
                     "family": placement.track_family,
                     "first_frame": boundary(laid.parent.start * to_frames),
                     "last_frame": boundary(laid.parent.end * to_frames) - 1}
            if who.status != "resolved":
                entry.update(status="unresolved", code=who.code)
            elif laid.status != "output":
                entry.update(status=laid.status)
            else:
                first = self._map(placement, laid, Fraction(entry["first_frame"]) / to_frames)
                last = self._map(placement, laid, Fraction(entry["last_frame"]) / to_frames)
                entry.update(status="output", local_at_first=str(first[0]),
                             local_at_last=str(last[0]),
                             source_at_first=first[1], source_at_last=last[1])
            placements.append(entry)
        return {
            "film_id": self.film_id, "frame_count": self.frame_count,
            "layer_order": [{"stack": n, "track_id": t.id}
                            for n, t in enumerate(picture)],
            "audio_tracks": [t.id for t in self.ctx.document.film.tracks if t.family == "audio"],
            "placements": placements,
            "effects": [{"id": e["id"], "kind": e["kind"], "family": e["family"],
                         "target": {"scope": e["scope"], "id": e["target"]},
                         "range": {"start": str(e["start"]), "end": str(e["end"])},
                         "enabled": e["enabled"]} for e in self.effects],
            "transitions": [{"id": t["id"], "kind": t["kind"], "from": t["from"],
                             "to": t["to"], "cut": t["cut"],
                             "region": {"start": t["region"][0], "end": t["region"][1]}}
                            for t in self.transitions],
            "frames": {str(f): self._frame(f) for f in frames},
        }


def compose(source, frames=()):
    """Evaluate ``source`` (a decoded mapping or a ``.json`` path).

    ``frames`` is an iterable of whole film frames; each gets one
    plan.  A document fault raises :class:`ComposeError` with one
    Section 11 diagnostic and evaluates nothing.
    """
    frames = tuple(frames)
    for frame in frames:
        _check(type(frame) is int, "structure", "INVALID_SCHEMA", "frames",
               "whole film frames", frame, "request integer film frames")
    return _Composer(source).plan(frames)


def _human(plan):
    lines = [f"{plan['film_id']} frames={plan['frame_count']} layers(bottom→top)="
             + ",".join(layer["track_id"] for layer in plan["layer_order"])]
    for effect in plan["effects"]:
        lines.append(f"effect {effect['id']} {effect['kind']} target="
                     f"{effect['target']['scope']}:{effect['target']['id']} "
                     f"range={effect['range']['start']}..{effect['range']['end']} "
                     f"enabled={effect['enabled']}")
    for tr in plan["transitions"]:
        lines.append(f"transition {tr['id']} {tr['kind']} {tr['from']} -> {tr['to']} "
                     f"cut={tr['cut']} region={tr['region']['start']}..{tr['region']['end']}")
    for frame, entry in plan["frames"].items():
        lines.append(f"frame {frame}")
        for layer in entry["layers"]:
            lines.append(f"  {layer['track_id']}/{layer['placement'].split('/')[-1]} "
                         f"local={layer.get('local')} source={layer.get('source_index')} "
                         f"opacity={layer.get('opacity')} weight={layer.get('weight', '-')} "
                         f"role={layer.get('role', 'contributor')} "
                         f"handle_local={layer.get('handle_local', '-')}")
        for effect in entry["effects"]:
            lines.append(f"  effect {effect['id']} value={effect['value']} on "
                         + ",".join(effect["layers"]))
    return lines


def main(argv=None):
    """CLI entry point; returns 0 on success and 2 on a diagnostic."""
    parser = argparse.ArgumentParser(
        prog="python -m open_timeline.compose",
        description="Evaluate layer order, local time and scoped effects "
                    "of one editable-view document.")
    parser.add_argument("path")
    parser.add_argument("--at", type=int, action="append", default=[],
                        help="film frame to evaluate (repeatable)")
    parser.add_argument("--json", action="store_true",
                        help="emit one machine-readable plan")
    args = parser.parse_args(argv)
    try:
        plan = compose(args.path, args.at)
    except InspectionError as exc:
        if args.json:
            print(json.dumps(exc.diagnostic, ensure_ascii=False))
        else:
            print(f"{exc.code} {exc.diagnostic['path']}: {exc.diagnostic['remedy']}",
                  file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print("\n".join(_human(plan)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
