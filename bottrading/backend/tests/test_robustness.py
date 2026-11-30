"""WP-15: tiempo máximo por llamada y plazo total, respaldo determinista, abstención y salud del LLM."""
import math
from dataclasses import replace

import pytest
import requests

from app.config import load_council
from app.council import Council, CouncilConfig
from app.errors import InvalidLLMResponse, LLMDeadlineExceeded, OllamaUnavailable
from app.llm import OllamaClient, is_local_or_private
from tests.conftest import FakeLLM, FakeModel


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class SlowSession:
    """Cada POST «tarda» lo que permite su timeout y termina en Timeout (Ollama colgado)."""

    def __init__(self, clock):
        self.clock, self.timeouts = clock, []

    def post(self, url, json=None, timeout=None):
        self.timeouts.append(timeout)
        self.clock.t += timeout
        raise requests.exceptions.Timeout()


def client(clock, session, retries=3):
    return OllamaClient(session=session, retries=retries, base_delay=2.0, clock=clock,
                        sleep=lambda s: setattr(clock, "t", clock.t + s))


def test_per_call_timeout_is_respected():
    clock = Clock()
    s = SlowSession(clock)
    with pytest.raises(OllamaUnavailable):
        client(clock, s, retries=2).vote("tecnico", {}, timeout=7)
    assert s.timeouts == [7, 7]


def test_total_deadline_includes_retries_and_waits():
    clock = Clock()
    s = SlowSession(clock)
    with pytest.raises(LLMDeadlineExceeded):
        client(clock, s, retries=5).vote("tecnico", {}, timeout=20, deadline_at=30)
    assert clock.t <= 30 and sum(s.timeouts) <= 30 and len(s.timeouts) < 5


def test_council_deadline_bounds_the_whole_decision():
    clock = Clock()
    s = SlowSession(clock)
    llm = client(clock, s, retries=3)
    with pytest.raises(OllamaUnavailable):                     # (LLMDeadlineExceeded es una subclase)
        Council(llm, CouncilConfig(timeout_s=20, deadline_s=60), clock=clock).decide(
            {"tecnico": {}, "riesgo": {}, "regimen": {}, "sentimiento": {}}, 0.4, 0.3)
    assert clock.t <= 60


def _agent(make_agent, llm, **cfg):
    a = make_agent(model_value=0.05, llm=llm, use_llm=True)
    a.council.cfg = replace(a.council.cfg, **cfg)
    a.start(); a._stop_evt.set()
    return a


@pytest.mark.parametrize("error", [OllamaUnavailable("caído"), LLMDeadlineExceeded("plazo"),
                                   InvalidLLMResponse("JSON inválido")])
def test_fallback_conservative_opens_no_entries_and_keeps_running(make_agent, db, error):
    a = _agent(make_agent, FakeLLM(error=error), failure_mode="fallback", fallback_policy="conservative")
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert a.status == "running" and db.orders("live") == []
    assert d["decision_source"] == "fallback" and d["final_action"] == "mantener"


def test_fallback_rules_applies_the_candidate_action(make_agent, db):
    a = _agent(make_agent, FakeLLM(error=LLMDeadlineExceeded("plazo")), failure_mode="fallback", fallback_policy="rules")
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert a.status == "running" and d["decision_source"] == "fallback" and d["final_action"] == "comprar"
    assert [o for o in db.orders("live", "BTCUSDT") if o["side"] == "buy"]


def test_fallback_mode_keeps_processing_exits(make_agent, db):
    a = make_agent(model_value=0.05)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()                                         # entra sin LLM
    s = a.sleeve("live", "BTCUSDT")
    a.llm = FakeLLM(error=OllamaUnavailable("detenido"))
    a.council = Council(a.llm, CouncilConfig(failure_mode="fallback"))
    from app.mexc import Candle
    cs = a.mexc.data["BTCUSDT"]
    last = cs[-1]
    crash = Candle(last.open_time + 86_400_000, s["sl_price"] * 0.99, s["sl_price"] * 0.995, s["sl_price"] * 0.9,
                   s["sl_price"] * 0.95, last.volume, last.close_time + 86_400_000)
    a.process_candle("live", "BTCUSDT", cs + [crash], crash.close, crash.close_time + 60_000, "llm")   # no lanza
    assert [o["reason"] for o in db.orders("live", "BTCUSDT") if o["side"] == "sell"] == ["stop_loss"]


def test_degraded_model_abstains_from_new_entries(make_agent, db):
    llm = FakeLLM()
    a = _agent(make_agent, llm)
    db.set_state("model_status", "degradado")
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert db.orders("live") == [] and llm.calls == 0
    assert d["decision_source"] == "abstencion" and "degradado" in d["risk_reason"] and d["signal"] == "abstencion"


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_non_finite_model_output_abstains(make_agent, db, value):
    a = make_agent(model_value=value)
    a.start(); a._stop_evt.set()
    a.run_live_cycle()
    d = db.decisions("live", "BTCUSDT", 1)[0]
    assert db.orders("live") == [] and d["decision_source"] == "abstencion" and d["forecast"] is None


def test_local_or_private_url_check():
    for ok in ("http://127.0.0.1:11434", "http://localhost:11434", "http://192.168.1.20:11434", "http://10.0.0.5"):
        assert is_local_or_private(ok), ok
    for bad in ("https://api.ejemplo.com", "http://8.8.8.8:11434"):
        assert not is_local_or_private(bad), bad


def test_default_config_is_fallback_and_fits_two_minutes():
    cfg = load_council()
    assert cfg.failure_mode == "fallback" and cfg.deadline_s <= 110 and cfg.timeout_s <= cfg.deadline_s
