"""
Daily Site Requisition summarizer.

The pipeline keeps the language model away from anything that has to be exact:

    facts.py      one query per date -> per-item facts with every number pre-formatted
    prompt.py     the instructions and few-shot examples, versioned
    client.py     Ollama native /api/chat with structured (JSON schema) output
    hardware.py   where the model is loaded (GPU / hybrid / CPU) -> safe concurrency
    validator.py  every phrase must carry its own item's figures and no others
    engine.py     fingerprints, bounded concurrency, per-item fallback, DB writes
"""
