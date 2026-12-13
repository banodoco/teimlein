"""Synthetic vectors derived from the profile's clock rules.

The legacy comparisons pin source observations only, without loading legacy
code or claiming installed behavior. At 24 fps, at=0, from=1, to=0 seconds:

* Python clip_end_frame (astrid-agent 3bff5f53) raised ValueError without
  hold and returned end frame 24 with hold=1.
* TypeScript getClipDurationInFrames (timeline-composition 0.0.6) gave end
  frames 1 and 24 respectively. Neither minimum duration nor hold can
  rescue reversed portable source bounds.

The millisecond move and start-plus-duration examples below show where an
importer must retain the legacy clock and report the changed endpoint.
"""

from fractions import Fraction as F
import math
from unittest import TestCase

from open_timeline.clock import Clock, Range, boundary


def wire(n, d=1, unit="frames"):
    return {"num": str(n), "den": str(d), "unit": unit}


def seconds(n, d=1):
    return wire(n, d, "seconds")


def samples(n, d=1):
    return wire(n, d, "samples")


def clock(n=24, d=1, hz=48000):
    return Clock.from_wire({"fps": wire(n, d, "frames_per_second"), "sample_rate": hz})


def item(name, duration, offset=0, speed=(1, 1), kind="use", **extra):
    return {"item_id": name, "kind": kind, "duration": duration,
            "in": wire(offset) if isinstance(offset, int) else offset,
            "speed": wire(*speed, unit="multiplier"), **extra}


def clip(*args, **kwargs):
    return item(*args, **kwargs, kind="clip")


def gap(duration):
    return {"item_id": "space", "kind": "gap", "duration": duration}


def track(*items, family="picture", **extra):
    return {"items": list(items), "family": family, **extra}


class ClockTests(TestCase):
    def test_exact_moves_and_native_clocks(self):
        for n, d, step, hundred, per_frame, six_seconds in (
            (24, 1, F(1, 24), F(25, 6), 2000, 144),
            (25, 1, F(1, 25), 4, 1920, 150),
            (30, 1, F(1, 30), F(10, 3), 1600, 180),
            (24000, 1001, F(1001, 24000), F(1001, 240), 2002, F(144000, 1001)),
        ):
            with self.subTest(rate=(n, d)):
                c = clock(n, d)
                assert c.seconds(wire(1)) == step
                cursor = F(0)
                for _ in range(100):
                    cursor += c.seconds(wire(1))
                assert cursor == c.seconds(wire(100)) == hundred
                assert c.native(wire(1), "audio") == per_frame
                assert c.native(seconds(6), "picture") == six_seconds
                assert c.native(seconds(6), "audio") == 288000
                assert c.seconds(samples(288000)) == 6
                assert c.native(seconds(cursor.numerator, cursor.denominator), "picture") == 100

        # Millisecond-rounded moves (App ee1c866a) accumulate 42 ms per
        # frame at 24 fps. An absolute 100-frame move rounds to 4167 ms.
        single_ms = boundary(clock().seconds(wire(1)) * 1000)
        assert 100 * single_ms == 4200
        assert boundary(clock().seconds(wire(100)) * 1000) == 4167

    def test_legacy_separate_rounding_changes_the_exclusive_end(self):
        # 0.504 + 24.504 frames. Legacy rounds to 1 + 25, portable to 25.008 -> 25.
        c = clock()
        start, duration = seconds(21, 1000), seconds(1021, 1000)
        row = track(gap(start), item("u", duration))
        _, use, tail = c.track(row, seconds(2))
        assert use.parent == Range(F(63, 125), F(3126, 125))
        assert use.parent.boundaries() == (1, 25)
        assert tail.parent.boundaries() == (25, 48)
        assert boundary(use.parent.start) + boundary(use.parent.duration) == 26

    def test_exact_half_ties_and_a_decimal_below_the_tie(self):
        c = clock(25)
        # Preserve 0.019999999999999997 exactly. Adding a binary64 half
        # before flooring can turn the just-below-half case into a tie.
        below = seconds(19999999999999997, 10**18)
        assert boundary(c.native(below, "picture")) == 0
        assert boundary(c.native(seconds(1, 50), "picture")) == 1
        assert boundary(c.native(seconds(1, 10), "picture")) == 3
        assert boundary(F(-3, 2)) == -1
        assert boundary(F(2**60) + F(1, 2)) == 2**60 + 1

    def test_absolute_sample_boundaries_and_audio_speed(self):
        c = clock()
        row = track(gap(seconds(1, 96000)), item("u", samples(5, 2), samples(1, 2), (2, 1)),
                    item("next", samples(3, 2)), family="audio")
        placed = c.track(row, wire(1))
        assert [p.parent.boundaries() for p in placed] == [(0, 1), (1, 3), (3, 5), (5, 2000)]
        assert placed[-1].derived
        body = {"items": [clip("a", samples(6), samples(20), (1, 2))]}
        mapped = c.compose(placed[1], body, samples(23))
        assert mapped.segments[0].local == Range(F(1, 2), F(11, 2))
        assert mapped.source == Range(F(81, 4), F(91, 4))
        assert mapped.source.boundaries() == (20, 23)
        assert [mapped.source_at(i) for i in range(4)] == [None, 20, 21, None]

    def test_cafe_trim_leaves_score_independent(self):
        c = clock()
        first = item("u1", wire(72), 24)
        full = c.track(track(first, item("u2", wire(72), 24)), wire(144))
        a, b, tail = c.track(track(first, item("u2", wire(60), 24)), wire(144))
        assert len(full) == 2 and full[0] == a
        assert full[1].parent == Range(72, 144)
        assert b.parent == Range(72, 132)
        assert tail.item_id == "gap/trailing" and tail.derived and tail.parent == Range(132, 144)
        plate = {"items": [clip("c1", wire(96))]}
        ma, mb = (c.compose(use, plate, wire(96)) for use in (a, b))
        assert ma.source == Range(24, 96)
        assert mb.source == Range(24, 84)
        assert (ma.source_at(71), mb.source_at(72), mb.source_at(131), mb.source_at(132)) == (
            95, 24, 83, None)
        score, = c.track(track(item("s", samples(288000)), family="audio"), wire(144))
        assert score.parent == score.consumed == Range(0, 288000)

    def test_speed_only_changes_consumption(self):
        c = clock()
        u, following = c.track(track(item("fast", wire(48), speed=(2, 1)),
                                     item("next", wire(2))), wire(50))
        assert following.parent == Range(48, 50)
        m = c.compose(u, {"items": [clip("c", wire(96))]}, wire(96))
        assert m.source == Range(0, 96)
        assert [m.source_at(i) for i in (0, 1, 47, 48)] == [0, 2, 94, None]

    def test_trim_intersects_cuts_and_leaves_a_hole(self):
        c = clock()
        _, u = c.track(track(gap(wire(3)), item("u", wire(6), 4, (2, 1))), wire(9))
        body = {"items": [clip("a", wire(8), 40, (3, 2)), gap(wire(2)),
                          clip("b", wire(12), 2, (1, 2))]}
        m = c.compose(u, body, wire(52))
        a, b = m.segments
        assert (a.parent, a.local, a.source) == (Range(3, 5), Range(4, 8), Range(46, 52))
        assert (b.parent, b.local, b.source) == (Range(6, 9), Range(10, 16), Range(2, 5))
        assert m.source == Range(2, 52)
        assert [m.source_at(i) for i in range(2, 10)] == [None, 46, 49, None, 2, 3, 4, None]

    def test_fractional_placement_anchor_and_floor_after_both_speeds(self):
        c = clock()
        _, u, _ = c.track(track(gap(wire(3, 5)), item("u", wire(4), wire(1, 2), (3, 2))),
                          wire(6))
        m = c.compose(u, {"items": [clip("c", wire(7), wire(1, 4), (2, 3))]}, wire(5))
        assert m.source == Range(F(7, 12), F(55, 12))
        assert m.source.boundaries() == (1, 5)
        assert [m.source_at(i) for i in range(6)] == [None, 0, 1, 2, 3, None]

    def test_status_controls_output_without_retiming(self):
        c = clock()
        row = track(item("a", wire(2)), item("b", wire(2), status="output"), status="guide")
        a, b = c.track(row, wire(4))
        body = {"items": [clip("on", wire(1)), clip("off", wire(1), status="draft")]}
        assert a.status == "guide" and b.parent == Range(2, 4)
        assert c.compose(a, body, wire(1)).source_at(0) is None
        m = c.compose(b, body, wire(1))
        assert m.source_at(2) == 0 and m.source_at(3) is None

    def test_reversed_bounds_with_and_without_legacy_hold(self):
        for options in ({}, {"hold": 1}):
            assert clock().legacy_bounds(seconds(1), seconds(3), "picture", **options) == Range(24, 72)
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                clock().legacy_bounds(seconds(1), seconds(0), "picture", **options)
            extensions = {"vendor.hold": 1} if options else {}
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                clock().track(track(item("u", seconds(-1), seconds(1), extensions=extensions)),
                              seconds(2))

    def test_invalid_times_and_rates(self):
        for invalid in (0, -1):
            for operation in (lambda: clock(invalid), lambda: clock(hz=invalid),
                              lambda: clock().body({"items": [clip("c", wire(2), speed=(invalid, 1))]},
                                                   "picture"),
                              lambda: clock().track(track(item("u", wire(1), speed=(invalid, 1))),
                                                    wire(1))):
                with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                    operation()
        for bad in (item("u", wire(1), -1), gap(wire(-1)), gap(wire(1001, 1000))):
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                clock().track(track(bad), wire(1))
        use, = clock().track(track(item("u", wire(1))), wire(1))
        for number in (math.inf, -math.inf, math.nan, 1.0, True):
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                use.map_position(number)
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                Clock(number, 48000)
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                Range(0, number)
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                boundary(number)

    def test_wire_values_are_exact_and_unit_checked(self):
        c = clock(48000, 2002)
        assert c.fps == F(24000, 1001)
        original = wire(2, 4)
        assert c.native(original, "picture") == F(1, 2)
        assert original == {"num": "2", "den": "4", "unit": "frames"}
        for bad in (None, 0, dict(wire(1), num=1), dict(wire(1), den=1), dict(wire(1), extra=None),
                    wire("01"), wire("-0"), wire("1.0"), wire("NaN"), wire("inf"), wire("1\n"),
                    wire(1, 0), wire(1, -1), samples(2), wire(1, unit="multiplier")):
            with self.assertRaisesRegex(ValueError, "^INVALID_SCHEMA$"):
                c.native(bad, "picture")

    def test_no_clamping_even_when_rounded_bounds_would_fit(self):
        c = clock()
        u, = c.track(track(item("u", wire(4))), wire(4))
        for body, extent, code in (
            ([clip("a", wire(39, 10))], wire(4), "RANGE_EXCEEDS_MEMBER"),
            ([clip("a", wire(4), wire(1, 10))], wire(4), "RANGE_EXCEEDS_MEMBER"),
            ([gap(wire(4))], wire(4), "RANGE_EXCEEDS_MEMBER"),
            ([clip("a", wire(4))], wire(0), "INVALID_TIME"),
            ([item("nested", wire(4))], wire(4), "NESTING_TOO_DEEP"),
        ):
            with self.assertRaisesRegex(ValueError, code):
                c.compose(u, {"items": body}, extent)

    def test_otio_uses_exact_envelope_and_separate_duration(self):
        c = clock()
        u, = c.track(track(item("u", wire(72), 24, (1, 2))), wire(72))
        m = c.compose(u, {"items": [clip("c", wire(96), 0, (1, 5))]}, wire(96))
        assert m.source == Range(F(24, 5), 12)
        assert m.source.boundaries() == (5, 12)
        assert c.otio_range(m.source, "picture") == {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 4.8},
            "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": 24.0, "value": 7.2},
        }

    def test_otio_exact_fps_and_native_bit_checks(self):
        for c, count, rate, frames in ((clock(), 1, 24.0, 0.0005),
                                       (clock(24000, 1001), 288000, 23.976023976023978,
                                        143.85614385614386)):
            span = Range(0, count)
            native = c.otio_range(span, "audio")
            assert native["duration"]["rate"] == rate
            assert native["duration"]["value"] == frames
            c.check_otio_range(span, "audio", native)
            for key, field, bad in (("start_time", "value", -0.0),
                                    ("duration", "value", math.nextafter(frames, math.inf)),
                                    ("duration", "rate", math.nextafter(rate, math.inf)),
                                    ("duration", "value", math.nan),
                                    ("duration", "rate", math.inf)):
                changed = dict(native)
                changed[key] = {**changed[key], field: bad}
                with self.assertRaisesRegex(ValueError, "^INVALID_SCHEMA$"):
                    c.check_otio_range(span, "audio", changed)

    def test_otio_ties_to_even_underflow_and_overflow(self):
        tie = F(2**53 + 1, 2**53)
        native = clock().otio_range(Range(tie, tie * 2), "picture")
        assert native["start_time"]["value"] == native["duration"]["value"] == 1.0
        for amount in (F(10**400), F(1, 10**400)):
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                clock().otio_range(Range(0, amount), "picture")
            with self.assertRaisesRegex(ValueError, "^INVALID_TIME$"):
                Clock(amount, 48000).otio_range(Range(0, 1), "picture")
