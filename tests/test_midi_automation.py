import pytest

from kirabridge.midi_automation import Curve, FaderRun, plan, quantize


def curve(name="swell", points=((0, 0.0), (1000, 1.0)), **kw):
    return Curve(name, tuple(points), **kw)


def test_value_at_interpolates_holds_and_steps():
    c = curve(points=((0, 0.0), (1000, 1.0), (2000, 0.5)))
    assert c.value_at(0) == 0.0 and c.value_at(500) == 0.5 and c.value_at(1500) == 0.75
    assert c.value_at(5000) == 0.5 and c.duration_ms == 2000
    s = curve(points=((0, 0.2), (1000, 0.8)), interpolation="step")
    assert s.value_at(999) == 0.2 and s.value_at(1000) == 0.8


def test_curve_times_start_at_the_first_point_not_at_zero():
    c = curve(points=((500, 0.0), (1500, 1.0)))
    assert c.duration_ms == 1000 and c.value_at(0) == 0.0 and c.value_at(1000) == 1.0


@pytest.mark.parametrize(
    "kw",
    [
        {"name": "Bad Name"},
        {"points": ((0, 0.0),)},
        {"points": ((0, 0.0), (0, 1.0))},
        {"points": ((10, 0.0), (5, 1.0))},
        {"points": ((0, 0.0), (10, 1.5))},
        {"points": ((0, True), (10, 1.0))},
        {"points": ((0, 0.0), (10.5, 1.0))},
        {"points": ((0, 0.0), (3_600_001, 1.0))},
        {"interpolation": "cubic"},
    ],
)
def test_invalid_curves_are_rejected(kw):
    with pytest.raises(ValueError):
        curve(**kw)


def test_curve_dict_roundtrip_and_bad_shapes():
    c = curve(interpolation="step")
    assert Curve.from_dict(c.to_dict()) == c
    for bad in ({"name": "a", "points": [[0]]}, {"name": "a", "points": "x"}, {"extra": 1}, 5):
        with pytest.raises(ValueError):
            Curve.from_dict(bad)


def test_plan_moves_several_faders_in_one_timeline_with_touch():
    curves = {"swell": curve(), "dip": curve("dip", ((0, 1.0), (500, 0.0)))}
    steps = plan(curves, [FaderRun(0, "swell"), FaderRun(9, "dip", offset_ms=100)], rate_hz=10)
    assert steps == sorted(
        steps, key=lambda s: (s.t_ms, {"touch_on": 0, "move": 1, "touch_off": 2}[s.kind], s.fader)
    )
    kinds = [(s.fader, s.kind) for s in steps if s.kind != "move"]
    assert kinds == [(0, "touch_on"), (9, "touch_on"), (9, "touch_off"), (0, "touch_off")]
    assert steps[0].t_ms == 0 and steps[-1].t_ms == 1000
    moves9 = [s for s in steps if s.fader == 9 and s.kind == "move"]
    assert moves9[0].t_ms == 100 and moves9[0].value == 1.0 and moves9[-1].value == 0.0
    assert moves9[-1].t_ms == 600


def test_plan_without_touch_has_only_moves_and_skips_unchanged_values():
    flat = {"flat": curve("flat", ((0, 0.5), (1000, 0.5)))}
    steps = plan(flat, [FaderRun(3, "flat")], touch=False)
    assert [s.kind for s in steps] == ["move"] and steps[0].value == 0.5


def test_plan_is_independent_of_the_number_of_faders():
    curves = {"c": curve()}
    one = plan(curves, [FaderRun(0, "c")])
    many = plan(curves, [FaderRun(i, "c") for i in range(33)])
    assert [s for s in many if s.fader == 0] == one
    assert len({s.fader for s in many}) == 33


@pytest.mark.parametrize(
    "runs,kw",
    [
        ([], {}),
        ([FaderRun(0, "missing")], {}),
        ([FaderRun(0, "c"), FaderRun(0, "c")], {}),
        ([FaderRun(0, "c")], {"rate_hz": 0}),
        ([FaderRun(0, "c")], {"rate_hz": 101}),
    ],
)
def test_plan_rejects_bad_passes(runs, kw):
    with pytest.raises(ValueError):
        plan({"c": curve("c")}, runs, **kw)


def test_plan_bounds_total_steps():
    long = Curve("l", ((0, 0.0), (3_600_000, 1.0)))
    with pytest.raises(ValueError, match="too many"):
        plan({"l": long}, [FaderRun(i, "l") for i in range(33)], rate_hz=100)


@pytest.mark.parametrize("args", [(33, "c"), (-1, "c"), (True, "c"), (0, ""), (0, "c", -1)])
def test_fader_run_validation(args):
    with pytest.raises(ValueError):
        FaderRun(*args)


def test_quantize_matches_the_14_bit_fader_range():
    assert quantize(0.0) == 0 and quantize(1.0) == 16383
