"""
``engine_core.ml`` — the ML-readiness seam (NOT IMPLEMENTED YET).

This package holds the adapter interface an ML strategy implements. **No ML
libraries, no trained/loaded artifacts, and no inference are wired** — only the
seam. An ML strategy is selected exactly like a statistical one (a
``ForecastModelRegistry`` row with ``strategy_kind='ml'`` and
``strategy_code='ml:<name>'``); adopting real ML later requires **no schema or API
change** (SDD §12). Until an artifact is registered, the adapter raises a clear
"not implemented" error and the resolver/caller treats the target as having no
available prediction (it never crashes the request path).
"""
