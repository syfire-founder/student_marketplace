import re

STOP_WORDS = set("a an the i me my need want looking for someone who can is are to of and with near campus please find sell sells offer offers under below cheap best good business businesses service services product products".split())
SYNONYMS = {
    "fix": "repair", "fixes": "repair", "repairs": "repair", "repairing": "repair",
    "phones": "phone", "mobiles": "phone", "mobile": "phone",
    "laptops": "laptop", "computers": "computer", "delivery": "deliver",
    "delivers": "deliver", "delivering": "deliver", "screens": "screen",
}


def search_terms(query):
    words = re.findall(r"[a-z0-9]+", query.lower()[:500])
    return set(SYNONYMS.get(w, w) for w in words if w not in STOP_WORDS and not w.isdigit())


def rank_matches(items, terms, fields):
    if not terms:
        return []
    scored = []
    for item in items:
        score = 0
        for weight, getter in fields:
            value = getter(item) or ""
            words = search_terms(str(value))
            score += weight * len(terms & words)
        if score:
            scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored]


def product_fields():
    return [
        (5, lambda p: p.name), (3, lambda p: p.category.name if p.category_id else ""),
        (2, lambda p: p.description), (2, lambda p: p.business.name),
    ]


def business_fields():
    return [
        (5, lambda b: b.name), (3, lambda b: b.category.name if b.category_id else ""),
        (2, lambda b: b.description),
    ]
