"""Spending limits.

The rule: before any paid call, check that the WORST-CASE cost still fits
under the run's cap. After the call, log what it ACTUALLY cost.

Spending is always read back from usage_log (not kept in a Python
variable), so a resumed run correctly counts what earlier attempts spent.
"""
from __future__ import annotations

from decimal import Decimal

from misinfo import db


class BudgetExceeded(Exception):
    """The next call could push the run over its budget cap."""


class Budget:
    def __init__(self, conn, run_id: int, cap_usd: Decimal, service: str) -> None:
        self.conn = conn
        self.run_id = run_id
        self.cap_usd = cap_usd
        self.service = service

    def spent(self) -> Decimal:
        return db.run_spent(self.conn, self.run_id)

    def ensure_can_spend(self, worst_case_usd: Decimal) -> None:
        spent = self.spent()
        if spent + worst_case_usd > self.cap_usd:
            raise BudgetExceeded(
                f"next call could cost up to ${worst_case_usd:.4f}; "
                f"${spent:.4f} of the ${self.cap_usd:.2f} cap is already spent"
            )

    def record(self, operation: str, units: int, cost_usd: Decimal) -> None:
        db.log_usage(self.conn, self.run_id, self.service, operation, units, cost_usd)

    def record_fetch(self, operation: str, result, platform) -> None:
        """Log a platform call as one row per billed unit type.

        Post reads and user reads have different prices, so adding them
        into one "units" number would make the log meaningless.
        """
        self.record(f"{operation}:post_reads", result.post_reads,
                    result.post_reads * platform.price_per_post_read)
        if result.user_reads:
            self.record(f"{operation}:user_reads", result.user_reads,
                        result.user_reads * platform.price_per_user_read)
