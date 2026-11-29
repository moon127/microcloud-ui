"""Running the alert rules every ``[alerts] interval_seconds`` (D91)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from mcui.alerts.engine import AlertEngine
from mcui.alerts.rules import RULES, Context, evaluate
from mcui.alerts.store import AlertStore
from mcui.config import DEFAULT_THRESHOLDS

if TYPE_CHECKING:
    from mcui.services import Services

log = logging.getLogger(__name__)
THRESHOLDS_KEY = "alerts.thresholds"
DISABLED_KEY = "alerts.disabled"
PRUNE_EVERY = 3600.0


ALWAYS_ON = frozenset({"break_glass"})


class AlertService:
    def __init__(self, services: Services, clock: Callable[[], float] = time.time) -> None:
        self.services, self.clock = services, clock
        self.store = AlertStore(services.store.db, clock)
        self.engine = AlertEngine(self.store, clock)
        self._pruned = 0.0

    def thresholds(self) -> dict[str, tuple[float, float]]:
        """Saved in the app, else the config file, else the defaults."""
        saved = self.services.store.get_setting(THRESHOLDS_KEY) or {}
        cfg = self.services.settings.alerts.thresholds
        out: dict[str, tuple[float, float]] = {}
        for k, v in DEFAULT_THRESHOLDS.items():
            warn, crit = saved.get(k) or cfg.get(k) or v
            out[k] = (float(warn), float(crit))
        return out

    def disabled(self) -> set[str]:
        saved = self.services.store.get_setting(DISABLED_KEY)
        chosen = set(saved if saved is not None else self.services.settings.alerts.disabled)
        # the break-glass account's use is never quiet: its rule can't be switched off (D99)
        return chosen - ALWAYS_ON

    async def run_once(self) -> list[dict[str, Any]]:
        """One round: evaluate every rule, record what changed. Returns the alerts fired."""
        ctx = Context(self.services, self.engine.open_severities(), self.thresholds(), self.clock())
        results = await evaluate(ctx, self.disabled())
        fired = self.engine.apply(results, {n: f for n, (_, f) in RULES.items()}, ctx.unknown)
        await self.notify()
        if self.clock() - self._pruned > PRUNE_EVERY:
            days = self.services.settings.alerts.retention_days
            self.store.prune(days)
            if self.services.notifier is not None:
                self.services.notifier.store.prune(days)
            self._pruned = self.clock()
        for a in fired:
            level = logging.INFO if a["severity"] == "info" else logging.WARNING
            log.log(level, "alert: %s %s: %s", a["severity"], a["key"], a["title"])
        return fired

    async def notify(self) -> None:
        """Queue this round's changes and reminders, and send them in the background
        (D94); a failure here mustn't stop alerting."""
        n = self.services.notifier
        if n is None:
            return
        try:
            n.handle(self.engine.changes)
            n.reminders(list(self.store.open().values()))
            n.kick()
        except Exception:
            log.exception("notifications")
