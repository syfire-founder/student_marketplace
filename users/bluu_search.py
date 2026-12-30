import re

STOP_WORDS = set("a an the i me my need want looking for someone who can is are to of and with near campus please find sell sells offer offers under below cheap best good business businesses service services product products".split())
SYNONYMS = {
    "replacement": "replace", "replacements": "replace", "replacing": "replace",
    "replaced": "replace", "eplacement": "replace",
    "repiar": "repair", "reapir": "repair", "fix": "repair", "fixes": "repair", "repairs": "repair", "repairing": "repair",
    "phones": "phone", "mobiles": "phone", "mobile": "phone",
    "laptops": "laptop", "computers": "computer", "delivery": "deliver",
    "delivers": "deliver", "delivering": "deliver", "screens": "screen", "display": "screen", "displays": "screen",
    "notebook": "laptop", "notebooks": "laptop", "laptops": "laptop",
    "handset": "phone", "handsets": "phone", "smartphone": "phone",
    "meals": "food", "meal": "food", "lunch": "food", "dinner": "food", "breakfast": "food",
    "dishes": "food", "dish": "food", "portion": "portion", "portions": "portion",
    "batteries": "battery", "repairer": "repair", "mending": "repair", "mend": "repair",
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
            words = document_terms(str(value))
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


REPAIR_SUBJECTS = {"phone", "laptop", "computer", "tablet", "tv", "screen", "battery"}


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


def query_terms(query):
    """Interpret common problem descriptions while keeping the original subjects."""
    from difflib import get_close_matches
    vocabulary = set(SYNONYMS) | set(SYNONYMS.values()) | REPAIR_SUBJECTS | {
        "charger", "charging", "repair", "replace", "battery", "screen", "phone"
    }
    raw = re.findall(r"[a-z0-9]+", query.lower()[:500])
    corrected = []
    for word in raw:
        if word not in vocabulary and len(word) >= 5:
            match = get_close_matches(word, sorted(vocabulary), n=1, cutoff=0.88)
            if match:
                word = match[0]
        corrected.append(word)
    text = " ".join(corrected)
    terms = search_terms(text)
    if any(w in corrected for w in ("hungry", "starving", "famished")):
        terms -= {"hungry", "starving", "famished", "im", "m", "s"}
        terms.add("food")
    if "food" in terms:
        terms -= {"affordable", "budget", "inexpensive", "low", "cost", "portion", "portions", "servings", "serving"}
    problems = {"cracked", "crack", "broken", "breaks", "faulty", "damaged", "damage"}
    if terms & problems and terms & REPAIR_SUBJECTS:
        terms -= problems
        terms.add("repair")
    if "battery" in terms and any(w in corrected for w in ("drains", "draining", "dies", "dead", "swollen", "weak")):
        terms -= {"drains", "draining", "dies", "dead", "swollen", "weak", "quickly", "fast"}
        terms.add("repair")
    return terms


def food_preferences(query):
    raw = query.lower()[:500]
    words = set(re.findall(r"[a-z]+", raw))
    food = bool(words & {"food", "hungry", "starving", "famished", "meal", "meals", "lunch", "dinner", "breakfast", "rice", "soup", "noodles"})
    if not food:
        return None
    budget = None
    match = re.search(r"(?:under|below|less than|up to|maximum|max|for)\s*(?:₦|gh₵|ghs|ngn|naira|cedis|n)?\s*(\d[\d,]*(?:\.\d+)?)", raw)
    if match:
        from decimal import Decimal
        budget = Decimal(match.group(1).replace(",", ""))
    return {"budget": budget, "affordable": bool(words & {"affordable", "cheap", "cheapest", "budget", "inexpensive"}),
            "portion": bool(words & {"portion", "portions", "serving", "servings"})}


def apply_food_preferences(query, products, businesses):
    prefs = food_preferences(query)
    if not prefs:
        return products, businesses
    products = list(products)
    budget = prefs["budget"]
    if budget is not None:
        products = [p for p in products if p.price is not None and p.price <= budget]
    if prefs["portion"]:
        def has_portion(p):
            words = set(re.findall(r"[a-z]+", " ".join([p.name, p.description or ""]).lower()))
            return bool(words & {"portion", "portions", "serving", "servings", "plate", "plates", "bowl", "bowls"})
        products = [p for p in products if has_portion(p)]
    if prefs["affordable"]:
        products.sort(key=lambda p: (p.price is None, p.price if p.price is not None else 0))
    if budget is not None or prefs["portion"]:
        ids = {p.business_id for p in products}
        businesses = [b for b in businesses if b.pk in ids]
    return products, businesses


FOOD_WORDS = set("jollof rice waakye banku kenkey fufu stew soup yam porridge noodles pasta spaghetti chicken beans salad sandwich burger pizza pastries snacks meals food".split())


def document_terms(text):
    words = search_terms(text)
    if words & FOOD_WORDS:
        words.add("food")
    return words


def request_summary(description):
    terms = query_terms(description)
    if terms == {"food"}:
        return "a meal"
    return "help with “" + description.strip().rstrip(".?!") + "”"
