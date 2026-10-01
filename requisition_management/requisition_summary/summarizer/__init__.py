"""
Daily Site Requisition summarizer.

The pipeline keeps the language model away from anything that has to be exact:

    facts.py      one query per date -> per-item facts with every number pre-formatted
    prompt.py     the instructions and few-shot examples, versioned
    client.py     the model: a hosted one over the OpenAI API, or local Ollama; structured output
    hardware.py   hosted, or where a local model is loaded (GPU / hybrid / CPU) -> safe concurrency
    validator.py  every phrase must carry its own item's figures and no others
    engine.py     fingerprints, bounded concurrency, per-item fallback, DB writes
"""
