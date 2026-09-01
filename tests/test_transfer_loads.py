"""Tests for the ETABS two-model load-transfer command wrapper."""

from __future__ import annotations

from civiltools.commands import transfer_loads


def test_transfer_loads_delegates_to_etabs_api(monkeypatch):
    source = object()
    target = object()
    called: dict[str, object] = {}

    def fake_transfer(*args, **kwargs):
        called["args"] = args
        called["kwargs"] = kwargs
        return [("S1", "EQX")]

    monkeypatch.setattr(transfer_loads, "_get_transfer_function", lambda: fake_transfer)

    result = transfer_loads.transfer_loads_between_models(
        source,
        target,
        3.2,
        6.4,
        {"EQX": "EQX_TARGET"},
        replace=True,
        multiplier=0.85,
    )

    assert result == [("S1", "EQX")]
    assert called["args"] == (source, target, 3.2, 6.4, {"EQX": "EQX_TARGET"})
    assert called["kwargs"] == {"replace": True, "multiply": 0.85}
