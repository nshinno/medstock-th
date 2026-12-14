"""Deterministic tiered query generation, deduplication, and match classification.

Designed strictly without LLM involvement so pharmacy lookups remain fast,
reproducible, and safe against silent formulation conflation (e.g., never
treating ``BETNOVATE`` and ``BETNOVATE-N`` as identical).
"""
import re

# Pack-size, volume, weight, strength, and parenthetical annotations stripped in Tier 2.
SIZE_PACK_RE = re.compile(
    r"\([^)]*\)"
    r"|\b\d+(?:\.\d+)?\s*(?:x\s*\d+(?:\.\d+)?)\s*(?:'?s|tabs?|caps?|ml|mg|g|gm|mcg|iu)?\b"
    r"|\b\d+(?:\.\d+)?\s*(?:ml|mg|mcg|gm|g|kg|l|iu|%|'s|s\.|tabs?|tablets?|caps?|capsules?)\b\.?",
    re.I,
)

# Common dosage-form descriptors stripped in secondary Tier 2 step.
DOSAGE_FORMS_RE = re.compile(
    r"\b(?:cream|syrup|tablet|tablets|tab|tabs|capsule|capsules|cap|caps|"
    r"susp|suspension|inhaler|gel|ointment|oint|lotion|drops?|solution|sol|"
    r"spray|powder|cleanser|liquid|patch|injection|inj|eye\s*drops?|ear\s*drops?)\b\.?",
    re.I,
)

# Normalized token extractor preserving hyphenated drug variants (e.g., betnovate-n) and units (15g).
TOKEN_RE = re.compile(r"[a-z0-9\u0e00-\u0e7f]+(?:-[a-z0-9\u0e00-\u0e7f]+)*", re.I)
# Trailing punctuation cleanup.
TRAIL_PUNCT_RE = re.compile(r"[.,;:]+$")
# Standalone noise words ignored during match classification.
STOP_WORDS = {"for", "with", "and", "the", "in", "of"}


def _clean_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_edge_punct(text: str) -> str:
    tokens = [TRAIL_PUNCT_RE.sub("", t).strip(".,;:") for t in _clean_spaces(text).split()]
    return _clean_spaces(" ".join(t for t in tokens if t))


def build_search_tiers(raw_query: str) -> list[str]:
    """Generate ordered, deduplicated fallback search queries from ``raw_query``.

    Tier 1: Exact cleaned user input.
    Tier 2: Punctuation, pack-size/volume/strength, and dosage-form stripped variants.
    Tier 3: Core brand/drug stem (splitting hyphenated or multi-word names).
    """
    tier1 = _clean_spaces(raw_query)
    if not tier1:
        return []

    tiers: list[str] = []
    seen: set[str] = set()

    def _push(q: str) -> None:
        cleaned = _clean_spaces(q)
        key = cleaned.lower()
        if len(cleaned) >= 2 and key not in seen:
            seen.add(key)
            tiers.append(cleaned)

    # Tier 1: Exact cleaned input
    _push(tier1)

    # Tier 2a: Strip punctuation + pack/volume/strength units (keeps dosage form)
    no_size = _strip_edge_punct(SIZE_PACK_RE.sub(" ", tier1))
    _push(no_size)

    # Tier 2b: Also strip dosage form words (keeps hyphenated formulation like BETNOVATE-N)
    no_form = _strip_edge_punct(DOSAGE_FORMS_RE.sub(" ", no_size))
    _push(no_form)

    # Tier 3: Core brand/drug stem (first root token split on whitespace or hyphen)
    base = no_form or no_size or tier1
    first_word = base.split()[0] if base.split() else ""
    if first_word:
        _push(first_word)
        stem = first_word.split("-")[0]
        _push(stem)

    return tiers


def _norm_str(val: str) -> str:
    return _clean_spaces(val or "").lower()


def dedup_key(shop_id: str, row: dict) -> tuple[str, str, str, str, str]:
    """Build a deterministic composite deduplication key for a parsed supplier row."""
    title = re.sub(r"[^a-z0-9\u0e00-\u0e7f]+", " ", _norm_str(row.get("raw_item", ""))).strip()
    unit = _norm_str(row.get("unit", ""))
    price = _norm_str(row.get("price", ""))
    expiry_or_lot = _norm_str(row.get("expiry", "")) or _norm_str(row.get("lot", ""))
    return (_norm_str(shop_id), title, unit, price, expiry_or_lot)


def _extract_sig_tokens(text: str) -> list[str]:
    """Extract normalized alphanumeric/Thai tokens (preserving hyphenated forms like betnovate-n)."""
    # Normalize compact unit spacing like "15 g" -> "15g", "60 ml" -> "60ml", "500 mg" -> "500mg"
    compact = re.sub(r"\b(\d+(?:\.\d+)?)\s+(ml|mg|mcg|gm|g|kg|iu)\b", r"\1\2", text, flags=re.I)
    compact = compact.replace("gm", "g")
    tokens = [t.lower() for t in TOKEN_RE.findall(compact)]
    return [t for t in tokens if len(t) >= 2 and t not in STOP_WORDS]


def is_relevant(raw_query: str, raw_item: str, full_raw: str = "") -> bool:
    """Return True if the listing actually mentions the core brand/drug stem of ``raw_query``.

    Guards against portals (such as Forte 2022 Korat) that return their unfiltered default
    catalog when a search term has zero hits.
    """
    tiers = build_search_tiers(raw_query)
    if not tiers:
        return True
    # Core stem is the shortest/last tier (e.g. 'zam-buk' -> 'zam', 'betnovate-n' -> 'betnovate').
    core = tiers[-1].lower()
    # Also include the first full token before any hyphen split (e.g. 'zam-buk').
    first_word = tiers[0].split()[0].strip(".,;:").lower()
    hay = f"{raw_item} {full_raw}".lower()
    hay_compact = re.sub(r"[^a-z0-9\u0e00-\u0e7f]+", "", hay)
    core_compact = re.sub(r"[^a-z0-9\u0e00-\u0e7f]+", "", core)
    first_compact = re.sub(r"[^a-z0-9\u0e00-\u0e7f]+", "", first_word)

    if len(core_compact) >= 3 and core_compact in hay_compact:
        return True
    if len(first_compact) >= 3 and first_compact in hay_compact:
        return True
    return False


def classify_match(raw_query: str, raw_item: str, full_raw: str = "") -> str:
    """Classify a listing as ``exact_match`` or ``variant_match`` against ``raw_query``.

    Every significant token in ``raw_query`` (brand/formulation suffix such as ``-n``,
    dosage form, and strength/volume) must match the listing text to earn ``exact_match``.
    """
    q_tokens = _extract_sig_tokens(raw_query)
    if not q_tokens:
        return "exact_match"

    haystack_text = f"{raw_item} {full_raw}"
    hay_tokens = set(_extract_sig_tokens(haystack_text))
    hay_compact = re.sub(r"\s+", "", haystack_text.lower()).replace("gm", "g")

    for tok in q_tokens:
        # Hyphenated formulation (e.g. 'betnovate-n') must match with its suffix intact.
        if "-" in tok:
            if tok not in hay_tokens and tok not in hay_compact:
                return "variant_match"
            continue

        # Exact token match or compact unit match (e.g. '15g' inside '15g.' or '15gm').
        if tok in hay_tokens:
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?(?:ml|mg|mcg|g|kg|iu)", tok):
            if re.search(rf"(?<![0-9]){re.escape(tok)}(?![a-z0-9])", hay_compact):
                continue
            return "variant_match"

        # Non-hyphenated root must not falsely match a hyphenated different formulation (e.g. betnovate vs betnovate-n)
        if any(ht.startswith(f"{tok}-") for ht in hay_tokens):
            return "variant_match"
        if tok not in hay_compact:
            return "variant_match"

    return "exact_match"
