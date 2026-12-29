from openhandrail_bridge.live_voice import Ledger


def test_corrupt_cost_cannot_restore_voice_budget(tmp_path):
    path = tmp_path / "ledger"
    path.write_text('{"at": 1, "mono": 1, "usd": -2}\n', encoding="utf-8")
    ledger = Ledger(path, wall=lambda: 2, mono=lambda: 2)
    assert not ledger.reserve(2, 1)
    assert ledger.hour() == Ledger.BROKEN_USD
