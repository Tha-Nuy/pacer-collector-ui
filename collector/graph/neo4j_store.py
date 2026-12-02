"""Raise until a real Neo4j driver is configured."""


class NotConfigured(RuntimeError):
    pass


def get_store():
    raise NotConfigured("Neo4j graph store is not configured; use memory_store.")
