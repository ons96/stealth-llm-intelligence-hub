"""Stealth LLM Intelligence Hub.

Autonomous discovery, identity tracking and zero-cost benchmarking of
stealth / anonymous LLMs.

Design constraints (hard-coded, see sleuth/freeguard.py):
  * FREE_ONLY: no paid inference, ever.
  * No network inference during discovery.
  * Benchmarking requires an explicit, per-run authorization token.
"""

__version__ = "1.0.0"
