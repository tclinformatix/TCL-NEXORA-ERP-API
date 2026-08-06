"""
Tests for the bulk upload / bulk submit engine.

What is tested here, and what deliberately is not
-------------------------------------------------
These tests cover the **engine's** guarantees — the filename contract, the three
parsers, the validation contract, the two-phase flow, document atomicity, resume
safety, executor resolution and file retention — by driving it with throwaway
specs (`support.py`) rather than with the real inventory specs.

That split is intentional. The engine is feature-agnostic by design, so testing it
against a feature would test the feature instead, and every inventory spec needs a
substantial fixture to say anything at all: approved purchase orders, receipts with
QC-accepted stock in a warehouse, budgeted requisition lines, a configured signatory
engine. A fixture that large mostly asserts itself. The ten feature specs were
instead exercised end to end against real seeded data, which is the only way their
rules (issuable ceilings, remaining-quantity caps, company scoping through four
different chains) can be checked honestly.

So: if you change `bulk_operations/`, these tests must pass. If you add or change a
feature spec, run it against real data.
"""
