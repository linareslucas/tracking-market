"""Connector registry."""

from veille.connectors.base import Connector, NormalizedNotice, RawItem, RawPayload
from veille.connectors.boamp import BoampConnector
from veille.connectors.dummy import DummyConnector

REGISTRY: dict[str, type[Connector]] = {
    BoampConnector.name: BoampConnector,
    DummyConnector.name: DummyConnector,
}


def get_connector(name: str) -> Connector:
    try:
        return REGISTRY[name]()
    except KeyError:
        raise KeyError(f"unknown connector {name!r}; known: {sorted(REGISTRY)}") from None


__all__ = ["REGISTRY", "Connector", "NormalizedNotice", "RawItem", "RawPayload", "get_connector"]
