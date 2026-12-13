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

- **Layer order.**  Picture tracks stack in reverse film order: the
  first track in ``film.tracks`` is the topmost layer and the last
  picture track is the bottom.  Plans list layers bottom to top.
  Audio tracks mix independently of picture order.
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
- **Opacity and transform.**  ``opacity`` is a scalar or curve and
  defaults to 1; ``transform.position`` is a two-component vector or
  curve in frame units and defaults to ``[0, 0]``.  Evaluation reports
  them; it does not draw pixels.
- **Scoped effects.**  A film-level effect has a target: one track,
  one placement path, or the whole composition.  Its curve is keyed
  in film time from the effect start, so it continues across cuts.
  ``color-grade`` is the one admitted kind; any other kind, disabled
  or not, is ``UNSUPPORTED_EFFECT``.  Disabled effects are preserved
  and never listed.
- **Transitions.**  A ``dissolve`` joins two adjacent placements on one
  track.  ``handles.from`` and ``handles.to`` are the source media the
  outgoing and incoming sides offer beyond their own placement, in
  film frames; the region is ``[cut - handles.to, cut + handles.from)``.
  Both inputs contribute
  in the region with linear weights and the ordinary layers of that
  track yield to them.  A missing handle is ``INVALID_SCHEMA``; a
  handle that runs past the body or member is
  ``RANGE_EXCEEDS_MEMBER``; an unknown transition kind is
  ``UNSUPPORTED_EFFECT``; a transition naming no placement is
  ``MISSING_MEDIA``.
- **Nesting.**  One definition level (Section 6.4).  A use inside a
  body is reported as ``NESTING_TOO_DEEP`` before any evaluation.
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
_SCOPES = ("track", "placement", "composition")
_KEY = re.compile(r"0|[1-9][0-9]*")
_INT_STRING = re.compile(r"-?(0|[1-9][0-9]*)")


class ComposeError(InspectionError):
    """A composition refusal carrying one Section 11 diagnostic."""


def _fail(stage, code, path, expected, actual, remedy):
    raise ComposeError(_diagnostic(stage, code, path, expected, actual,
                                   remedy))


def _check(condition, stage, code, path, expected, actual, remedy):
    if not condition:
        _fail(stage, code, path, expected, actual, remedy)


def _number(value, path):
    """Exact rational from a JSON integer or ``n`` / ``n/d`` string."""
    if type(value) is int:
        return Fraction(value)
    if isinstance(value, str) and re.fullmatch(r"-?(0|[1-9][0-9]*)(/[1-9][0-9]*)?", value):
        return Fraction(value)
    _fail("structure", "INVALID_SCHEMA", path,
          "an integer or rational string", value,
          "write an exact integer or n/d value")


def _wire(value, path):
    """Section 3.1 wire rational in whole frames."""
    ok = (isinstance(value, dict) and set(value) == {"num", "den", "unit"}
          and value["unit"] == "frames")
    if ok:
        num, den = value["num"], value["den"]
        ok = (isinstance(num, str) and _INT_STRING.fullmatch(num)
              and isinstance(den, str) and re.fullmatch(r"[1-9][0-9]*", den))
    _check(ok, "structure", "INVALID_SCHEMA", path,
           "a wire rational in frames", value, "supply {num, den, unit: frames}")
    return _number(f"{value['num']}/{value['den']}", path)


def _fields(obj, path, required, optional=()):
    _check(isinstance(obj, dict), "structure", "INVALID_SCHEMA", path,
           "an object", obj, "supply an object")
    keys = set(obj)
    required, optional = set(required), set(optional)
    _check(required <= keys and keys <= required | optional,
           "structure", "INVALID_SCHEMA", path,
           "fields " + ", ".join(sorted(required | optional)),
           sorted(keys), "keep exactly the catalogued fields")


def _curve_keys(value, path):
    """A curve object: whole-frame local keys, uniform scalar or vector values."""
    _check(isinstance(value, dict) and value, "structure", "INVALID_SCHEMA",
           path, "an object with frame keys", value,
           "supply at least one keyframe keyed by local frame")
    shape = None
    keys = []
    for key, item in value.items():
        kpath = f"{path}/{key}"
        _check(isinstance(key, str) and _KEY.fullmatch(key), "structure",
               "INVALID_SCHEMA", kpath, "a nonnegative whole-frame key", key,
               "key each frame with a nonnegative integer")
        if isinstance(item, list):
            _check(len(item) == 2, "structure", "INVALID_SCHEMA", kpath,
                   "a two-component vector", item, "supply [x, y]")
            item = tuple(_number(c, f"{kpath}[{i}]") for i, c in enumerate(item))
        else:
            item = _number(item, kpath)
        _check(shape in (None, type(item)), "structure", "INVALID_SCHEMA",
               path, "one value shape throughout the curve", key,
               "use all scalars or all two-component vectors")
        shape = type(item)
        keys.append((int(key), item))
    keys.sort()
    times = [t for t, _v in keys]
    _check(len(set(times)) == len(times), "structure", "INVALID_SCHEMA",
           path, "distinct frame keys", sorted(times),
           "keep one value per frame key")
    return tuple(keys)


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

    def __init__(self, value, path):
        if isinstance(value, dict):
            self.keys = _curve_keys(value, path)
        else:
            if isinstance(value, list):
                _check(len(value) == 2, "structure", "INVALID_SCHEMA", path,
                       "a two-component vector", value, "supply [x, y]")
                value = tuple(_number(c, f"{path}[{i}]") for i, c in enumerate(value))
            else:
                value = _number(value, path)
            self.keys = ((0, value),)
        self.vector = isinstance(self.keys[0][1], tuple)

    def at(self, t):
        value = _sample(self.keys, t)
        if self.vector:
            return [str(c) for c in value]
        return str(value)




_DEFAULT_STYLE = {"opacity": _Anim(1, "opacity"), "position": _Anim([0, 0], "position")}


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
        self.transitions = tuple(self._transition(t, i, f"{base}/transitions[{i}]")
                                 for i, t in enumerate(self.spec.get("transitions", [])))
        for label, records in (("effect", self.effects), ("transition", self.transitions)):
            seen = {}
            for record in records:
                _check(record["id"] not in seen, "identity", "DUPLICATE_ID",
                       record["path"], "a unique id within the film", record["id"],
                       "rename or remove the duplicate")
                seen[record["id"]] = True
        self.item_style = {}
        for placement in self.ctx.index.placements:
            style = self._style(placement)
            if style is not None:
                self.item_style[placement.path] = style

    def _style(self, placement):
        ext = placement.use.extensions
        if not isinstance(ext, dict) or NAMESPACE not in ext:
            return None
        path = f"film/tracks[{placement.track_index}]/items[{placement.item_index}]/extensions/{NAMESPACE}"
        spec = ext[NAMESPACE]
        _fields(spec, path, (), ("opacity", "transform"))
        style = {"opacity": _Anim(1, path),
                 "position": _Anim([0, 0], path)}
        if "opacity" in spec:
            style["opacity"] = _Anim(spec["opacity"], f"{path}/opacity")
            _check(not style["opacity"].vector, "structure", "INVALID_SCHEMA",
                   f"{path}/opacity", "a scalar opacity", spec["opacity"],
                   "supply a scalar or scalar curve")
        if "transform" in spec:
            _fields(spec["transform"], f"{path}/transform", ("position",))
            style["position"] = _Anim(spec["transform"]["position"], f"{path}/transform/position")
            _check(style["position"].vector, "structure", "INVALID_SCHEMA",
                   f"{path}/transform/position", "a two-component position",
                   spec["transform"]["position"], "supply [x, y] or a vector curve")
        return style

    def _effect(self, obj, i, path):
        _fields(obj, path, ("id", "kind", "family", "target", "range", "value", "enabled"))
        target = obj["target"]
        _fields(target, f"{path}/target", ("scope", "id"))
        _check(target["scope"] in _SCOPES, "structure", "INVALID_SCHEMA",
               f"{path}/target/scope", "track, placement or composition",
               target["scope"], "name a catalogued target scope")
        if target["scope"] == "track":
            _check(any(t.id == target["id"] for t in self.ctx.document.film.tracks),
                   "structure", "INVALID_SCHEMA", f"{path}/target/id",
                   "an existing track id", target["id"], "target an existing track")
        elif target["scope"] == "placement":
            _check(isinstance(target["id"], str)
                   and self.ctx.index.placement(target["id"]) is not None,
                   "structure", "INVALID_SCHEMA", f"{path}/target/id",
                   "an existing placement path", target["id"], "target an existing placement")
        else:
            _check(target["id"] is None, "structure", "INVALID_SCHEMA",
                   f"{path}/target/id", "null for the whole composition", target["id"],
                   "set id to null for scope composition")
        family = obj["family"]
        _check(family in ("picture", "audio"), "structure", "INVALID_SCHEMA",
               f"{path}/family", "picture or audio", family, "name a family")
        _check(type(obj["enabled"]) is bool, "structure", "INVALID_SCHEMA",
               f"{path}/enabled", "a boolean", obj["enabled"], "supply true or false")
        span = obj["range"]
        _fields(span, f"{path}/range", ("start", "duration"))
        start = _number(span["start"], f"{path}/range/start")
        duration = _number(span["duration"], f"{path}/range/duration")
        _check(0 <= start <= self.frame_count and duration > 0
               and start + duration <= self.frame_count, "time", "INVALID_TIME",
               f"{path}/range", "a range inside the film", [str(start), str(duration)],
               "keep the effect range within [0, film duration)")
        _check(obj["kind"] in _EFFECT_KINDS, "capability", "UNSUPPORTED_EFFECT",
               f"{path}/kind", "one of " + ", ".join(_EFFECT_KINDS), obj["kind"],
               "remove the effect or use an admitted kind")
        value = _Anim(obj["value"], f"{path}/value")
        _check(not value.vector, "structure", "INVALID_SCHEMA", f"{path}/value",
               "a scalar or scalar curve", obj["value"], "supply a scalar value curve")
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
                   "resolution", "MISSING_MEDIA", f"{path}/{side}",
                   "an existing picture placement path", obj[side],
                   "retarget to an existing picture placement")
        _fields(obj["handles"], f"{path}/handles", ("from", "to"))
        _check(obj["kind"] in _TRANSITION_KINDS, "capability", "UNSUPPORTED_EFFECT",
               f"{path}/kind", "one of " + ", ".join(_TRANSITION_KINDS), obj["kind"],
               "remove the transition or use an admitted kind")
        out = self.ctx.index.placement(obj["from"])
        into = self.ctx.index.placement(obj["to"])
        handles = {side: _wire(obj["handles"][side], f"{path}/handles/{side}")
                   for side in ("from", "to")}
        _check(handles["from"] > 0 and handles["to"] > 0, "time", "INVALID_TIME",
               f"{path}/handles", "positive handles", [str(h) for h in handles.values()],
               "declare a positive handle for each input")
        source = self.ctx.layouts()[out.track_index][out.item_index]
        target = self.ctx.layouts()[into.track_index][into.item_index]
        _check(out.track_index == into.track_index
               and source.parent.end == target.parent.start, "structure",
               "INVALID_SCHEMA", path, "adjacent placements on one track",
               [obj["from"], obj["to"]],
               "join the outgoing placement to the one that follows it")
        cut = boundary(source.parent.end)
        region = (cut - boundary(handles["to"]), cut + boundary(handles["from"]))
        # Explicit handles are source media: each side must reach them.
        for frame in range(*region):
            for placement, laid in ((out, source), (into, target)):
                local, index, clip = self._map(placement, laid, frame)
                _check(index is not None, "resolution", "RANGE_EXCEEDS_MEMBER",
                       f"{path}/handles", "source media under the whole handle region",
                       {"frame": frame, "side": "from" if laid is source else "to",
                        "local": str(local), "clip": clip},
                       "shorten the handle or extend the source")
        return {"id": obj["id"], "kind": obj["kind"], "from": obj["from"],
                "to": obj["to"], "cut": cut, "region": region, "path": path}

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

    def _map(self, placement, laid, position):
        """``(local time, source index or None, clip id or None)`` at a native position."""
        local = laid.map_position(position)
        clips, extent = self._body(placement)
        for clip in clips:
            if clip.kind == "clip" and clip.parent.start <= local < clip.parent.end:
                source = clip.map_position(local)
                index = boundary(source) if source < extent else None
                return local, index, clip.item_id
        return local, None, None

    # -- evaluation -----------------------------------------------------

    def _entry(self, placement, laid, position, weight=None):
        entry = {"placement": placement.path, "track_id": placement.track_id,
                 "family": placement.track_family}
        who = self.ctx.resolution(placement)
        if who.status != "resolved":
            return dict(entry, status="unresolved", code=who.code)
        local, index, clip = self._map(placement, laid, position)
        entry.update(definition=who.definition, revision=who.revision,
                     member=who.member, status="output",
                     local=str(local), clip_id=clip, source_index=index)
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
        for ti in reversed(picture):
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
                    layers.append(self._entry(placement, laid, position, weight))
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
            if who.status == "resolved" and laid.status == "output":
                first = self._map(placement, laid, Fraction(entry["first_frame"]) / to_frames)
                last = self._map(placement, laid, Fraction(entry["last_frame"]) / to_frames)
                entry.update(status="output", local_at_first=str(first[0]),
                             local_at_last=str(last[0]),
                             source_at_first=first[1], source_at_last=last[1])
            else:
                entry.update(status="unresolved", code=who.code or "UNRESOLVED")
            placements.append(entry)
        return {
            "film_id": self.film_id, "frame_count": self.frame_count,
            "layer_order": [{"stack": n, "track_id": t.id}
                            for n, t in enumerate(reversed(picture))],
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
                         f"opacity={layer.get('opacity')} weight={layer.get('weight', '-')}")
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
