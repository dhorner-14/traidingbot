"""WP-1: modelo de costos (maker/taker, spread, deslizamiento) y acierto de equilibrio."""
import pytest
import yaml

from app.config import ROOT, load_risk, save_risk
from app.costs import COST_PROFILES, CostModel
from app.errors import ConfigError
from app.metrics import breakeven_win_rate
from app.paper import PaperBroker

CM = CostModel(maker_fee_rate=0.0002, taker_fee_rate=0.001, spread_bps=2, slippage_bps=5)


def test_market_buy_pays_taker_half_spread_and_slippage():
    b = PaperBroker(10_000.0, qty_step=0.0001, min_notional=5, costs=CM)
    f = b.buy(100.0, 10_000.0, order_type="market")
    assert f.status == "executed" and f.fee_type == "taker"
    assert f.price == pytest.approx(100.0 * (1 + 0.0002 + 0.0005))                # ask + deslizamiento
    assert f.fee == pytest.approx(f.notional * 0.001)
    assert f.spread_cost == pytest.approx(f.qty * 100.0 * 0.0002)
    assert f.slippage_cost == pytest.approx(f.qty * 100.0 * 0.0005)
    assert b.cash == pytest.approx(10_000.0 - f.notional - f.fee)


def test_market_sell_receives_bid_minus_slippage_minus_taker():
    b = PaperBroker(0.0, qty=10.0, entry_cost=1000.0, costs=CM)
    s = b.sell(100.0, order_type="market")
    assert s.price == pytest.approx(100.0 * (1 - 0.0007)) and s.fee_type == "taker"
    assert s.pnl == pytest.approx(s.notional - s.fee - 1000.0)


def test_limit_orders_pay_maker_without_spread_or_slippage():
    b = PaperBroker(10_000.0, qty_step=0.0001, min_notional=5, costs=CM)
    f = b.buy(100.0, 5_000.0, order_type="limit")
    assert f.price == pytest.approx(100.0) and f.fee_type == "maker"
    assert f.fee == pytest.approx(f.notional * 0.0002) and f.spread_cost == 0 and f.slippage_cost == 0
    s = b.sell(110.0, order_type="limit")
    assert s.price == pytest.approx(110.0) and s.fee == pytest.approx(s.notional * 0.0002)


def test_round_trip_and_invalid_order_type():
    assert CM.round_trip_pct("market", "market") == pytest.approx(2 * (0.001 + 0.0002 + 0.0005))
    assert CM.round_trip_pct("limit", "market") == pytest.approx(0.0002 + 0.001 + 0.0002 + 0.0005)
    with pytest.raises(ValueError):
        CM.fee_rate("stop_loss_real")
    with pytest.raises(ValueError):
        CostModel(-0.1, 0, 0, 0)


def test_breakeven_win_rate_formula():
    # W = 3 %, L = 1.5 %, c = 0.3 %  →  p* = (1.5 + 0.3) / (3 + 1.5) = 0.4
    assert breakeven_win_rate(0.03, 0.015, 0.003) == pytest.approx(0.4)
    assert breakeven_win_rate(0.02, 0.02, 0.0) == pytest.approx(0.5)              # sin costos, RR 1:1 → 50 %
    assert breakeven_win_rate(0.001, 0.001, 0.003) > 1                            # los costos se comen todo
    assert breakeven_win_rate(0.0, 0.0, 0.001) is None
    with pytest.raises(ValueError):
        breakeven_win_rate(0.01, -0.01, 0.0)


def _yaml(tmp_path, **changes):
    raw = yaml.safe_load((ROOT / "config" / "risk.yaml").read_text(encoding="utf-8"))
    for k, v in changes.items():
        if v is None:
            raw.pop(k, None)
        else:
            raw[k] = v
    p = tmp_path / "risk.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return p


def test_profiles_and_legacy_fee_rate(tmp_path):
    cfg = load_risk(ROOT / "config" / "risk.yaml")
    assert cfg.cost_profile == "academico" and (cfg.maker_fee_rate, cfg.taker_fee_rate) == COST_PROFILES["academico"]
    proto = load_risk(_yaml(tmp_path, cost_profile="protocolo"))
    assert (proto.maker_fee_rate, proto.taker_fee_rate) == (0.0, 0.0)
    legacy = load_risk(_yaml(tmp_path, cost_profile=None, fee_rate=0.002))     # archivo viejo con fee_rate
    assert legacy.cost_profile == "personalizado" and legacy.maker_fee_rate == legacy.taker_fee_rate == 0.002
    custom = load_risk(_yaml(tmp_path, cost_profile="personalizado", maker_fee_rate=0.0, taker_fee_rate=0.0004))
    assert custom.taker_fee_rate == 0.0004 and custom.fee_rate == 0.0004
    with pytest.raises(ConfigError):                                            # contradicción con el perfil
        load_risk(_yaml(tmp_path, cost_profile="academico", taker_fee_rate=0.5))
    with pytest.raises(ConfigError):
        load_risk(_yaml(tmp_path, cost_profile="gratis"))


def test_with_profile_does_not_mutate_and_save_roundtrip(tmp_path):
    cfg = load_risk(ROOT / "config" / "risk.yaml")
    m = cfg.with_profile("mexc_verificar")
    assert (m.maker_fee_rate, m.taker_fee_rate) == (0.0, 0.0005) and cfg.cost_profile == "academico"
    p = tmp_path / "r.yaml"
    save_risk(cfg, p)
    assert load_risk(p).to_dict() == cfg.to_dict()


def test_agent_records_cost_breakdown(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    o = db.orders("live", "BTCUSDT")[0]
    assert o["order_type"] == "market" and o["fee_type"] == "taker"
    assert o["fee"] > 0 and o["spread_cost"] > 0 and o["slippage_cost"] > 0


def test_comparisons_use_va_from_notebook_and_refuse_te():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import compare_strategies as cs
    from app.backtest import partition_bounds
    b = partition_bounds(ROOT / "outputs", "BTCUSDT")
    assert b["VA"][1] < b["TE"][0]                                          # VA termina antes de TE
    risk = load_risk(ROOT / "config" / "risk.yaml")
    candles, steps = cs.load_candles("csv", risk, 0, periodo="va")
    last = candles["BTCUSDT"][-1]
    from datetime import datetime, timezone
    assert datetime.fromtimestamp(last.open_time / 1000, timezone.utc).date().isoformat() <= b["VA"][1]
    with pytest.raises(SystemExit):
        cs.load_candles("csv", risk, 0, periodo="te")


def test_api_can_switch_cost_profile_and_rejects_unknown(make_agent, tmp_path):
    import shutil
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app
    risk_copy = tmp_path / "risk.yaml"
    shutil.copy(ROOT / "config" / "risk.yaml", risk_copy)
    agent = make_agent()
    st = Settings("k" * 20, "http://127.0.0.1:11434", "m", "https://api.mexc.com", tmp_path / "x.db", 0.01, tmp_path,
                  risk_copy)
    with TestClient(create_app(st, agent)) as c:
        h = {"X-API-Key": "k" * 20}
        assert c.put("/api/config/risk", json={"cost_profile": "gratis"}, headers=h).status_code == 422
        assert c.put("/api/config/risk", json={"cost_profile": "mexc_verificar"}, headers=h).status_code == 200
        assert (agent.risk.maker_fee_rate, agent.risk.taker_fee_rate) == (0.0, 0.0005)
        assert load_risk(risk_copy).cost_profile == "mexc_verificar"
