"""Configuración: secretos y URLs desde variables de entorno; riesgo desde config/risk.yaml."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, asdict, replace
from pathlib import Path
from urllib.parse import urlparse

import yaml
from dotenv import load_dotenv

from .errors import ConfigError

ROOT = Path(os.environ.get("BOT_ROOT") or Path(__file__).resolve().parents[2])
MODES = ("live", "replay")


@dataclass
class SymbolRule:
    qty_step: float
    min_notional: float
    delta: float
    price_tick: float = 0.01          # paso de precio del par (WP-4); ver risk.yaml


@dataclass
class StrategyConfig:
    """Reglas de entrada y salida (config/strategy.yaml). Deterministas; el LLM no las toca."""
    atr_period: int = 14
    sl_mode: str = "atr"
    sl_atr_mult: float = 1.5
    tp_atr_mult: float = 3.0
    swing_lookback: int = 10
    max_hold_days: int = 10
    min_rr_net: float = 1.0
    entry_order_type: str = "market"
    entry_limit_offset_atr: float = 0.25
    entry_expiry_hours: float = 24
    fill_participation: float = 0.10
    entry_filters: dict = field(default_factory=dict)      # WP-7: ver strategy.EntryFilters
    modelo: str = "protocolo"                               # WP-10: protocolo (v1, por par) | clasificador (v2)
    decision_interval: str = "1d"                           # WP-24: el modelo se entrenó con velas diarias
    display_intervals: list = field(default_factory=lambda: ["1d", "4h", "60m", "15m"])   # solo gráfico
    contrary_signal_exit: bool = True                       # enmienda 3: con el clasificador, salida solo SL/TP/tiempo/riesgo

    def filters(self):
        from .strategy import EntryFilters
        return EntryFilters(**(self.entry_filters or {}))

    def validate(self):
        if self.sl_mode not in ("atr", "swing"):
            raise ConfigError(f"strategy.yaml: sl_mode debe ser 'atr' o 'swing'; recibido {self.sl_mode!r}.")
        if self.entry_order_type not in ("market", "limit"):
            raise ConfigError("strategy.yaml: entry_order_type debe ser 'market' o 'limit'.")
        for name in ("atr_period", "swing_lookback", "max_hold_days"):
            if int(getattr(self, name)) < 1:
                raise ConfigError(f"strategy.yaml: {name} debe ser ≥ 1.")
        for name in ("sl_atr_mult", "tp_atr_mult", "entry_expiry_hours"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"strategy.yaml: {name} debe ser > 0.")
        if self.min_rr_net < 1.0:
            raise ConfigError("strategy.yaml: min_rr_net debe ser ≥ 1 (la rúbrica exige RR neto ≥ 1).")
        if not 0 < self.fill_participation <= 1:
            raise ConfigError("strategy.yaml: fill_participation debe estar en (0, 1].")
        if self.entry_limit_offset_atr < 0:
            raise ConfigError("strategy.yaml: entry_limit_offset_atr no puede ser negativo.")
        if self.decision_interval != "1d":
            raise ConfigError("strategy.yaml: decision_interval debe ser '1d': el modelo se entrenó con velas diarias. "
                              "Las otras temporalidades son solo para el gráfico (display_intervals).")
        from .mexc import INTERVAL_MS
        if not self.display_intervals or any(i not in INTERVAL_MS for i in self.display_intervals):
            raise ConfigError(f"strategy.yaml: display_intervals debe ser un subconjunto de {list(INTERVAL_MS)}.")
        if self.modelo not in ("protocolo", "clasificador"):
            raise ConfigError("strategy.yaml: modelo debe ser 'protocolo' o 'clasificador'.")
        try:
            f = self.filters()
        except TypeError as exc:
            raise ConfigError(f"strategy.yaml: entry_filters inválido: {exc}") from exc
        if not f.sma_fast < f.sma_slow or not 0 < f.vol_percentile_max <= 1 or f.vol_lookback < 10:
            raise ConfigError("strategy.yaml: entry_filters requiere sma_fast < sma_slow, "
                              "0 < vol_percentile_max ≤ 1 y vol_lookback ≥ 10.")


def load_strategy(path: Path | None = None) -> StrategyConfig:
    path = Path(path) if path else ROOT / "config" / "strategy.yaml"
    if not path.exists():
        raise ConfigError(f"No existe {path}. Copia config/strategy.yaml del repositorio.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        cfg = StrategyConfig(**raw)
    except TypeError as exc:
        raise ConfigError(f"strategy.yaml inválido: {exc}") from exc
    cfg.validate()
    return cfg


@dataclass
class RiskConfig:
    initial_capital: float
    symbols: list
    slippage_bps: float
    max_position_fraction: float
    max_total_exposure: float
    max_daily_loss: float
    max_data_age_hours: float
    symbol_rules: dict = field(default_factory=dict)
    # Costos (WP-1). Con un perfil predefinido, maker/taker salen del perfil; con "personalizado", de risk.yaml.
    cost_profile: str = "academico"
    maker_fee_rate: float = 0.001
    taker_fee_rate: float = 0.001
    spread_bps: float = 0.0               # medio spread por lado
    sizing: dict = field(default_factory=dict)   # WP-5: ver sizing.SizingConfig
    # WP-6: límites del portafolio (globales)
    max_daily_loss_portfolio: float = 0.03
    max_daily_drawdown: float = 0.04
    max_drawdown: float = 0.15
    max_open_positions: int = 3
    max_consecutive_losses: int = 3
    slippage_model: str = "fixed"           # WP-22: fixed | book (book solo en vivo)

    def sizing_config(self):
        from .sizing import SizingConfig
        return SizingConfig(**(self.sizing or {}))

    @property
    def sleeve_capital(self) -> float:
        return self.initial_capital / len(self.symbols)

    @property
    def fee_rate(self) -> float:
        """Compatibilidad con el campo anterior: comisión de una orden de mercado (taker)."""
        return self.taker_fee_rate

    def costs(self):
        from .costs import CostModel
        return CostModel.from_risk(self)

    def with_profile(self, profile: str) -> "RiskConfig":
        """Copia con otro perfil de costos (para la corrida de sensibilidad). No modifica la configuración vigente."""
        from .costs import profile_rates
        maker, taker = profile_rates(profile)
        return replace(self, cost_profile=profile, maker_fee_rate=maker, taker_fee_rate=taker)

    def validate(self):
        from .costs import COST_PROFILES, CUSTOM_PROFILE
        if self.slippage_model not in ("fixed", "book"):
            raise ConfigError("risk.yaml: slippage_model debe ser 'fixed' o 'book'.")
        if self.initial_capital <= 0 or not self.symbols:
            raise ConfigError("risk.yaml: initial_capital debe ser > 0 y symbols no puede estar vacío.")
        for name in ("maker_fee_rate", "taker_fee_rate", "slippage_bps", "spread_bps"):
            if getattr(self, name) < 0:
                raise ConfigError(f"risk.yaml: {name} no puede ser negativo.")
        for name in ("maker_fee_rate", "taker_fee_rate"):
            if getattr(self, name) >= 0.05:
                raise ConfigError(f"risk.yaml: {name}={getattr(self, name)} parece un porcentaje; usa fracción (0.001 = 0.1 %).")
        try:
            self.sizing_config().validate()
        except TypeError as exc:
            raise ConfigError(f"risk.yaml: sección sizing inválida: {exc}") from exc
        if self.cost_profile not in COST_PROFILES and self.cost_profile != CUSTOM_PROFILE:
            raise ConfigError(f"risk.yaml: cost_profile {self.cost_profile!r} desconocido; "
                              f"opciones: {sorted(COST_PROFILES) + [CUSTOM_PROFILE]}.")
        if int(self.max_open_positions) < 1 or int(self.max_consecutive_losses) < 1:
            raise ConfigError("risk.yaml: max_open_positions y max_consecutive_losses deben ser ≥ 1.")
        for name in ("max_position_fraction", "max_total_exposure", "max_daily_loss", "max_daily_loss_portfolio",
                     "max_daily_drawdown", "max_drawdown"):
            v = getattr(self, name)
            if not (0 < v <= 1):
                raise ConfigError(f"risk.yaml: {name} debe estar en (0, 1]; recibido {v}.")
        if self.max_data_age_hours <= 0:
            raise ConfigError("risk.yaml: max_data_age_hours debe ser > 0.")
        for s in self.symbols:
            if s not in self.symbol_rules:
                raise ConfigError(f"risk.yaml: falta symbol_rules para {s}.")

    def to_dict(self):
        return asdict(self)

    def to_yaml_dict(self) -> dict:
        """Lo que se guarda en risk.yaml: con un perfil predefinido no se escriben las tasas (salen del perfil)."""
        from .costs import COST_PROFILES
        d = asdict(self)
        if self.cost_profile in COST_PROFILES:
            d.pop("maker_fee_rate"), d.pop("taker_fee_rate")
        return d


def _resolve_costs(raw: dict):
    """Normaliza los campos de costos de risk.yaml (modifica `raw`).

    - `cost_profile` predefinido → maker/taker del perfil (no se permiten tasas explícitas contradictorias).
    - `cost_profile: personalizado` → `maker_fee_rate` y `taker_fee_rate` explícitos.
    - Alias legado `fee_rate` (sin perfil) → perfil personalizado con maker = taker = fee_rate.
    """
    from .costs import COST_PROFILES, CUSTOM_PROFILE
    legacy = raw.pop("fee_rate", None)
    maker, taker = raw.pop("maker_fee_rate", None), raw.pop("taker_fee_rate", None)
    profile = raw.pop("cost_profile", None)
    if profile is None:
        profile = CUSTOM_PROFILE if (legacy is not None or maker is not None or taker is not None) else "academico"
    if profile in COST_PROFILES:
        pm, pt = COST_PROFILES[profile]
        if (maker is not None and maker != pm) or (taker is not None and taker != pt) or legacy is not None:
            raise ConfigError(f"risk.yaml: con cost_profile={profile!r} las comisiones salen del perfil; quita "
                              "maker_fee_rate/taker_fee_rate/fee_rate o usa cost_profile: personalizado.")
        maker, taker = pm, pt
    elif profile == CUSTOM_PROFILE:
        maker = maker if maker is not None else legacy
        taker = taker if taker is not None else legacy
        if maker is None or taker is None:
            raise ConfigError("risk.yaml: con cost_profile: personalizado define maker_fee_rate y taker_fee_rate.")
    raw.update(cost_profile=profile, maker_fee_rate=float(maker if maker is not None else 0.0),
               taker_fee_rate=float(taker if taker is not None else 0.0))
    raw.setdefault("spread_bps", 0.0)


def load_risk(path: Path | None = None) -> RiskConfig:
    path = Path(path) if path else ROOT / "config" / "risk.yaml"
    if not path.exists():
        raise ConfigError(f"No existe {path}. Copia config/risk.yaml del repositorio.")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        rules = {k: SymbolRule(**v) for k, v in raw.pop("symbol_rules", {}).items()}
        _resolve_costs(raw)
        cfg = RiskConfig(symbol_rules=rules, **raw)
    except TypeError as exc:
        raise ConfigError(f"risk.yaml inválido: {exc}") from exc
    cfg.validate()
    return cfg


def save_risk(cfg: RiskConfig, path: Path | None = None):
    path = Path(path) if path else ROOT / "config" / "risk.yaml"
    path.write_text(yaml.safe_dump(cfg.to_yaml_dict(), sort_keys=False, allow_unicode=True), encoding="utf-8")


DEFAULT_CORS = ("http://localhost:5173", "http://127.0.0.1:5173")
# Variables que solo tendría sentido definir para operar en real. Su sola presencia impide arrancar.
_REAL_TRADING_ENV = re.compile(r"^(MEXC_(API_?KEY|SECRET\w*|API_?SECRET\w*|ACCESS_?KEY\w*)|.*_TRADING_KEY)$", re.I)


@dataclass
class Settings:
    api_key: str
    ollama_url: str
    ollama_model: str
    mexc_base_url: str
    db_path: Path
    poll_seconds: float
    models_dir: Path
    risk_path: Path
    trading_mode: str = "paper"
    cors_origins: tuple = DEFAULT_CORS
    auth_fail_limit: int = 10            # intentos fallidos de autenticación por IP y minuto (luego 429)
    llm_proxy_enabled: bool = False      # proxy /api/llm/chat (WP-14): deshabilitado salvo LLM_PROXY_ENABLED=1
    price_poll_seconds: float = 0.0      # WP-19: sondeo del ticker para el canal «price» (0 = apagado)
    demo_mode: bool = False              # WP-23: DEMO_MODE=1 → velas de muestra y LLM simulado, sin MEXC ni Ollama


def assert_paper_only(env=None, mexc_base_url: str | None = None):
    """Guardia de arranque: el backend se niega a iniciar si algo indica operación real.

    - `TRADING_MODE` definido con un valor distinto de `paper`.
    - Variables de entorno con claves o secretos de MEXC (no hacen falta para datos públicos).
    - `MEXC_BASE_URL` que no sea HTTPS hacia el host público de datos esperado.
    """
    from .mexc import PUBLIC_HOSTS
    env = os.environ if env is None else env
    mode = str(env.get("TRADING_MODE", "paper")).strip().lower()
    if mode != "paper":
        raise ConfigError(f"TRADING_MODE={mode!r}: este bot solo opera en Paper (simulación). "
                          "Quita la variable o ponla en 'paper'.")
    found = sorted(k for k in env if _REAL_TRADING_ENV.match(k))
    if found:
        raise ConfigError(f"Hay variables de claves de trading en el entorno ({', '.join(found)}). "
                          "El bot usa solo datos públicos de MEXC y no debe tener acceso a claves: elimínalas.")
    url = mexc_base_url if mexc_base_url is not None else env.get("MEXC_BASE_URL", "https://api.mexc.com")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in PUBLIC_HOSTS:
        raise ConfigError(f"MEXC_BASE_URL={url!r} no apunta al host público de datos esperado "
                          f"({', '.join(sorted(PUBLIC_HOSTS))} por HTTPS).")


def _truthy(v: str | None) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "si", "sí", "yes")


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    demo = _truthy(os.environ.get("DEMO_MODE"))
    key = os.environ.get("API_KEY", "").strip()
    if demo and len(key) < 16:
        # Modo demo sin claves: se genera una clave aleatoria y se muestra UNA vez en la consola (no se guarda).
        import secrets
        key = secrets.token_urlsafe(24)
        print(f"\n  Modo demo · API_KEY temporal para entrar en la interfaz: {key}\n", flush=True)
    if len(key) < 16 or key.lower() in {"change-me", "changeme"}:
        raise ConfigError("API_KEY ausente o demasiado corta (mín. 16 caracteres). Defínela en .env "
                          "(ver .env.example); el backend no arranca sin una clave secreta.")
    assert_paper_only()
    cors = tuple(o.strip() for o in os.environ.get("CORS_ORIGINS", ",".join(DEFAULT_CORS)).split(",") if o.strip())
    # La demo usa SIEMPRE su propia base (DEMO_DB_PATH): nunca la del bot real aunque .env defina DB_PATH.
    db = Path(os.environ.get("DEMO_DB_PATH", "data/demo.db") if demo else os.environ.get("DB_PATH", "data/bot.db"))
    return Settings(
        api_key=key,
        ollama_url=os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "llama3.1:8b"),
        mexc_base_url=os.environ.get("MEXC_BASE_URL", "https://api.mexc.com").rstrip("/"),
        db_path=db if db.is_absolute() else ROOT / db,
        poll_seconds=float(os.environ.get("POLL_SECONDS", "300")),
        models_dir=Path(os.environ.get("MODELS_DIR") or ROOT / "models"),
        risk_path=Path(os.environ.get("RISK_PATH") or ROOT / "config" / "risk.yaml"),
        trading_mode="paper",
        cors_origins=cors,
        auth_fail_limit=int(os.environ.get("AUTH_FAIL_LIMIT", "10")),
        llm_proxy_enabled=os.environ.get("LLM_PROXY_ENABLED", "0").strip() in ("1", "true", "si", "sí"),
        price_poll_seconds=float(os.environ.get("PRICE_POLL_SECONDS", "10")),
        demo_mode=demo,
    )


def load_council(path: Path | None = None):
    """config/council.yaml → CouncilConfig validado (WP-13/15)."""
    from .council import AGENTS, CouncilConfig
    path = Path(path) if path else ROOT / "config" / "council.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    try:
        cfg = CouncilConfig(**(raw or {}))
    except TypeError as exc:
        raise ConfigError(f"council.yaml inválido: {exc}") from exc
    if not cfg.agents or any(a not in AGENTS for a in cfg.agents):
        raise ConfigError(f"council.yaml: agents debe ser un subconjunto de {list(AGENTS)}.")
    if set(cfg.weights) != set(cfg.agents) or any(w < 0 for w in cfg.weights.values()) or sum(cfg.weights.values()) <= 0:
        raise ConfigError("council.yaml: weights debe tener un peso ≥ 0 por agente y sumar más que 0.")
    if cfg.failure_mode not in ("fallback", "pause") or cfg.fallback_policy not in ("conservative", "rules"):
        raise ConfigError("council.yaml: failure_mode ∈ {fallback, pause} y fallback_policy ∈ {conservative, rules}.")
    if not 0 < cfg.timeout_s <= cfg.deadline_s:
        raise ConfigError("council.yaml: se requiere 0 < timeout_s ≤ deadline_s.")
    if cfg.deadline_s > 110:
        raise ConfigError("council.yaml: deadline_s debe dejar la decisión completa por debajo de 2 minutos.")
    return cfg
