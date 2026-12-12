"""Exact clocks and one-level time composition for the compact timeline view.

Call Clock.from_wire on the clock object, track on one track, then compose
each use with its selected body and member extent. Selection belongs to the
caller. Ranges stay in frames (picture) or samples per channel (audio).
Only render boundaries and OTIO's redundant native fields lose precision.
"""

from dataclasses import dataclass
from fractions import Fraction
import math
import re


def _read(value, *units):
    """Read a nonnegative wire rational without normalising the input record."""
    if (not isinstance(value, dict) or value.keys() != {"num", "den", "unit"}
            or value["unit"] not in units):
        raise ValueError("INVALID_SCHEMA")
    num, den = value["num"], value["den"]
    if (not isinstance(num, str) or not re.fullmatch(r"0|-?[1-9][0-9]*", num)
            or not isinstance(den, str) or not re.fullmatch(r"[1-9][0-9]*", den)):
        raise ValueError("INVALID_SCHEMA")
    if num.startswith("-"):
        raise ValueError("INVALID_TIME")
    return Fraction(int(num), int(den))


def _exact(value):
    if type(value) not in (int, Fraction):
        raise ValueError("INVALID_TIME")
    return Fraction(value)


def _positive(value):
    amount = _exact(value)
    if amount <= 0:
        raise ValueError("INVALID_TIME")
    return amount


def boundary(position: Fraction) -> int:
    """Quantise an absolute position to the nearest unit, ties toward later time."""
    return math.floor(_exact(position) + Fraction(1, 2))


@dataclass(frozen=True)
class Range:
    """Exact half-open interval in a single clock."""

    start: Fraction
    end: Fraction

    def __post_init__(self):
        if _exact(self.start) < 0 or _exact(self.end) < self.start:
            raise ValueError("INVALID_TIME")

    @property
    def duration(self):
        return self.end - self.start

    def boundaries(self) -> tuple[int, int]:
        return boundary(self.start), boundary(self.end)


@dataclass(frozen=True)
class Placement:
    item_id: str
    kind: str
    family: str
    parent: Range
    offset: Fraction
    speed: Fraction
    status: str
    derived: bool = False

    def __post_init__(self):
        _positive(self.speed)
        if _exact(self.offset) < 0:
            raise ValueError("INVALID_TIME")

    def map_position(self, position):
        return self.offset + (_exact(position) - self.parent.start) * self.speed

    @property
    def consumed(self) -> Range:
        """Body window of a use or member window of a clip."""
        if self.kind == "gap":
            raise ValueError("INVALID_SCHEMA")
        return Range(self.offset, self.map_position(self.parent.end))


@dataclass(frozen=True)
class Segment:
    """One visible intersection, expressed in all three native clocks."""

    clip_id: str
    parent: Range
    local: Range
    source: Range
    speed: Fraction
    output: bool

    def __post_init__(self):
        _positive(self.speed)

    def source_at(self, position: int) -> int | None:
        """Floor the exact mapping anchored at the active placement boundary."""
        if type(position) is not int:
            raise ValueError("INVALID_TIME")
        start, end = self.parent.boundaries()
        if self.output and start <= position < end:
            return math.floor(self.source.start + (position - start) * self.speed)
        return None


@dataclass(frozen=True)
class Composition:
    segments: tuple[Segment, ...]
    source: Range  # Envelope for OTIO and resolution, never used to fill cuts.

    def source_at(self, position: int) -> int | None:
        for segment in self.segments:
            index = segment.source_at(position)
            if index is not None:
                return index
        return None


def _intersect(use, window, clip):
    lo = max(window.start, clip.parent.start)
    hi = min(window.end, clip.parent.end)
    if lo >= hi or clip.kind == "gap":
        return None

    def parent_time(local):
        return use.parent.start + (local - window.start) / use.speed

    return Segment(
        clip.item_id,
        Range(parent_time(lo), parent_time(hi)),
        Range(lo, hi),
        Range(clip.map_position(lo), clip.map_position(hi)),
        use.speed * clip.speed,
        use.status == clip.status == "output",
    )


@dataclass(frozen=True)
class Clock:
    fps: Fraction
    sample_rate: int

    def __post_init__(self):
        _positive(self.fps)
        if type(self.sample_rate) is not int or self.sample_rate <= 0:
            raise ValueError("INVALID_TIME")

    @classmethod
    def from_wire(cls, clock):
        if not isinstance(clock, dict) or clock.keys() != {"fps", "sample_rate"}:
            raise ValueError("INVALID_SCHEMA")
        if type(clock["sample_rate"]) is not int:
            raise ValueError("INVALID_SCHEMA")
        return cls(_read(clock["fps"], "frames_per_second"), clock["sample_rate"])

    def seconds(self, value) -> Fraction:
        amount = _read(value, "seconds", "frames", "samples")
        if value["unit"] == "frames":
            return amount / self.fps
        if value["unit"] == "samples":
            return amount / self.sample_rate
        return amount

    def _rate(self, family):
        if family == "picture":
            return self.fps
        if family == "audio":
            return self.sample_rate
        raise ValueError("INVALID_SCHEMA")

    def native(self, value, family: str) -> Fraction:
        if family == "picture" and isinstance(value, dict) and value.get("unit") == "samples":
            raise ValueError("INVALID_SCHEMA")
        return self.seconds(value) * self._rate(family)

    def legacy_bounds(self, start, end, family, *, hold=None) -> Range:
        """Check legacy source seconds before scaling. Opaque hold cannot alter them."""
        span = Range(_read(start, "seconds"), _read(end, "seconds"))
        rate = self._rate(family)
        return Range(span.start * rate, span.end * rate)

    def _layout(self, items, family, kind, status):
        cursor = Fraction(0)
        for item in items:
            if item["kind"] == "gap":
                offset, speed = Fraction(0), Fraction(1)
            elif item["kind"] == kind:
                speed = _positive(_read(item["speed"], "multiplier"))
                offset = self.native(item["in"], family)
            elif kind == "clip" and item["kind"] == "use":
                raise ValueError("NESTING_TOO_DEEP")
            else:
                raise ValueError("INVALID_SCHEMA")
            end = cursor + self.native(item["duration"], family)
            yield Placement(item["item_id"], item["kind"], family, Range(cursor, end),
                            offset, speed, item.get("status", status))
            cursor = end

    def track(self, track, film_duration) -> tuple[Placement, ...]:
        """Place sequential items, including authored gaps and non-output items."""
        family = track["family"]
        if isinstance(film_duration, dict) and film_duration.get("unit") == "samples":
            raise ValueError("INVALID_SCHEMA")
        limit = self.native(film_duration, family)
        status = track.get("status", "output")
        placed = list(self._layout(track["items"], family, "use", status))
        end = placed[-1].parent.end if placed else Fraction(0)
        if end > limit:
            raise ValueError("INVALID_TIME")
        if end < limit:
            placed.append(Placement("gap/trailing", "gap", family, Range(end, limit),
                                    Fraction(0), Fraction(1), status, derived=True))
        return tuple(placed)

    def body(self, body, family) -> tuple[Placement, ...]:
        return tuple(self._layout(body["items"], family, "clip", "output"))

    def compose(self, use: Placement, body, extent) -> Composition:
        """Map only covered clip pieces and check bounds before quantisation."""
        if use.kind != "use":
            raise ValueError("INVALID_SCHEMA")
        unit = "frames" if use.family == "picture" else "samples"
        available = _positive(_read(extent, unit))
        clips = self.body(body, use.family)
        window = use.consumed
        if not clips or window.end > clips[-1].parent.end:
            raise ValueError("RANGE_EXCEEDS_MEMBER")
        pieces = tuple(piece for clip in clips
                       if (piece := _intersect(use, window, clip)) is not None)
        if not pieces or any(piece.source.end > available for piece in pieces):
            raise ValueError("RANGE_EXCEEDS_MEMBER")
        envelope = Range(min(p.source.start for p in pieces), max(p.source.end for p in pieces))
        return Composition(pieces, envelope)

    def otio_range(self, span: Range, family: str) -> dict:
        """Project exact start and duration independently to OTIO timeline frames."""
        if family not in ("picture", "audio"):
            raise ValueError("INVALID_SCHEMA")
        factor = Fraction(self.fps, self.sample_rate) if family == "audio" else Fraction(1)
        rate = _binary64(self.fps)

        def time(value):
            return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate,
                    "value": _binary64(value * factor)}

        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(span.start),
                "duration": time(span.duration)}

    def check_otio_range(self, span: Range, family: str, actual):
        """Recompute the duplicate from exact data and compare binary64 bits."""
        expected = self.otio_range(span, family)
        if not _matches(actual, expected):
            raise ValueError("INVALID_SCHEMA")


def _binary64(amount):
    try:
        number = float(amount)  # Round once to nearest, ties to even.
    except OverflowError as exc:
        raise ValueError("INVALID_TIME") from exc
    if not math.isfinite(number) or (amount and not number):
        raise ValueError("INVALID_TIME")
    return number


def _matches(actual, expected):
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(_matches(actual[k], v) for k, v in expected.items()))
    if isinstance(expected, float):
        try:
            return type(actual) in (int, float) and float(actual).hex() == expected.hex()
        except OverflowError:
            return False
    return actual == expected
