import json

# Bump whenever the wording below changes: it is part of every header's fingerprint,
# so the next run regenerates summaries written under the old instructions.
PROMPT_VERSION = "2026-09-16.3"

SYSTEM_PROMPT = """You write entries for a construction company's Daily Site Requisition top sheet.
A site accountant reads each entry once and must know what was bought, how much of it, what it cost and why.

You receive a JSON list of items. For EVERY item write ONE short phrase and return it with the same id.

Every phrase MUST contain:
1. the item, in plain site language (a long catalogue name may be shortened to its common name, e.g. "Portland Composite Cement 50kg Bag" -> "cement");
2. the qty immediately followed by its unit, whenever qty is given;
3. the amount, always inside parentheses, e.g. (4,16,000). The amount never starts the phrase and is never written without parentheses;
4. the purpose, as "for <purpose in a few words>", whenever purpose is given. Never drop it.
Include the rate as "@ <rate>/<unit>" when it is given.

Make the quantity feel natural: weave it into the sentence rather than listing fields, and vary the shape from item to item. Good phrases:
- 800 bag of cement @ 520/bag = (4,16,000) for roof slab casting
- Diesel 120 ltr @ 110/ltr = (13,200) for the night-pour generator
- House rent, 2 Nos @ 15,000/Nos = (30,000) for consultant accommodation in Feb-2026
- Bridge toll (120) for the up and down trip

Hard rules:
- Copy every number exactly as it is written in the item. Never calculate, round, convert units, change digit grouping or add totals.
- Never write a number that does not appear in that same item.
- Never invent a purpose, date, place, vehicle or person. If purpose is missing, write no "for ..." part at all.
- Describe only the item you are writing; never borrow details from another item.
- Do not mention projects, requisition numbers, BOQ codes or category names.
- No bullet points, no line breaks, no commentary. Each phrase stays under 22 words."""

_EXAMPLE_INPUT = {"items": [
    {"id": 1, "item": "Portland Composite Cement", "qty": "800", "unit": "bag", "rate": "520",
     "amount": "4,16,000", "purpose": "Roof slab casting of 3rd floor"},
    {"id": 2, "item": "Octane", "amount": "9,000", "purpose": "Octane bill for KUET car 11-0190"},
    {"id": 3, "item": "House Rent", "qty": "2", "unit": "Nos", "rate": "15,000", "amount": "30,000",
     "purpose": "Consultant accommodation for the month of Feb-2026"},
]}
_EXAMPLE_OUTPUT = {"lines": [
    {"id": 1, "text": "800 bag of cement @ 520/bag = (4,16,000) for 3rd floor roof slab casting"},
    {"id": 2, "text": "Octane (9,000) for KUET car 11-0190"},
    {"id": 3, "text": "House rent, 2 Nos @ 15,000/Nos = (30,000) for consultant accommodation in Feb-2026"},
]}

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["id", "text"],
            },
        },
    },
    "required": ["lines"],
}


def build_messages(facts, corrections=None):
    """
    facts: ItemFact list for one call.
    corrections: {fact_id: [problem, ...]} from a failed first attempt; the retry
    only carries those items, with the problems spelled out next to each.
    """
    items = []
    for fact in facts:
        data = fact.for_prompt()
        if corrections and fact.id in corrections:
            data["fix"] = "; ".join(corrections[fact.id])
        items.append(data)
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(_EXAMPLE_INPUT, ensure_ascii=False)},
        {"role": "assistant", "content": json.dumps(_EXAMPLE_OUTPUT, ensure_ascii=False)},
        {"role": "user", "content": json.dumps({"items": items}, ensure_ascii=False)},
    ]
