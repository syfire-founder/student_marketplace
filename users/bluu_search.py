import re

STOP_WORDS = set("a an the i me my need want looking for someone who can is are to of and with near campus please find sell sells offer offers under below cheap best good business businesses service services product products".split())
SYNONYMS = {
    "replacement": "replace", "replacements": "replace", "replacing": "replace",
    "replaced": "replace", "eplacement": "replace",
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


REPAIR_SUBJECTS = {"phone", "laptop", "computer", "tablet", "tv", "screen"}


def repair_matches(terms, text):
    words = search_terms(text)
    subjects = terms & REPAIR_SUBJECTS
    # A repair request must match the service and the requested device.
    return bool({"repair", "replace"} & words) and (not subjects or subjects.issubset(words))


def filter_repair_results(terms, products, businesses):
    if "repair" not in terms:
        return products, businesses
    services = []
    for p in products:
        category = p.category.name if p.category_id else ""
        explicit_service = repair_matches(terms, p.name)
        if (p.listing_type == "service" or explicit_service) and repair_matches(terms, " ".join([p.name, p.description or "", category])):
            services.append(p)
    service_businesses = {p.business_id for p in services}
    matched_businesses = []
    for b in businesses:
        if b.pk in service_businesses or repair_matches(terms, " ".join([b.name, b.description or "", b.category.name if b.category_id else ""])):
            matched_businesses.append(b)
    return services, matched_businesses
