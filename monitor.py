

import os
import json
import hashlib
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from google import genai

MODEL = "gemini-3.5-flash-lite"
STATE_FILE = "last_result.json"

SOURCES = {
    "t_bills": "https://www.cbe.org.eg/en/auctions/egp-t-bills",
    "bonds_fixed": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-fixed-coupon",
    "bonds_frn": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-frn",
    "bonds_zero": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-zero-coupon",
    "sukuk_fixed": "https://www.cbe.org.eg/en/auctions/egp-fixed-sukuk",
    "sukuk_floating": "https://www.cbe.org.eg/en/auctions/egp-floating-sukuk",
}

REOPENING_PRODUCTS = {
    "bonds_fixed",
    "bonds_frn",
    "bonds_zero",
    "sukuk_fixed",
    "sukuk_floating",
}

# =========================================================
# BASIC HELPERS
# =========================================================

def now_utc():
    return datetime.now(timezone.utc).isoformat()


def number_value(value):
    if value is None or value == "":
        return None

    if isinstance(value, bool):
        return None

    try:
        if isinstance(value, (int, float, Decimal)):
            return Decimal(str(value))

        text = str(value).strip()
        text = text.replace(",", "").replace("%", "").replace(" ", "")

        if text.lower() in {"", "null", "none", "n/a", "-"}:
            return None

        return Decimal(text)

    except (InvalidOperation, ValueError):
        return None


def normalize_date(value):
    if not value:
        return None

    text = str(value).strip()

    formats = [
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass

    return None


def normalize_record(record):
    if not isinstance(record, dict):
        return {}

    item = dict(record)

    date_fields = [
        "auction_date",
        "auction_round_date",
        "submission_deadline",
        "issue_date",
        "maturity_date",
    ]

    for field in date_fields:
        item[field] = normalize_date(item.get(field))

    if item.get("isin"):
        item["isin"] = str(item["isin"]).strip().upper()

    return item


def record_key(product, record, record_type):
    """
    Stable identity for an announcement or result.
    A new auction round must not overwrite an older round.
    """
    if record_type == "announcement":
        identity = [
            product,
            "announcement",
            record.get("isin"),
            record.get("auction_round_date") or record.get("auction_date"),
            record.get("submission_deadline"),
            record.get("issue_date"),
            record.get("maturity_date"),
            str(record.get("tenor")),
        ]
    else:
        identity = [
            product,
            "result",
            record.get("isin"),
            record.get("auction_round_date") or record.get("auction_date"),
            record.get("issue_date"),
            record.get("maturity_date"),
            str(record.get("tenor")),
        ]

    raw = json.dumps(identity, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def merge_records(product, existing, incoming, record_type):
    merged = {}

    for record in existing:
        if isinstance(record, dict):
            key = record_key(product, record, record_type)
            merged[key] = record

    for record in incoming:
        if not isinstance(record, dict):
            continue

        key = record_key(product, record, record_type)

        if key in merged:
            updated = dict(merged[key])

            for field, value in record.items():
                if value is not None:
                    updated[field] = value

            merged[key] = updated
        else:
            merged[key] = record

    return list(merged.values())


# =========================================================
# RESULT VALIDATION
# =========================================================

def is_zero_result(result):
    """
    Treat a result as zero only if numeric result fields
    are present and every available numeric result field is zero.
    """
    numeric_fields = [
        "submitted_amount",
        "accepted_amount",
        "accepted_min",
        "accepted_max",
        "accepted_avg",
        "number_of_bids",
        "accepted_bids",
        "coupon_rate",
        "coupon_at_issuance",
        "benchmark",
        "spread",
        "return_rate",
    ]

    values = []

    for field in numeric_fields:
        value = number_value(result.get(field))

        if value is not None:
            values.append(value)

    return bool(values) and all(value == 0 for value in values)


# =========================================================
# GEMINI PROMPT
# =========================================================

def build_prompt(product, url):
    return f"""
Read the official Central Bank of Egypt auction page below
using URL Context.

PRODUCT: {product}
URL: {url}

Return ONLY valid JSON. No Markdown.

Structure:

{{
  "product": "{product}",
  "page_last_updated": null,
  "announcements": [],
  "results": []
}}

For EVERY announcement extract:

{{
  "isin": null,
  "tenor": null,
  "auction_round_date": null,
  "auction_date": null,
  "submission_deadline": null,
  "issue_date": null,
  "maturity_date": null,
  "announced_amount": null,
  "coupon_rate": null,
  "benchmark": null,
  "indicative_spread": null,
  "return_rate": null,
  "return_formula": null,
  "instrument_type": null,
  "notes": null
}}

For EVERY result extract:

{{
  "isin": null,
  "tenor": null,
  "auction_round_date": null,
  "auction_date": null,
  "submission_deadline": null,
  "issue_date": null,
  "maturity_date": null,
  "submitted_amount": null,
  "accepted_amount": null,
  "accepted_min": null,
  "accepted_max": null,
  "accepted_avg": null,
  "number_of_bids": null,
  "accepted_bids": null,
  "coupon_rate": null,
  "coupon_at_issuance": null,
  "benchmark": null,
  "spread": null,
  "return_rate": null,
  "return_formula": null,
  "instrument_type": null
}}

CRITICAL DATE RULES:

1. auction_round_date means the actual auction session date
   that identifies the auction round.

2. auction_date means the actual auction date when explicitly
   stated on the page.

3. submission_deadline means the deadline for submitting bids.

4. issue_date means the instrument issuance date.

5. maturity_date means the maturity date.

6. NEVER assume auction_date equals submission_deadline.

7. NEVER use issue_date as auction_date.

8. If the actual auction session date cannot be established
   from the official page, return null for auction_round_date
   and auction_date.

9. Do not infer an auction round from a historical result
   merely because the ISIN or tenor matches.

10. If the page explicitly associates an announcement with
    a specific auction session, extract that session date.

11. For results, extract the date belonging to that result,
    not the page update date.

12. Keep historical results separate from current announcements.

DATA RULES:

13. Preserve exact ISIN values.

14. Preserve numerical precision. Do not round.

15. Numbers may be returned as numbers or numeric strings.

16. Never invent missing amounts, rates, dates, or identifiers.

17. Fixed coupon, yield, FRN benchmark, FRN spread,
    coupon at issuance, and sukuk return are different fields.

18. Do not invent coupon_rate for zero-coupon instruments.

19. Include all historical results actually displayed.

20. Return empty arrays when no records are available.

Use only information supported by the official page.
"""


# =========================================================
# GEMINI EXTRACTION
# =========================================================

def extract_json(response):
    output = getattr(response, "output_text", None)

    if not output:
        raise ValueError("Gemini returned empty output.")

    output = output.strip()

    if output.startswith("```"):
        lines = output.splitlines()

        if lines and lines[0].startswith("```"):
            lines = lines[1:]

        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]

        output = "\n".join(lines).strip()

    start = output.find("{")
    end = output.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("No JSON object found in Gemini response.")

    return json.loads(output[start:end + 1])


def fetch_source(client, product, url):
    print("Requesting:", product)

    response = client.interactions.create(
        model=MODEL,
        input=build_prompt(product, url),
        tools=[{"type": "url_context"}],
        store=False
    )

    data = extract_json(response)

    if not isinstance(data, dict):
        raise ValueError(f"Invalid JSON structure: {product}")

    announcements = data.get("announcements", [])
    results = data.get("results", [])

    if not isinstance(announcements, list):
        raise ValueError(f"Invalid announcements: {product}")

    if not isinstance(results, list):
        raise ValueError(f"Invalid results: {product}")

    data["product"] = product
    data["announcements"] = [
        normalize_record(x)
        for x in announcements
        if isinstance(x, dict)
    ]
    data["results"] = [
        normalize_record(x)
        for x in results
        if isinstance(x, dict)
    ]

    return data


# =========================================================
# AUCTION ROUND IDENTIFICATION
# =========================================================

def get_round_date(record):
    """
    Only use an explicitly extracted auction round/session date.
    Never substitute submission_deadline.
    """
    return (
        record.get("auction_round_date")
        or record.get("auction_date")
    )


def classify_announcements(data):
    results = data["results"]

    for announcement in data["announcements"]:
        round_date = get_round_date(announcement)
        isin = announcement.get("isin")

        announcement["matched_result_id"] = None
        announcement["status"] = "Awaiting Results"

        if not round_date:
            announcement["status_reason"] = (
                "Auction session date is not confirmed. "
                "No cancellation decision can be made."
            )
            continue

        same_round_results = [
            result for result in results
            if get_round_date(result) == round_date
        ]

        matching_result = next(
            (
                result for result in same_round_results
                if isin and result.get("isin") == isin
            ),
            None
        )

        if matching_result:
            announcement["matched_result_id"] = record_key(
                data["product"],
                matching_result,
                "result"
            )

            if is_zero_result(matching_result):
                announcement["status"] = "Cancelled"
                announcement["status_reason"] = (
                    "Matching result exists but all available "
                    "numeric result fields are zero."
                )
            else:
                announcement["status"] = "Published"
                announcement["status_reason"] = (
                    "Matching ISIN and auction round found."
                )

        elif same_round_results:
            announcement["status"] = "Cancelled"
            announcement["status_reason"] = (
                "Other results from the same product and round "
                "were published, but this announcement has "
                "no corresponding result."
            )

        else:
            announcement["status"] = "Awaiting Results"
            announcement["status_reason"] = (
                "No results have been found for this auction round."
            )


# =========================================================
# REOPENING DETECTION
# =========================================================

def reopening_allowed(product, announcement):
    if product in REOPENING_PRODUCTS:
        return True

    if product == "t_bills":
        tenor = number_value(announcement.get("tenor"))
        return tenor == Decimal("364") if tenor is not None else False

    return False


def find_reopening(product, announcement, historical_results):
    if not reopening_allowed(product, announcement):
        return None

    isin = announcement.get("isin")
    maturity = announcement.get("maturity_date")
    current_round = get_round_date(announcement)

    if not isin or not maturity:
        return None

    for result in historical_results:
        if result.get("isin") != isin:
            continue

        if result.get("maturity_date") != maturity:
            continue

        old_round = get_round_date(result)

        if old_round and current_round and old_round != current_round:
            return {
                "is_reopening_candidate": True,
                "previous_auction_date": old_round,
                "previous_issue_date": result.get("issue_date"),
                "previous_isin": isin,
                "previous_maturity_date": maturity,
                "previous_result_key": record_key(
                    product, result, "result"
                ),
                "note": (
                    "Historical result belongs to an earlier round. "
                    "It is not a result of the current auction."
                )
            }

    return None


# =========================================================
# LEGACY DATA MIGRATION
# =========================================================

def extract_legacy_products(old_data):
    """
    Supports previous JSON layouts:
    - {products: {...}}
    - {sources: {...}}
    - direct top-level product keys
    """
    if not isinstance(old_data, dict):
        return {}

    source_data = old_data.get("products")

    if not isinstance(source_data, dict):
        source_data = old_data.get("sources")

    if not isinstance(source_data, dict):
        source_data = old_data

    migrated = {}

    for product in SOURCES:
        data = source_data.get(product)

        if not isinstance(data, dict):
            continue

        announcements = data.get("announcements", [])
        results = data.get("results", [])

        if not isinstance(announcements, list):
            announcements = []

        if not isinstance(results, list):
            results = []

        migrated[product] = {
            "announcements": [
                normalize_record(x)
                for x in announcements
                if isinstance(x, dict)
            ],
            "results": [
                normalize_record(x)
                for x in results
                if isinstance(x, dict)
            ],
            "page_last_updated": data.get("page_last_updated"),
            "last_checked": data.get("last_checked")
        }

    return migrated


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "schema_version": 2,
            "created_at": now_utc(),
            "updated_at": now_utc(),
            "products": {},
            "legacy_snapshots": []
        }

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        old_data = json.load(file)

    if not isinstance(old_data, dict):
        raise ValueError("Existing state file is not a JSON object.")

    if old_data.get("schema_version") == 2:
        old_data.setdefault("products", {})
        old_data.setdefault("legacy_snapshots", [])
        return old_data

    migrated_products = extract_legacy_products(old_data)

    products = {}

    for product in SOURCES:
        legacy = migrated_products.get(product, {})

        products[product] = {
            "announcements": legacy.get("announcements", []),
            "results": legacy.get("results", []),
            "page_last_updated": legacy.get("page_last_updated"),
            "last_checked": legacy.get("last_checked")
        }

    return {
        "schema_version": 2,
        "created_at": now_utc(),
        "updated_at": now_utc(),
        "products": products,
        "legacy_snapshots": [
            {
                "migration_date": now_utc(),
                "description": "Original pre-version-2 state",
                "original_data": old_data
            }
        ]
    }


# =========================================================
# HISTORY UPDATE
# =========================================================

def update_history(state, current_data):
    for product, data in current_data.items():
        history = state["products"].setdefault(
            product,
            {
                "announcements": [],
                "results": [],
                "page_last_updated": None,
                "last_checked": None
            }
        )

        history["announcements"] = merge_records(
            product,
            history.get("announcements", []),
            data["announcements"],
            "announcement"
        )

        history["results"] = merge_records(
            product,
            history.get("results", []),
            data["results"],
            "result"
        )

        if data.get("page_last_updated"):
            history["page_last_updated"] = data["page_last_updated"]

        history["last_checked"] = now_utc()

    state["updated_at"] = now_utc()
    return state


def save_state(state):
    temp_file = STATE_FILE + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2,
            default=str
        )

    os.replace(temp_file, STATE_FILE)


# =========================================================
# MAIN
# =========================================================

def main():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    client = genai.Client(api_key=api_key)

    state = load_state()
    current_data = {}

    print("Requesting all six CBE auction sources...")

    for product, url in SOURCES.items():
        data = fetch_source(client, product, url)

        # Classify only when the auction round is identifiable.
        classify_announcements(data)

        historical_results = state["products"].get(
            product, {}
        ).get("results", [])

        for announcement in data["announcements"]:
            announcement["reopening"] = find_reopening(
                product,
                announcement,
                historical_results
            )

        current_data[product] = data

        print(
            product,
            "| Announcements:", len(data["announcements"]),
            "| Results:", len(data["results"])
        )

        for announcement in data["announcements"]:
            print(
                "  ",
                announcement.get("isin"),
                "| Round:", get_round_date(announcement),
                "| Deadline:", announcement.get("submission_deadline"),
                "| Status:", announcement.get("status"),
                "| Reopening:",
                bool(announcement.get("reopening"))
            )

    # Preserve all previous records and add current records.
    state = update_history(state, current_data)
    save_state(state)

    statuses = {}
    total_announcements = 0
    total_results = 0

    for data in current_data.values():
        total_announcements += len(data["announcements"])
        total_results += len(data["results"])

        for announcement in data["announcements"]:
            status = announcement.get("status", "Unknown")
            statuses[status] = statuses.get(status, 0) + 1

    print("\nSUCCESS: All six sources processed.")
    print("Current announcements:", total_announcements)
    print("Current results:", total_results)
    print("Status summary:", statuses)

    print(
        "Historical announcements:",
        sum(
            len(x.get("announcements", []))
            for x in state["products"].values()
        )
    )

    print(
        "Historical results:",
        sum(
            len(x.get("results", []))
            for x in state["products"].values()
        )
    )

    print("Historical state saved:", STATE_FILE)
    print("NO TELEGRAM MESSAGES SENT")


if __name__ == "__main__":
    main()
