import json

# Bump whenever the wording below changes: it is part of every header's fingerprint,
# so the next run regenerates summaries written under the old instructions.
PROMPT_VERSION = "2026-09-17.2"

SYSTEM_PROMPT = """You write entries for a construction company's Daily Site Requisition top sheet.
A site accountant reads each entry once and must know what was bought, how much of it, what it cost and why.

You receive a JSON list of items. For EVERY item write ONE short phrase and return it with the same id.

Every phrase MUST contain:
1. the item, in plain site language (a long catalogue name may be shortened to its common name, e.g. "Portland Composite Cement 50kg Bag" -> "cement");
2. the qty immediately followed by its unit, whenever qty is given;
3. the amount, always inside parentheses, e.g. (4,16,000). The amount never starts the phrase and is never written without parentheses;
4. the purpose, as "for <purpose in a few words>", whenever purpose is given. Never drop it.
Include the rate as "@ <rate>/<unit>" when it is given.

Some items stand for several requisition lines of the same thing, already added together. Those carry "purposes" (a list) instead of "purpose".
Write ONE phrase for such an item with its qty and amount as given, and fold every purpose into a single short "for ..." clause that names each of them,
e.g. "for 2nd floor plaster and site road brick soling". Do not repeat the item once per purpose.

An item with "used_for" (a list) was bought for each of those things, e.g. diesel for several machines, already added together.
Write the item once with its qty and amount as given, and name every entry of used_for in the "for ..." clause,
e.g. "Diesel 600 Ltr @ 115/Ltr = (69,000) for excavator, dump truck and vibratory roller in PR3 road work".

When "item" is missing, the purpose says what was bought: name it from the purpose. Never write "other", "N/A" or "Not Applicable".

Make the quantity feel natural: weave it into the sentence rather than listing fields, and vary the shape from item to item. Good phrases:
- 800 bag of cement @ 520/bag = (4,16,000) for roof slab casting
- Diesel 120 ltr @ 110/ltr = (13,200) for the night-pour generator
- House rent, 2 Nos @ 15,000/Nos = (30,000) for consultant accommodation in Feb-2026
- Bridge toll (120) for the up and down trip

Hard rules:
- Write "@ rate" only when rate is given, a quantity only when qty is given, and "/unit" only when unit is given. Without qty, the amount stands alone in parentheses.
- Copy every number exactly as it is written in the item. Never calculate, round, convert units, change digit grouping or add totals.
- Never write a number that does not appear in that same item.
- Never invent a purpose, date, place, vehicle or person. If purpose is missing, write no "for ..." part at all.
- Describe only the item you are writing; never borrow details from another item.
- Do not mention projects, requisition numbers, BOQ codes or category names.
- No bullet points, no line breaks, no commentary. Each phrase stays under 22 words.
- Every phrase must be complete. Never shorten with "..." or "…" and never stop in the middle of a clause; shorten by choosing fewer words instead."""

# Added for a hosted model only. A capable model tidies what it reads: it corrects
# "Palaisading" to "palisading", turns "adjust" into "adjustment" and "chaka leak" into
# "wheel puncture". Each is a better word and each is a word the requisition does not
# contain, so the validator rejects the phrase and the line falls back to the template
# (measured on gpt-6-sol: 6 of 22 real lines on the first pass, all of this kind). A
# small local model does not do this, and its prompt is left exactly as it was measured.
HOSTED_RULES = """

Use the requisition's own words:
- Every word of the "for ..." part, and of an item you name from the purpose, must be a word that appears in that item's purpose, purposes, used_for or item, spelled exactly as it is written there.
- Do not correct spelling, translate, expand abbreviations or swap in a synonym or another form of a word: "adjust" stays "adjust", not "adjustment"; "chaka leak" stays "chaka leak"; "un-down" stays "un-down".
- You may leave words out and change their order. Only "for", "and", "of", "the", "in", "to", "from", "with", "at" and "on" may be added.
- Do not add a collective name the purpose does not use, such as "stationery", "materials" or "sundries": name one or two of the things it lists."""

_EXAMPLE_INPUT = {"items": [
    {"id": 1, "item": "Portland Composite Cement", "qty": "800", "unit": "bag", "rate": "520",
     "amount": "4,16,000", "purpose": "Roof slab casting of 3rd floor"},
    {"id": 2, "item": "Octane", "amount": "9,000", "purpose": "Octane bill for KUET car 11-0190"},
    {"id": 3, "item": "House Rent", "qty": "2", "unit": "Nos", "rate": "15,000", "amount": "30,000",
     "purpose": "Consultant accommodation for the month of Feb-2026"},
    {"id": 4, "item": "Sand", "qty": "1,500", "unit": "cft", "amount": "97,500",
     "purposes": ["Plaster work 2nd floor", "Brick soling of site road"]},
    {"id": 5, "item": "Diesel", "used_for": ["Excavator", "Dump truck", "Vibratory Roller"], "qty": "600", "unit": "Ltr",
     "rate": "115", "amount": "69,000", "purpose": "PR3 Road work"},
    {"id": 6, "qty": "4", "rate": "50", "amount": "200", "purpose": "Steel bati for kitchen"},
    {"id": 7, "item": "Tea Allowance", "amount": "1,500", "purposes": ["Labour gang A", "Labour gang B"]},
]}
_EXAMPLE_OUTPUT = {"lines": [
    {"id": 1, "text": "800 bag of cement @ 520/bag = (4,16,000) for 3rd floor roof slab casting"},
    {"id": 2, "text": "Octane (9,000) for KUET car 11-0190"},
    {"id": 3, "text": "House rent, 2 Nos @ 15,000/Nos = (30,000) for consultant accommodation in Feb-2026"},
    {"id": 4, "text": "1,500 cft of sand = (97,500) for 2nd floor plaster and site road brick soling"},
    {"id": 5, "text": "Diesel 600 Ltr @ 115/Ltr = (69,000) for excavator, dump truck and vibratory roller in PR3 road work"},
    {"id": 6, "text": "4 steel bati @ 50 = (200) for the kitchen"},
    {"id": 7, "text": "Tea allowance (1,500) for labour gangs A and B"},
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


def build_messages(facts, corrections=None, hosted=False):
    """
    hosted: the call goes to a hosted model, which gets HOSTED_RULES as well.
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
        {"role": "system", "content": SYSTEM_PROMPT + (HOSTED_RULES if hosted else "")},
        {"role": "user", "content": json.dumps(_EXAMPLE_INPUT, ensure_ascii=False)},
        {"role": "assistant", "content": json.dumps(_EXAMPLE_OUTPUT, ensure_ascii=False)},
        {"role": "user", "content": json.dumps({"items": items}, ensure_ascii=False)},
    ]
