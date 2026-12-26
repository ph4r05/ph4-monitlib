from ph4monitlib.flaky import FlapFilter


def flap(flt, key="a", count=6, start=0, step=60):
    """Alternates the state, returns the events and the time of the last change"""
    return [flt.update(key, f"s{i % 2}", start + i * step) for i in range(count + 1)], start + count * step


def test_first_state_and_changes_are_reported():
    flt = FlapFilter()
    assert flt.update("a", "up", 0) == "changed"
    assert flt.update("a", "up", 10) is None
    assert flt.update("a", "down", 20) == "changed"


def test_flapping_is_reported_once_then_silent():
    flt = FlapFilter()
    events, last = flap(flt, count=20)
    assert events == ["changed"] * 6 + ["flapping"] + [None] * 14
    assert flt.is_flapping("a")
    assert flt.change_count("a") == 20


def test_settles_after_a_stable_period_and_starts_over():
    flt = FlapFilter()
    _, last = flap(flt)
    assert flt.update("a", "s0", last + 899) is None
    assert flt.update("a", "s0", last + 900) == "settled"
    assert not flt.is_flapping("a")
    assert flt.update("a", "s1", last + 901) == "changed"


def test_change_while_flapping_restarts_the_stable_period():
    flt = FlapFilter()
    _, last = flap(flt)
    assert flt.update("a", "s1", last + 800) is None
    assert flt.update("a", "s1", last + 1000) is None
    assert flt.update("a", "s1", last + 1700) == "settled"


def test_slow_changes_are_not_flapping():
    events, _ = flap(FlapFilter(), count=30, step=900)
    assert set(events) == {"changed"}


def test_keys_are_independent():
    flt = FlapFilter()
    flap(flt)
    assert flt.update("b", "up", 1000) == "changed"
    assert flt.update("b", "down", 1010) == "changed"
