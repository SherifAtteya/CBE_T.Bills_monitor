import os
import re
import json
import hashlib
import copy
from datetime import datetime, date, timezone
from decimal import Decimal, InvalidOperation
from google import genai

# =========================================================
# CONFIGURATION
# =========================================================

MODEL = "gemini-3.5-flash-lite"
STATE_FILE = "last_result.json"
SCHEMA_VERSION = 3

# Telegram remains deliberately disabled during dry-run testing.
TELEGRAM_ENABLED = False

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

MATERIAL_RESULT_FIELDS = [
    "required_amount_mio",
    "submitted_amount_mio",
    "accepted_amount_mio",
    "accepted_min_yield",
    "accepted_max_yield",
    "accepted_weighted_avg_yield",
    "submitted_number_of_bids",
    "accepted_number_of_bids",
    "coupon",
    "benchmark",
    "spread",
    "coupon_at_issuance",
    "return_rate",
    "return_formula",
    "issue_date",
    "maturity_date",
]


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
    return str(value).strip().lower() in {"true", "yes", "1", "y"}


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
        "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d",
        "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y",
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
    if not value or value.lower() in {"none", "null", "n/a", "na", "-"}:
        return None
    value = value.replace(",", "").replace("%", "").strip()
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def decimal_string(value):
    number = decimal_value(value)
    return format(number, "f") if number is not None else None


def normalize_amount_to_mio(value, already_mio=False):
    number = decimal_value(value)
    if number is None:
        return None
    if not already_mio and abs(number) >= Decimal("1000000"):
        number /= Decimal("1000000")
    return decimal_string(number)


def normalize_isin(value):
    value = clean_text(value)
    return value.upper().replace(" ", "") if value else None


def make_hash(value):
    if not isinstance(value, str):
        value = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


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
        "auction_round_date", "auction_date", "submission_deadline",
        "issue_date", "maturity_date", "matched_result_auction_date",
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
            "announced_amount_mio", "announced_amount",
            "required_amount_mio", "required_amount",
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
    result["auction_date"] = normalize_date(raw.get("auction_date"))
    result["submission_deadline"] = normalize_date(raw.get("submission_deadline"))
    result["issue_date"] = normalize_date(raw.get("issue_date"))
    result["maturity_date"] = normalize_date(raw.get("maturity_date"))
    result["isin"] = normalize_isin(raw.get("isin"))

    for key in [
        "coupon", "benchmark", "indicative_spread", "return_rate",
        "return_formula", "reopening_evidence",
    ]:
        result[key] = clean_text(raw.get(key))

    if "reopening_candidate" in raw and raw.get("reopening_candidate") is not None:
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
        "required_amount_mio": ["required_amount_mio", "required_amount"],
        "submitted_amount_mio": ["submitted_amount_mio", "submitted_amount"],
        "accepted_amount_mio": ["accepted_amount_mio", "accepted_amount"],
    }
    for target, aliases in amount_fields.items():
        source = first_value(raw, aliases)
        already_mio = any(
            name.endswith("_mio") and name in raw and raw[name] is not None
            for name in aliases
        )
        result[target] = normalize_amount_to_mio(
            source, already_mio=already_mio
        )

    numeric_aliases = {
        "accepted_min_yield": ["accepted_min_yield", "accepted_min"],
        "accepted_max_yield": ["accepted_max_yield", "accepted_max"],
        "accepted_weighted_avg_yield": [
            "accepted_weighted_avg_yield", "accepted_avg"
        ],
        "submitted_number_of_bids": [
            "submitted_number_of_bids", "submitted_bids"
        ],
        "accepted_number_of_bids": [
            "accepted_number_of_bids", "accepted_bids"
        ],
    }
    for target, aliases in numeric_aliases.items():
        result[target] = decimal_string(first_value(raw, aliases))

    result["auction_date"] = normalize_date(first_value(raw, ["auction_date"]))
    result["issue_date"] = normalize_date(raw.get("issue_date"))
    result["maturity_date"] = normalize_date(raw.get("maturity_date"))
    result["isin"] = normalize_isin(raw.get("isin"))

    for key in [
        "coupon", "benchmark", "spread", "coupon_at_issuance",
        "return_rate", "return_formula",
    ]:
        result[key] = clean_text(raw.get(key))
    return result


# =========================================================
# RECORD MATCHING AND MERGING
# =========================================================

def announcement_match(a, b):
    isin_a, isin_b = a.get("isin"), b.get("isin")
    if not isin_a or not isin_b or isin_a != isin_b:
        return False

    round_a, round_b = a.get("auction_round_date"), b.get("auction_round_date")
    if round_a and round_b:
        return round_a == round_b

    issue_a, issue_b = a.get("issue_date"), b.get("issue_date")
    maturity_a, maturity_b = a.get("maturity_date"), b.get("maturity_date")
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
    isin_a, isin_b = a.get("isin"), b.get("isin")
    date_a, date_b = a.get("auction_date"), b.get("auction_date")
    return bool(
        isin_a and isin_b and date_a and date_b
        and isin_a == isin_b and date_a == date_b
    )


def merge_fields(old, new):
    merged = dict(old)
    for key, value in new.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if key == "status":
            continue
        if key == "issue_date" and merged.get("issue_date"):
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
                output[matched_index], new_record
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
    return {"announcements": [], "results": []}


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
            target["announcements"], old_product.get("announcements", []),
            announcement_match, normalize_announcement,
        )
        target["results"] = merge_record_list(
            target["results"], old_product.get("results", []),
            result_match, normalize_result,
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
            target["announcements"], old_product.get("announcements", []),
            announcement_match, normalize_announcement,
        )
        target["results"] = merge_record_list(
            target["results"], old_product.get("results", []),
            result_match, normalize_result,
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

    migrate_products_into_state(state, old_state.get("products", {}))
    migrate_snapshot_into_products(state, old_state)

    if isinstance(old_state.get("notification_state"), dict):
        state["notification_state"] = old_state["notification_state"]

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
1. Keep auction_round_date, auction_date, and submission_deadline separate.
2. auction_round_date identifies the announcement's auction round.
3. If no separate auction_round_date is explicitly published, use
   submission_deadline as the operational auction_round_date.
4. This fallback is ONLY for auction_round_date. Never copy the
   submission_deadline into auction_date.
5. auction_date is an actual auction date only when explicitly published.
6. Never assume submission_deadline is an actual result date.
7. Do not leave auction_round_date null when a valid submission_deadline exists.
8. Use YYYY-MM-DD dates whenever possible. Do not invent dates.

IMPORTANT ISSUE DATE VERIFICATION RULES:
1. Extract issue_date only from the actual CBE source.
2. For a reopening, issue_date may differ from the original issue date.
3. If the same ISIN and maturity have a previous published result with
   a later issue_date by more than one year, recheck the CBE page.
4. Do not silently replace the newly reported date with the old date.
5. If the page does not clearly establish the new issue_date, return null.
6. Never invent issue_date from auction date, deadline, or maturity date.

IMPORTANT REOPENING RULES:
1. Treasury bonds of all types may be reopenings.
2. Fixed and floating sovereign sukuk may be reopenings.
3. Treasury bills may be reopenings only for 364-day bills.
4. A reopening may retain ISIN and maturity but have a new round and issue date.
5. Do not treat a previous result as the result of a new round.
6. Same ISIN and maturity with an earlier result before the new round:
   set reopening_candidate true.
7. Otherwise false unless the CBE explicitly identifies a reopening.
8. reopening_evidence must contain short evidence only when explicit CBE
   wording identifies reopening. Otherwise null.
9. Do not set reopening_candidate true merely because the product is eligible.
10. Keep separate announcements with different auction rounds separate.

IMPORTANT RESULT MATCHING RULES:
1. A result belongs to a round only when actual auction_date matches that round.
2. Never match merely by ISIN, tenor, or maturity.
3. Historical results are not current results.
4. Keep historical results in the results array.

IMPORTANT AMOUNT RULES:
1. Fields ending in _mio MUST be Mio EGP.
2. If source gives full EGP, divide by 1,000,000.
3. Preserve decimals. Do not put full EGP in _mio fields.
4. Unavailable amounts must be null.

IMPORTANT PRODUCT RULES:
1. Fixed coupon bonds: keep coupon separate from yield.
2. FRN: keep benchmark, spread, coupon_at_issuance separate.
3. Zero coupon bonds: do not invent a coupon.
4. Fixed sukuk: extract return_rate.
5. Floating sukuk: extract return_rate and return_formula if published.
6. Do not mix coupon, yield, and sukuk return.

IMPORTANT HISTORY AND STATUS RULES:
1. Include currently published announcements and results.
2. Do not invent a result for an announcement.
3. Do not classify an announcement as Cancelled.
4. An empty results page is not proof of cancellation.
5. Do not mistake a historical result for a current auction.
6. Return available historical results shown on official pages when relevant.
7. Use null for unavailable fields and empty arrays when no records are published.
"""


def extract_json(text):
    if not text:
        raise ValueError("Gemini returned an empty response.")
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Gemini response does not contain a JSON object.")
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
        raise ValueError("Gemini response is missing the products object.")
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
        if previous_date and previous_date < round_date:
            candidates.append(result)

    if not candidates:
        return None
    candidates.sort(
        key=lambda item: item.get("auction_date") or "", reverse=True
    )
    return candidates[0]


# =========================================================
# ISSUE DATE CONFLICT DETECTION
# =========================================================

def detect_issue_date_conflict(announcement, previous_result):
    reported_date = normalize_date(announcement.get("issue_date"))
    reference_date = normalize_date(previous_result.get("issue_date"))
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

    announcement["issue_date_conflict_reported"] = reported_date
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
            if (
                result.get("isin") == isin
                and result.get("auction_date") == round_date
            ):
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
            product_key, announcement, results
        )
        explicit_evidence = clean_text(announcement.get("reopening_evidence"))

        if reopening:
            announcement["reopening_candidate"] = True
            announcement["reopening_previous_result_date"] = (
                reopening.get("auction_date")
            )
            has_conflict = detect_issue_date_conflict(announcement, reopening)
            if not has_conflict and announcement.get("issue_date"):
                clear_resolved_issue_date_conflict(announcement)
        elif explicit_evidence:
            announcement["reopening_candidate"] = True
            announcement.pop("reopening_previous_result_date", None)
        else:
            announcement["reopening_candidate"] = False
            announcement.pop("reopening_previous_result_date", None)

    return announcements


def rebuild_saved_status_baseline(state):
    """
    Recalculate statuses from the already-saved announcements/results BEFORE
    taking the notification comparison snapshot.

    During migration, normalize_announcement intentionally initializes status
    to Awaiting Results. Without this baseline rebuild, an already-Published
    or already-Cancelled saved announcement can look like a new transition
    every time notification tracking is first introduced.
    """
    for product_key in SOURCES:
        product = state["products"][product_key]
        product["announcements"] = classify_announcements(
            product_key,
            product["announcements"],
            product["results"],
        )


# =========================================================
# NOTIFICATION ENGINE - DRY RUN ONLY
# =========================================================

def announcement_identity(record):
    isin = record.get("isin")
    round_date = record.get("auction_round_date")
    if not isin or not round_date:
        return None
    return f"{isin}|{round_date}"


def result_identity(record):
    isin = record.get("isin")
    auction_date = record.get("auction_date")
    if not isin or not auction_date:
        return None
    return f"{isin}|{auction_date}"


def material_result_payload(record):
    payload = {}
    for field in MATERIAL_RESULT_FIELDS:
        value = record.get(field)
        if field.endswith("_mio") or field in {
            "accepted_min_yield", "accepted_max_yield",
            "accepted_weighted_avg_yield",
        }:
            number = decimal_value(value)
            payload[field] = (
                format(number.normalize(), "f")
                if number is not None else None
            )
        else:
            payload[field] = clean_text(value)
    return payload


def result_fingerprint(record):
    return make_hash(material_result_payload(record))


def ensure_notification_state(state):
    notification_state = state.get("notification_state")
    if not isinstance(notification_state, dict):
        notification_state = {}

    notification_state.setdefault("version", 1)
    notification_state.setdefault("created_at", now_utc())
    notification_state.setdefault("previewed_events", {})
    notification_state.setdefault("sent_events", {})
    notification_state.setdefault("last_dry_run_at", None)

    if not isinstance(notification_state["previewed_events"], dict):
        notification_state["previewed_events"] = {}
    if not isinstance(notification_state["sent_events"], dict):
        notification_state["sent_events"] = {}

    state["notification_state"] = notification_state
    return notification_state


def index_announcements(product):
    indexed = {}
    for record in product.get("announcements", []):
        identity = announcement_identity(record)
        if identity:
            indexed[identity] = record
    return indexed


def index_results(product):
    indexed = {}
    for record in product.get("results", []):
        identity = result_identity(record)
        if identity:
            indexed[identity] = record
    return indexed


def make_notification_event(event_type, product_key, identity, payload=None):
    payload = payload or {}
    event_core = {
        "event_type": event_type,
        "product": product_key,
        "identity": identity,
    }
    if event_type == "Updated":
        event_core["payload_fingerprint"] = make_hash(payload)

    event_id = make_hash(event_core)
    return {
        "event_id": event_id,
        "event_type": event_type,
        "product_key": product_key,
        "product_name": PRODUCT_NAMES[product_key],
        "identity": identity,
        "payload": payload,
        "created_at": now_utc(),
    }


def build_notification_events(previous_products, current_products):
    events = []

    for product_key in SOURCES:
        previous_product = previous_products.get(product_key, {})
        current_product = current_products.get(product_key, {})

        old_announcements = index_announcements(previous_product)
        new_announcements = index_announcements(current_product)

        for identity, current in new_announcements.items():
            previous = old_announcements.get(identity)
            if previous is None:
                continue

            old_status = previous.get("status", "Awaiting Results")
            new_status = current.get("status", "Awaiting Results")

            if old_status != "Published" and new_status == "Published":
                events.append(make_notification_event(
                    "Published", product_key, identity,
                    {
                        "isin": current.get("isin"),
                        "auction_round_date": current.get("auction_round_date"),
                        "matched_result_auction_date": current.get(
                            "matched_result_auction_date"
                        ),
                    },
                ))
            elif old_status != "Cancelled" and new_status == "Cancelled":
                events.append(make_notification_event(
                    "Cancelled", product_key, identity,
                    {
                        "isin": current.get("isin"),
                        "auction_round_date": current.get("auction_round_date"),
                    },
                ))

        old_results = index_results(previous_product)
        new_results = index_results(current_product)

        for identity, current_result in new_results.items():
            previous_result = old_results.get(identity)
            if previous_result is None:
                continue

            old_payload = material_result_payload(previous_result)
            new_payload = material_result_payload(current_result)
            if old_payload != new_payload:
                events.append(make_notification_event(
                    "Updated",
                    product_key,
                    identity,
                    {
                        "isin": current_result.get("isin"),
                        "auction_date": current_result.get("auction_date"),
                        "changed_fields": [
                            field for field in MATERIAL_RESULT_FIELDS
                            if old_payload.get(field) != new_payload.get(field)
                        ],
                        "previous_values": {
                            field: old_payload.get(field)
                            for field in MATERIAL_RESULT_FIELDS
                            if old_payload.get(field) != new_payload.get(field)
                        },
                        "current_values": {
                            field: new_payload.get(field)
                            for field in MATERIAL_RESULT_FIELDS
                            if old_payload.get(field) != new_payload.get(field)
                        },
                    },
                ))

    return events


def process_dry_run_notifications(state, previous_products):
    notification_state = ensure_notification_state(state)
    events = build_notification_events(
        previous_products,
        state.get("products", {}),
    )

    new_events = []
    previewed = notification_state["previewed_events"]

    for event in events:
        event_id = event["event_id"]
        if event_id in previewed:
            continue

        previewed[event_id] = {
            "event_type": event["event_type"],
            "product_key": event["product_key"],
            "identity": event["identity"],
            "previewed_at": now_utc(),
            "delivery_status": "NOT_SENT_DRY_RUN",
            "telegram_sent": False,
            "payload": event["payload"],
        }
        new_events.append(event)

    notification_state["last_dry_run_at"] = now_utc()
    return new_events


def print_dry_run_report(events, notification_state):
    print("\n========== NOTIFICATION DRY-RUN ==========")
    print("Telegram enabled:", TELEGRAM_ENABLED)
    print("New event previews:", len(events))

    if not events:
        print("No new notification events.")
    else:
        for index, event in enumerate(events, start=1):
            print(f"\n[{index}] {event['event_type']}")
            print("    Product:", event["product_name"])
            print("    Identity:", event["identity"])
            print("    Event ID:", event["event_id"])
            print(
                "    Preview payload:",
                json.dumps(event["payload"], ensure_ascii=False, sort_keys=True),
            )

    print(
        "\nTotal previewed event IDs:",
        len(notification_state.get("previewed_events", {})),
    )
    print(
        "Telegram-sent event IDs:",
        len(notification_state.get("sent_events", {})),
    )
    print("No Telegram API request was made.")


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
        json.dump(state, file, ensure_ascii=False, indent=2)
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
            raise ValueError(f"Invalid announcements: {product_key}")
        if not isinstance(product.get("results"), list):
            raise ValueError(f"Invalid results: {product_key}")

        for record in product["announcements"] + product["results"]:
            if not isinstance(record, dict):
                raise ValueError(f"Invalid record in {product_key}")
            for key, value in record.items():
                if key.endswith("_mio") and value is not None:
                    if decimal_value(value) is None:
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

    notification_state = state.get("notification_state")
    if notification_state is not None:
        if not isinstance(notification_state, dict):
            raise ValueError("Invalid notification_state.")
        for key in ["previewed_events", "sent_events"]:
            if not isinstance(notification_state.get(key), dict):
                raise ValueError(f"Invalid notification_state.{key}")
        for event_id, event in notification_state["previewed_events"].items():
            if not isinstance(event_id, str) or not isinstance(event, dict):
                raise ValueError("Invalid dry-run event record.")
            if event.get("telegram_sent") is not False:
                raise ValueError(
                    "Dry-run event must never be marked Telegram-sent."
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
            status = announcement.get("status", "Awaiting Results")
            status_counts[status] = status_counts.get(status, 0) + 1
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
                print("      ISSUE DATE CONFLICT:", conflict.get("status"))
                print("      Reported:", conflict.get("reported_issue_date"))
                print(
                    "      Trusted Reference:",
                    conflict.get("trusted_reference_issue_date"),
                )
                print(
                    "      Reference Auction:",
                    conflict.get("reference_auction_date"),
                )
                print("      Reason:", conflict.get("reason"))

    print("\n========== SUMMARY ==========")
    print("Schema version:", state.get("schema_version"))
    print("Current announcements:", total_announcements)
    print("Historical/current results:", total_results)
    print("Status summary:", status_counts)
    print("Issue date conflicts:", total_issue_date_conflicts)
    print("Legacy snapshots preserved:", len(state.get("legacy_snapshots", [])))
    print("State updated:", state.get("updated_at"))


# =========================================================
# MAIN
# =========================================================

def main():
    print("Loading and migrating saved auction history...")
    state = load_state()

    # CRITICAL: reconstruct the saved status baseline before comparing.
    # Migration normalizes announcement status to Awaiting Results; status
    # must be recalculated from the saved results first, otherwise existing
    # Published/Cancelled records can be falsely reported as new events.
    print("Rebuilding saved notification comparison baseline...")
    rebuild_saved_status_baseline(state)

    previous_products = copy.deepcopy(state.get("products", {}))

    print("Requesting current data from Gemini...")
    extracted = get_gemini_data()

    print("Merging new data with saved history...")
    state = update_history(state, extracted)

    print("Building notification dry-run events...")
    new_events = process_dry_run_notifications(state, previous_products)

    print("Validating complete monitoring state...")
    validate_state(state)

    print("Saving monitoring state...")
    save_state(state)

    print_report(state)
    print_dry_run_report(
        new_events,
        state["notification_state"],
    )

    print("\nSUCCESS: All six sources processed and state saved.")
    print("TELEGRAM REMAINS DISABLED.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("\nERROR:", str(error))
        raise
