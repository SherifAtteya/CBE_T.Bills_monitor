
import os
import re
import json
import hashlib
from datetime import datetime, date, timezone, timedelta
from decimal import Decimal, InvalidOperation
from google import genai

# =========================================================
# CONFIGURATION
# =========================================================

MODEL = "gemini-3.5-flash-lite"
STATE_FILE = "last_result.json"
SCHEMA_VERSION = 3

# An announcement issue date earlier than the trusted previous
# issue date by more than this period is flagged for verification.
ISSUE_DATE_CONFLICT_THRESHOLD_DAYS = 365

SOURCES = {
    "t_bills": "https://www.cbe.org.eg/en/auctions/egp-t-bills",
    "bonds_fixed": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-fixed-coupon",
    "bonds_frn": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-frn",
    "bonds_zero": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-zero-coupon",
    "sukuk_fixed": "https://www.cbe.org.eg/en/auctions/egp-fixed-sukuk",
    "sukuk_floating": "https://www.cbe.org.eg/en/auctions/egp-floating-sukuk",
}

PRODUCT_NAMES = {
    "t_bills": "EGP Treasury Bills",
    "bonds_fixed": "EGP Treasury Bonds - Fixed Coupon",
    "bonds_frn": "EGP Treasury Bonds - Floating Rate Notes",
    "bonds_zero": "EGP Treasury Bonds - Zero Coupon",
    "sukuk_fixed": "EGP Fixed Sukuk",
    "sukuk_floating": "EGP Floating Sukuk",
}

# =========================================================
# BASIC HELPERS
# =========================================================

def now_utc():
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def clean_text(value):
    if value is None:
        return None

    value = str(value).strip()

    if not value or value.lower() in {
        "none", "null", "n/a", "na", "-", "unknown"
    }:
        return None

    return value


def normalize_boolean(value):
    if isinstance(value, bool):
        return value

    if value is None:
        return False

    if isinstance(value, (int, float)):
        return value != 0

    value = str(value).strip().lower()

    return value in {"true", "yes", "1", "y"}


def normalize_date(value):
    value = clean_text(value)

    if not value:
        return None

    value = re.sub(
        r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)[, ]+",
        "",
        value,
        flags=re.IGNORECASE,
    )

    formats = [
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
        "%B %d, %Y",
        "%b %d, %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass

    match = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", value)

    if match:
        try:
            return date(
                int(match.group(3)),
                int(match.group(2)),
                int(match.group(1)),
            ).isoformat()
        except ValueError:
            pass

    return value


def decimal_value(value):
    if value is None or isinstance(value, bool):
        return None

    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None

    value = str(value).strip()

    if not value or value.lower() in {
        "none", "null", "n/a", "na", "-"
    }:
        return None

    value = value.replace(",", "").replace("%", "").strip()

    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def decimal_string(value):
    number = decimal_value(value)

    if number is None:
        return None

    return format(number, "f")


def normalize_amount_to_mio(value, already_mio=False):
    number = decimal_value(value)

    if number is None:
        return None

    if already_mio:
        return decimal_string(number)

    if abs(number) >= Decimal("1000000"):
        number = number / Decimal("1000000")

    return decimal_string(number)


def normalize_isin(value):
    value = clean_text(value)

    return value.upper().replace(" ", "") if value else None


def make_hash(value):
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:16]


def first_value(record, names):
    for name in names:
        if name in record and record[name] is not None:
            value = clean_text(record[name])

            if value is not None:
                return record[name]

    return None


def normalize_common_fields(record):
    record = dict(record or {})

    for key in [
        "auction_round_date",
        "auction_date",
        "submission_deadline",
        "issue_date",
        "maturity_date",
        "matched_result_auction_date",
        "reopening_previous_result_date",
    ]:
        if key in record:
            record[key] = normalize_date(record.get(key))

    if "isin" in record:
        record["isin"] = normalize_isin(record.get("isin"))

    if "tenor" in record:
        record["tenor"] = clean_text(record.get("tenor"))

    return record


# =========================================================
# RECORD NORMALIZATION
# =========================================================

def normalize_announcement(raw):
    raw = normalize_common_fields(raw)

    result = dict(raw)

    result["announced_amount_mio"] = normalize_amount_to_mio(
        first_value(raw, [
            "announced_amount_mio",
            "announced_amount",
            "required_amount_mio",
            "required_amount",
        ]),
        already_mio=(
            "announced_amount_mio" in raw
            or "required_amount_mio" in raw
        ),
    )

    result["auction_round_date"] = normalize_date(
        first_value(raw, ["auction_round_date"])
        or first_value(raw, ["submission_deadline"])
        or first_value(raw, ["auction_date"])
    )

    result["auction_date"] = normalize_date(
        raw.get("auction_date")
    )

    result["submission_deadline"] = normalize_date(
        raw.get("submission_deadline")
    )

    result["issue_date"] = normalize_date(raw.get("issue_date"))
    result["maturity_date"] = normalize_date(raw.get("maturity_date"))
    result["isin"] = normalize_isin(raw.get("isin"))

    for key in [
        "coupon",
        "benchmark",
        "indicative_spread",
        "return_rate",
        "return_formula",
        "reopening_evidence",
    ]:
        result[key] = clean_text(raw.get(key))

    # Preserve the difference between explicit false,
    # explicit true, and missing information.
    if (
        "reopening_candidate" in raw
        and raw.get("reopening_candidate") is not None
    ):
        result["reopening_candidate"] = normalize_boolean(
            raw.get("reopening_candidate")
        )
    else:
        result["reopening_candidate"] = None

    result["status"] = "Awaiting Results"

    return result


def normalize_result(raw):
    raw = normalize_common_fields(raw)

    result = dict(raw)

    amount_fields = {
        "required_amount_mio": [
            "required_amount_mio",
            "required_amount",
        ],
        "submitted_amount_mio": [
            "submitted_amount_mio",
            "submitted_amount",
        ],
        "accepted_amount_mio": [
            "accepted_amount_mio",
            "accepted_amount",
        ],
    }

    for target, aliases in amount_fields.items():
        source = first_value(raw, aliases)

        already_mio = any(
            name.endswith("_mio")
            and name in raw
            and raw[name] is not None
            for name in aliases
        )

        result[target] = normalize_amount_to_mio(
            source,
            already_mio=already_mio,
        )

    numeric_aliases = {
        "accepted_min_yield": [
            "accepted_min_yield",
            "accepted_min",
        ],
        "accepted_max_yield": [
            "accepted_max_yield",
            "accepted_max",
        ],
        "accepted_weighted_avg_yield": [
            "accepted_weighted_avg_yield",
            "accepted_avg",
        ],
        "submitted_number_of_bids": [
            "submitted_number_of_bids",
            "submitted_bids",
        ],
        "accepted_number_of_bids": [
            "accepted_number_of_bids",
            "accepted_bids",
        ],
    }

    for target, aliases in numeric_aliases.items():
        result[target] = decimal_string(first_value(raw, aliases))

    result["auction_date"] = normalize_date(
        first_value(raw, ["auction_date"])
    )

    result["issue_date"] = normalize_date(raw.get("issue_date"))
    result["maturity_date"] = normalize_date(raw.get("maturity_date"))
    result["isin"] = normalize_isin(raw.get("isin"))

    for key in [
        "coupon",
        "benchmark",
        "spread",
        "coupon_at_issuance",
        "return_rate",
        "return_formula",
    ]:
        result[key] = clean_text(raw.get(key))

    return result


# =========================================================
# RECORD MATCHING AND MERGING
# =========================================================

def announcement_match(a, b):
    isin_a = a.get("isin")
    isin_b = b.get("isin")

    if not isin_a or not isin_b or isin_a != isin_b:
        return False

    round_a = a.get("auction_round_date")
    round_b = b.get("auction_round_date")

    if round_a and round_b:
        return round_a == round_b

    issue_a = a.get("issue_date")
    issue_b = b.get("issue_date")

    maturity_a = a.get("maturity_date")
    maturity_b = b.get("maturity_date")

    if issue_a and issue_b and issue_a != issue_b:
        return False

    if maturity_a and maturity_b and maturity_a != maturity_b:
        return False

    if issue_a and issue_b and issue_a == issue_b:
        return True

    if maturity_a and maturity_b and maturity_a == maturity_b:
        return True

    return False


def result_match(a, b):
    isin_a = a.get("isin")
    isin_b = b.get("isin")

    date_a = a.get("auction_date")
    date_b = b.get("auction_date")

    if not isin_a or not isin_b:
        return False

    if not date_a or not date_b:
        return False

    return isin_a == isin_b and date_a == date_b


def merge_fields(old, new):
    merged = dict(old)

    for key, value in new.items():
        if value is None:
            continue

        if isinstance(value, str) and not value.strip():
            continue

        if key == "status":
            continue

        # Preserve an existing trusted issue date.
        # A flagged conflict has issue_date=None, so a later
        # verified date can be accepted.
        if key == "issue_date":
            if merged.get("issue_date"):
                continue

        if key == "reopening_candidate":
            merged[key] = normalize_boolean(value)
            continue

        merged[key] = value

    return merged


def merge_record_list(existing, incoming, matcher, normalizer):
    output = []

    def add_or_merge(item):
        if not isinstance(item, dict):
            return

        new_record = normalizer(item)

        matched_index = None

        for index, old_record in enumerate(output):
            if matcher(old_record, new_record):
                matched_index = index
                break

        if matched_index is None:
            output.append(new_record)
        else:
            output[matched_index] = merge_fields(
                output[matched_index],
                new_record,
            )

    for item in existing or []:
        add_or_merge(item)

    for item in incoming or []:
        add_or_merge(item)

    return output


# =========================================================
# STATE MIGRATION
# =========================================================

def empty_product():
    return {
        "announcements": [],
        "results": [],
    }


def ensure_products(state):
    products = state.get("products")

    if not isinstance(products, dict):
        products = {}

    for product_key in SOURCES:
        if not isinstance(products.get(product_key), dict):
            products[product_key] = empty_product()

        products[product_key].setdefault("announcements", [])
        products[product_key].setdefault("results", [])

    state["products"] = products


def extract_legacy_sources(snapshot):
    if not isinstance(snapshot, dict):
        return {}

    if isinstance(snapshot.get("sources"), dict):
        return snapshot["sources"]

    if any(key in snapshot for key in SOURCES):
        return snapshot

    return {}


def migrate_snapshot_into_products(state, snapshot):
    legacy_sources = extract_legacy_sources(snapshot)

    for product_key in SOURCES:
        old_product = legacy_sources.get(product_key)

        if not isinstance(old_product, dict):
            continue

        target = state["products"][product_key]

        target["announcements"] = merge_record_list(
            target["announcements"],
            old_product.get("announcements", []),
            announcement_match,
            normalize_announcement,
        )

        target["results"] = merge_record_list(
            target["results"],
            old_product.get("results", []),
            result_match,
            normalize_result,
        )


def migrate_products_into_state(state, old_products):
    if not isinstance(old_products, dict):
        return

    for product_key in SOURCES:
        old_product = old_products.get(product_key)

        if not isinstance(old_product, dict):
            continue

        target = state["products"][product_key]

        target["announcements"] = merge_record_list(
            target["announcements"],
            old_product.get("announcements", []),
            announcement_match,
            normalize_announcement,
        )

        target["results"] = merge_record_list(
            target["results"],
            old_product.get("results", []),
            result_match,
            normalize_result,
        )


def load_state():
    if not os.path.exists(STATE_FILE):
        state = {
            "schema_version": SCHEMA_VERSION,
            "created_at": now_utc(),
            "updated_at": now_utc(),
            "legacy_snapshots": [],
            "products": {},
        }

        ensure_products(state)
        return state

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        old_state = json.load(file)

    if not isinstance(old_state, dict):
        old_state = {}

    legacy_snapshots = old_state.get("legacy_snapshots", [])

    if not isinstance(legacy_snapshots, list):
        legacy_snapshots = []

    state = {
        "schema_version": SCHEMA_VERSION,
        "created_at": old_state.get("created_at", now_utc()),
        "updated_at": old_state.get("updated_at", now_utc()),
        "legacy_snapshots": legacy_snapshots,
        "products": {},
    }

    ensure_products(state)

    for snapshot in state["legacy_snapshots"]:
        migrate_snapshot_into_products(state, snapshot)

    migrate_products_into_state(
        state,
        old_state.get("products", {}),
    )

    migrate_snapshot_into_products(state, old_state)

    return state


# =========================================================
# GEMINI EXTRACTION
# =========================================================

def build_prompt():
    source_list = "\n".join(
        f"- {key}: {url}" for key, url in SOURCES.items()
    )

    return f"""
You are extracting official Egyptian Central Bank auction data.

Read all six official URLs below using URL Context.
Use the actual information published on the CBE pages.
Do not use memory or guess missing values.

OFFICIAL SOURCES:
{source_list}

Return ONLY valid JSON. No Markdown and no commentary.

Required top-level structure:
{{
  "page_last_updated": "date or null",
  "products": {{
    "t_bills": {{"announcements": [], "results": []}},
    "bonds_fixed": {{"announcements": [], "results": []}},
    "bonds_frn": {{"announcements": [], "results": []}},
    "bonds_zero": {{"announcements": [], "results": []}},
    "sukuk_fixed": {{"announcements": [], "results": []}},
    "sukuk_floating": {{"announcements": [], "results": []}}
  }}
}}

For EVERY announcement, extract:
isin, tenor, auction_round_date, auction_date, submission_deadline,
issue_date, maturity_date, announced_amount_mio, coupon, benchmark,
indicative_spread, return_rate, return_formula, reopening_candidate,
reopening_evidence.

For EVERY result, extract:
isin, tenor, auction_date, issue_date, maturity_date,
required_amount_mio, submitted_amount_mio, accepted_amount_mio,
accepted_min_yield, accepted_max_yield,
accepted_weighted_avg_yield,
submitted_number_of_bids, accepted_number_of_bids,
coupon, benchmark, spread, coupon_at_issuance,
return_rate, return_formula.

IMPORTANT ANNOUNCEMENT DATE RULES:

1. Keep auction_round_date, auction_date, and submission_deadline
   as three separate fields.

2. auction_round_date identifies the announcement's auction round.
   If the CBE announcement does not explicitly provide a separate
   auction_round_date, use its published submission_deadline as the
   operational auction_round_date.

3. This fallback is ONLY for auction_round_date.
   Never copy submission_deadline into auction_date.

4. auction_date must represent an actual auction date only when
   explicitly published by the CBE.

5. Never assume that submission_deadline is an actual result date.

6. Do not leave auction_round_date null when a valid
   submission_deadline is published.

7. Use YYYY-MM-DD dates whenever possible.

8. Do not invent dates.

IMPORTANT ISSUE DATE VERIFICATION RULES:

1. Extract issue_date only from the actual CBE source.

2. For a reopening, the issue_date may differ from the original
   issue's issue_date. Do not automatically copy the old date.

3. However, if the same ISIN and maturity date have a previous
   published result with a later issue_date than the newly announced
   issue_date by more than one year, carefully recheck the CBE page.

4. Do not silently replace the newly reported date with the old date.

5. If the CBE page does not clearly establish the new issue_date,
   return null rather than guessing.

6. Do not invent an issue_date from the auction date,
   submission deadline, or maturity date.

IMPORTANT REOPENING RULES:

1. Treasury bonds of all types may be reopenings of existing issues.

2. Fixed and floating sovereign sukuk may be reopenings.

3. Treasury bills may be reopenings only for 364-day bills.

4. A reopening may retain the same ISIN and maturity date as an
   earlier issue, while having a new submission deadline,
   auction round, and issue date.

5. Do not treat a previous result as the result of a new round.

6. If the current announcement has the same ISIN and maturity date
   as an earlier published result, and the earlier result's
   auction_date is before the new auction_round_date, set
   reopening_candidate to true.

7. Otherwise set reopening_candidate to false unless the CBE
   explicitly identifies it as a reopening.

8. reopening_evidence must contain a short explanation based on
   explicit wording on the CBE page ONLY when the CBE explicitly
   identifies the announcement as a reopening.
   Otherwise use null.

9. Never set reopening_candidate to true merely because the
   instrument type is eligible for reopening.

10. Do not merge two separate announcements just because they have
    the same ISIN or maturity date. Their auction rounds must
    remain separate.

IMPORTANT RESULT MATCHING RULES:

1. A result belongs to a round only when its actual auction_date
   matches that round's date.

2. Never match a result to a new announcement merely because the
   ISIN, tenor, or maturity date is the same.

3. A historical result is not a current result.

4. Keep historical results in the results array.

IMPORTANT AMOUNT RULES:

1. Every monetary amount field ending in _mio MUST be expressed
   in Mio EGP.

2. If the source gives full EGP, divide by 1,000,000.

3. Preserve decimals when converting.

4. Do not put full EGP in a field ending in _mio.

5. If the amount is unavailable, use null.

IMPORTANT PRODUCT RULES:

1. Fixed coupon bonds: keep coupon separate from yield.

2. FRN: keep benchmark, spread, and coupon_at_issuance separate.

3. Zero coupon bonds: do not invent a coupon.

4. Fixed sukuk: extract return_rate.

5. Floating sukuk: extract return_rate and return_formula if published.

6. Do not mix coupon, yield, and sukuk return.

IMPORTANT HISTORY AND STATUS RULES:

1. Include currently published announcements and results.

2. Do not invent a result for an announcement.

3. Do not classify an announcement as Cancelled.

4. Do not treat an empty results page as proof of cancellation.

5. Do not mistake a historical result for a current auction.

6. Return all available historical results shown on the official pages
   when they are relevant to identifying previous issues.

Use null for unavailable fields and empty arrays when no records
are published.
"""


def extract_json(text):
    if not text:
        raise ValueError("Gemini returned an empty response.")

    text = text.strip()

    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")

    if start < 0 or end < start:
        raise ValueError(
            "Gemini response does not contain a JSON object."
        )

    return json.loads(text[start:end + 1])


def get_gemini_data():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    client = genai.Client(api_key=api_key)

    print("Requesting all six CBE auction sources from Gemini...")

    response = client.interactions.create(
        model=MODEL,
        input=build_prompt(),
        tools=[{"type": "url_context"}],
        store=False,
    )

    output_text = getattr(response, "output_text", None)

    if not output_text:
        raise ValueError("Gemini did not return output_text.")

    data = extract_json(output_text)

    if not isinstance(data.get("products"), dict):
        raise ValueError(
            "Gemini response is missing the products object."
        )

    return data


# =========================================================
# AUCTION STATUS AND REOPENING
# =========================================================

def find_previous_reopening(product_key, announcement, results):
    isin = announcement.get("isin")
    maturity = announcement.get("maturity_date")
    round_date = announcement.get("auction_round_date")

    if not isin or not maturity or not round_date:
        return None

    if product_key == "t_bills":
        tenor = (announcement.get("tenor") or "").lower()

        if "364" not in tenor:
            return None

    if product_key not in SOURCES:
        return None

    candidates = []

    for result in results:
        if result.get("isin") != isin:
            continue

        if result.get("maturity_date") != maturity:
            continue

        previous_date = result.get("auction_date")

        if not previous_date:
            continue

        if previous_date < round_date:
            candidates.append(result)

    if not candidates:
        return None

    candidates.sort(
        key=lambda item: item.get("auction_date") or "",
        reverse=True,
    )

    return candidates[0]


# =========================================================
# ISSUE DATE CONFLICT DETECTION
# =========================================================

def detect_issue_date_conflict(announcement, previous_result):
    """
    Detects a suspicious announcement issue_date that is more than
    one year earlier than the trusted issue_date in the previous
    published result for the same ISIN and maturity.

    The reported date is preserved separately.
    The active issue_date is cleared until verified.
    """

    reported_date = normalize_date(
        announcement.get("issue_date")
    )

    reference_date = normalize_date(
        previous_result.get("issue_date")
    )

    if not reported_date or not reference_date:
        return False

    try:
        reported = date.fromisoformat(reported_date)
        reference = date.fromisoformat(reference_date)
    except ValueError:
        return False

    difference_days = (reference - reported).days

    if difference_days <= ISSUE_DATE_CONFLICT_THRESHOLD_DAYS:
        return False

    # Preserve the exact suspicious value for auditing.
    announcement["issue_date_conflict_reported"] = reported_date

    # Do not present the suspicious date as an accepted issue date.
    announcement["issue_date"] = None

    announcement["issue_date_conflict"] = {
        "status": "Needs Verification",
        "reported_issue_date": reported_date,
        "trusted_reference_issue_date": reference_date,
        "reference_auction_date": previous_result.get("auction_date"),
        "difference_days": difference_days,
        "reason": (
            "The reported issue date is more than one year earlier "
            "than the issue date in the previous published result "
            "for the same ISIN and maturity. Verification against "
            "the official CBE source is required."
        ),
    }

    return True


def clear_resolved_issue_date_conflict(announcement):
    """
    If a later Gemini extraction provides a date that passes the
    comparison, accept it and remove the active conflict.
    Keep issue_date_conflict_reported as an audit record.
    """

    announcement.pop("issue_date_conflict", None)


def classify_announcements(product_key, announcements, results):
    for announcement in announcements:
        announcement["status"] = "Awaiting Results"
        announcement.pop("matched_result_auction_date", None)

        round_date = announcement.get("auction_round_date")
        isin = announcement.get("isin")

        if not round_date:
            continue

        matching_result = None

        for result in results:
            if result.get("isin") != isin:
                continue

            if result.get("auction_date") == round_date:
                matching_result = result
                break

        if matching_result:
            announcement["status"] = "Published"
            announcement["matched_result_auction_date"] = (
                matching_result.get("auction_date")
            )

        else:
            same_round_results = [
                result for result in results
                if result.get("auction_date") == round_date
            ]

            if same_round_results:
                announcement["status"] = "Cancelled"

        reopening = find_previous_reopening(
            product_key,
            announcement,
            results,
        )

        explicit_evidence = clean_text(
            announcement.get("reopening_evidence")
        )

        if reopening:
            announcement["reopening_candidate"] = True
            announcement["reopening_previous_result_date"] = (
                reopening.get("auction_date")
            )

            # Check the new announcement issue date against the
            # trusted issue date in the previous published result.
            has_conflict = detect_issue_date_conflict(
                announcement,
                reopening,
            )

            if not has_conflict and announcement.get("issue_date"):
                clear_resolved_issue_date_conflict(announcement)

        elif explicit_evidence:
            announcement["reopening_candidate"] = True
            announcement.pop(
                "reopening_previous_result_date",
                None,
            )

        else:
            announcement["reopening_candidate"] = False
            announcement.pop(
                "reopening_previous_result_date",
                None,
            )

            # Do not clear an existing conflict just because the
            # previous result was temporarily unavailable.

    return announcements


# =========================================================
# UPDATE AND SAVE
# =========================================================

def update_history(state, extracted):
    products = state["products"]

    extracted_products = extracted.get("products", {})

    for product_key in SOURCES:
        incoming = extracted_products.get(product_key, {})

        if not isinstance(incoming, dict):
            incoming = {}

        target = products[product_key]

        target["announcements"] = merge_record_list(
            target["announcements"],
            incoming.get("announcements", []),
            announcement_match,
            normalize_announcement,
        )

        target["results"] = merge_record_list(
            target["results"],
            incoming.get("results", []),
            result_match,
            normalize_result,
        )

        target["announcements"] = classify_announcements(
            product_key,
            target["announcements"],
            target["results"],
        )

    state["schema_version"] = SCHEMA_VERSION
    state["updated_at"] = now_utc()
    state["page_last_updated"] = extracted.get("page_last_updated")

    return state


def save_state(state):
    temporary_file = STATE_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2,
        )

    os.replace(temporary_file, STATE_FILE)


# =========================================================
# VALIDATION AND REPORT
# =========================================================

def validate_state(state):
    if state.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Unexpected schema version.")

    for product_key in SOURCES:
        product = state["products"].get(product_key)

        if not isinstance(product, dict):
            raise ValueError(f"Missing product: {product_key}")

        if not isinstance(product.get("announcements"), list):
            raise ValueError(
                f"Invalid announcements: {product_key}"
            )

        if not isinstance(product.get("results"), list):
            raise ValueError(f"Invalid results: {product_key}")

        for record in (
            product["announcements"] + product["results"]
        ):
            if not isinstance(record, dict):
                raise ValueError(f"Invalid record in {product_key}")

            for key in record:
                if key.endswith("_mio") and record[key] is not None:
                    if decimal_value(record[key]) is None:
                        raise ValueError(
                            f"Invalid Mio amount in {product_key}: {key}"
                        )

            conflict = record.get("issue_date_conflict")

            if conflict is not None:
                if not isinstance(conflict, dict):
                    raise ValueError(
                        f"Invalid issue date conflict in {product_key}"
                    )

                if conflict.get("status") != "Needs Verification":
                    raise ValueError(
                        f"Invalid issue date conflict status in {product_key}"
                    )


def print_report(state):
    total_announcements = 0
    total_results = 0
    total_issue_date_conflicts = 0
    status_counts = {}

    print("\n========== CBE MONITOR REPORT ==========")

    for product_key in SOURCES:
        product = state["products"][product_key]
        announcements = product["announcements"]
        results = product["results"]

        total_announcements += len(announcements)
        total_results += len(results)

        print(f"\n{PRODUCT_NAMES[product_key]}")
        print(f"Announcements: {len(announcements)}")
        print(f"Results: {len(results)}")

        for announcement in announcements:
            status = announcement.get(
                "status",
                "Awaiting Results",
            )

            status_counts[status] = (
                status_counts.get(status, 0) + 1
            )

            print(
                "  ",
                announcement.get("isin"),
                "| Round:",
                announcement.get("auction_round_date"),
                "| Deadline:",
                announcement.get("submission_deadline"),
                "| Issue Date:",
                announcement.get("issue_date"),
                "| Status:",
                status,
                "| Reopening:",
                announcement.get("reopening_candidate", False),
                "| Previous Result:",
                announcement.get("reopening_previous_result_date"),
            )

            conflict = announcement.get("issue_date_conflict")

            if conflict:
                total_issue_date_conflicts += 1

                print(
                    "      ISSUE DATE CONFLICT:",
                    conflict.get("status"),
                )
                print(
                    "      Reported:",
                    conflict.get("reported_issue_date"),
                )
                print(
                    "      Trusted Reference:",
                    conflict.get("trusted_reference_issue_date"),
                )
                print(
                    "      Reference Auction:",
                    conflict.get("reference_auction_date"),
                )
                print(
                    "      Reason:",
                    conflict.get("reason"),
                )

    print("\n========== SUMMARY ==========")
    print("Schema version:", state.get("schema_version"))
    print("Current announcements:", total_announcements)
    print("Historical/current results:", total_results)
    print("Status summary:", status_counts)
    print("Issue date conflicts:", total_issue_date_conflicts)
    print(
        "Legacy snapshots preserved:",
        len(state.get("legacy_snapshots", [])),
    )
    print("State updated:", state.get("updated_at"))
    print("\nNO TELEGRAM MESSAGES SENT")


# =========================================================
# MAIN
# =========================================================

def main():
    print("Loading and migrating saved auction history...")

    state = load_state()

    print("Requesting current data from Gemini...")
    extracted = get_gemini_data()

    print("Merging new data with saved history...")
    state = update_history(state, extracted)

    print("Validating complete monitoring state...")
    validate_state(state)

    print("Saving monitoring state...")
    save_state(state)

    print_report(state)

    print("\nSUCCESS: All six sources processed and state saved.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("\nERROR:", str(error))
        raise
