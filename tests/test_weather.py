import other


def test_bucket_prob_edges():
    # "52 or above" (floor 51), "43 or below" (cap 44), "50 to 51"
    assert abs(other.bucket_prob("greater", 51.0, None, 52.0, 2.0) - (1 - other.ncdf(-0.25))) < 1e-9
    assert abs(other.bucket_prob("less", None, 44.0, 43.5, 2.0) - 0.5) < 1e-9
    total = sum(other.bucket_prob("between", f, f + 1, 50.0, 3.0) for f in range(30, 70, 2))
    assert abs(total - 1) < 1e-6


def test_blended_prob_pulls_toward_market():
    m = {"strike_type": "between", "floor": 50.0, "cap": 51.0, "bid": 0.10, "ask": 0.12}
    model = other.bucket_prob("between", 50.0, 51.0, 50.5, 3.0)
    assert other.blended_prob(m, 50.5, 3.0, 0.0) == model
    half = other.blended_prob(m, 50.5, 3.0, 0.5)
    assert abs(half - (0.5 * model + 0.5 * 0.11)) < 1e-9
    assert other.blended_prob({"strike_type": "x", "floor": None, "cap": None, "bid": 0.1, "ask": 0.2}, 50, 3, 0.5) is None


def test_bias_shifts_forecast_up():
    m = {"strike_type": "greater", "floor": 51.0, "cap": None, "bid": 0.3, "ask": 0.32}
    assert other.blended_prob(m, 51.0 + 0.7, 3.0, 0.0) > other.blended_prob(m, 51.0, 3.0, 0.0)
