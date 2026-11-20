from __future__ import annotations

from abc import ABC, abstractmethod

from ..model import Resource


class Connector(ABC):
    """A discovery source. Add a new platform by implementing ``list_resources``.

    Polling is the baseline strategy. Event-driven discovery (webhooks, platform event
    streams) can be added later behind the same interface; comparing the two is one of the
    research questions.
    """

    name: str = "connector"
    api_calls: int = 0  # exposed as a metric: part of the operational-overhead evaluation

    @abstractmethod
    def list_resources(self) -> list[Resource]:
        """Return the complete current inventory. Raise on failure (never return a partial
        list: the engine treats an exception as 'unknown' and keeps the last good state)."""
