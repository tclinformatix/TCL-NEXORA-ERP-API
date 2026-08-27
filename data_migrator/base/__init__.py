"""Shared machinery for every KGeCom → Nexora module migrator."""
from .hashing import hash_payload, hash_row, normalise
from .mapping_store import MappingStore
from .reporting import render_latest, render_run, summarise_run
from .upsert_migrator import MigrationRunContext, SkipRow, UpsertMigrator

__all__ = [
    'UpsertMigrator',
    'MigrationRunContext',
    'SkipRow',
    'MappingStore',
    'hash_row',
    'hash_payload',
    'normalise',
    'summarise_run',
    'render_run',
    'render_latest',
]
