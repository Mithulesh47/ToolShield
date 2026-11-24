"""Shared interface for gateway enforcement strategies.

Every strategy is a pure decision function. It receives a proposal together
with the mandatory baseline evaluation and returns a typed
:class:`~backend.app.schemas.gateway.GatewayResponse`. Strategies never execute
tools, never mutate the proposal or dataset, and can never turn a baseline
denial into an allowance.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ...schemas import EnforcementStrategy, GatewayResponse, ToolProposal
from ..baseline import BaselineResult

__all__ = ["Strategy"]


@runtime_checkable
class Strategy(Protocol):
    """Structural contract implemented by every enforcement strategy."""

    strategy: EnforcementStrategy

    def evaluate(
        self, proposal: ToolProposal, baseline: BaselineResult
    ) -> GatewayResponse:
        """Decide what the gateway should do for ``proposal``.

        ``baseline`` is the already-computed mandatory baseline result for the
        same proposal. Implementations must fail closed when it is missing,
        malformed, or does not correspond to the proposal.
        """

        ...
