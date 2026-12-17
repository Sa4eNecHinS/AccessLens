import pytest


def test_score_counts_missing_false_and_uncertain_separately():
    from examples.compare import score

    rows = {"user_a:doc_a": "FAIL", "user_b:doc_b": "PASS", "user_a:doc_b": "PASS",
            "user_b:doc_a": "ERROR", "anonymous:doc_a": "INCONCLUSIVE"}
    result = score(2, "incorrect", rows)
    assert result["checks"] == 5
    assert result["matrix"] == 6
    assert result["coverage"] == pytest.approx(5 / 6)
    assert result["detected"] == 0
    assert result["false_positive"] == result["false_negative"] == 1
    assert result["unresolved"] == 2


@pytest.mark.parametrize("size,violations", [(2, 1), (10, 1), (50, 5)])
def test_both_methods_on_fixed_samples(size, violations, monkeypatch):
    from fastapi.testclient import TestClient

    from examples.compare import accesslens, baseline, score

    original = TestClient.request
    requests = []

    def count_requests(self, method, url, **kwargs):
        requests.append((method, url))
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, "request", count_requests)

    for state in ("correct", "incorrect"):
        requests.clear()
        elapsed, outcomes = accesslens(size, state)
        assert requests.count(("POST", "/demo/login")) == 2
        assert requests.count(("GET", "/demo/me")) == 2
        assert len(requests) == 4 + 3 * size
        expected = sorted(requests)
        requests.clear()
        duration, other = baseline(size, state)
        assert sorted(requests) == expected
        assert other == outcomes and duration > 0
        result = score(size, state, outcomes)
        assert elapsed > 0
        assert result["coverage"] == 1 and result["checks"] == 3 * size
        assert result["detected"] == (violations if state == "incorrect" else 0)
        assert result["false_positive"] == result["false_negative"] == result["unresolved"] == 0
