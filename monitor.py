
import os
import json
import hashlib
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from google import genai

# =========================================================
# CONFIGURATION
# =========================================================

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
# HELPERS
# =========================================================

def now_utc():
    return datetime.now(timezone.utc).isoformat()


def clean_text(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return value if value else None
    return value


def number_value(value):
    """Convert numbers such as '1,056.750' safely."""
    if value is None or value == "":
        return None

    if isinstance(value, (int, float, Decimal)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None

    text = str(value).strip()
    text = text.replace(",", "").replace("%", "").replace(" ", "")

    if not text or text.lower() in {"null", "none", "n/a", "-"}:
        return None

    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def number_is_zero(value):
    parsed = number_value(value)
    return parsed == 0 if parsed is not None else False


def normalize_date(value):
    if not value:
        return None

    text = str(value).strip()

    formats = (
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
    )

    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass

    return None


def stable_id(data):
    raw = json.dumps(
        data,
        sort_keys=True,
        ensure_ascii=False,
        default=str
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_record(record):
    if not isinstance(record, dict):
        return {}

    result = dict(record)

    date_fields = [
        "auction_date",
        "submission_deadline",
        "issue_date",
        "maturity_date",
    ]

    for field in date_fields:
        result[field] = normalize_date(result.get(field))

    if result.get("isin"):
        result["isin"] = str(result["isin"]).strip().upper()

    return result


def is_zero_result(result):
    """
    A result is considered zero only when at least one
    relevant numeric field exists and all available
    relevant numeric fields are zero.
    """
    fields = [
        "submitted_amount",
        "accepted_amount",
        "number_of_bids",
        "accepted_bids",
    ]

    values = []

    for field in fields:
        value = number_value(result.get(field))
        if value is not None:
            values.append(value)

    return bool(values) and all(value == 0 for value in values)


# =========================================================
# GEMINI EXTRACTION
# =========================================================

def build_prompt(product, url):
    return f"""
You are extracting official Egyptian Central Bank auction data.

PRODUCT: {product}
OFFICIAL SOURCE URL: {url}

Read this exact CBE page using URL Context.

Return ONLY valid JSON. Do not use Markdown or explanations.

Required JSON structure:

{{
  "product": "{product}",
  "page_last_updated": null,
  "announcements": [],
  "results": []
}}

ANNOUNCEMENTS:
Extract every auction announcement currently shown on the page.

Each announcement should contain these fields where available:

{{
  "isin": null,
  "tenor": null,
  "submission_deadline": null,
  "auction_date": null,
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

RESULTS:
Extract every auction result shown on the page, including historical
results visible on the page.

Each result should contain:

{{
  "isin": null,
  "tenor": null,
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

IMPORTANT RULES:

1. Use the actual auction session date as auction_date.
2. submission_deadline is NOT automatically the auction_date.
3. issue_date is NOT the auction_date.
4. Never invent a missing date. Use null when it is not explicitly
   available or reliably established from the page.
5. Preserve the exact ISIN.
6. Preserve numeric precision. Do not round amounts or rates.
7. Numeric values may be returned as numbers or numeric strings.
8. Include historical results, but do not present them as results
   of a newer auction.
9. A reopening may retain the original ISIN and maturity date.
   Do not confuse the original issue date with the new auction date.
10. Do not invent a result when the page has no result.
11. Do not treat an empty results list as proof of cancellation.
12. Do not mix different auction rounds.
13. Fixed bond coupon, yield, FRN benchmark, FRN spread,
    and sukuk return are separate fields.
14. For zero-coupon instruments, do not invent a coupon rate.
15. Return empty arrays if no announcements or results exist.

Use only information supported by the official source.
"""


def extract_json(response):
    text = getattr(response, "output_text", None)

    if not text:
        raise ValueError("Gemini returned no output_text.")

    text = text.strip()

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    start = text.find("{")
    end = text.rfind("}")

    if start < 0 or end < 0:
        raise ValueError("Gemini response did not contain JSON.")

    return json.loads(text[start:end + 1])


def fetch_source(client, product, url):
    print(f"Requesting: {product}")

    response = client.interactions.create(
        model=MODEL,
        input=build_prompt(product, url),
        tools=[{"type": "url_context"}],
        store=False
    )

    data = extract_json(response)

    if not isinstance(data, dict):
        raise ValueError(f"Invalid response for {product}")

    announcements = data.get("announcements", [])
    results = data.get("results", [])

    if not isinstance(announcements, list):
        raise ValueError(f"Invalid announcements for {product}")

    if not isinstance(results, list):
        raise ValueError(f"Invalid results for {product}")

    data["announcements"] = [
        normalize_record(x) for x in announcements
        if isinstance(x, dict)
    ]

    data["results"] = [
        normalize_record(x) for x in results
        if isinstance(x, dict)
    ]

    data["product"] = product

    return data


# =========================================================
# REOPENING DETECTION
# =========================================================

def reopening_allowed(product, announcement):
    if product in REOPENING_PRODUCTS:
        return True

    if product == "t_bills":
        tenor = number_value(announcement.get("tenor"))
        return tenor is not None and tenor == 364

    return False


def find_reopening(product, announcement, historical_results):
    if not reopening_allowed(product, announcement):
        return None

    isin = announcement.get("isin")
    maturity = announcement.get("maturity_date")
    current_auction_date = announcement.get("auction_date")

    if not isin or not maturity:
        return None

    for result in historical_results:
        if result.get("isin") != isin:
            continue

        if result.get("maturity_date") != maturity:
            continue

        old_date = result.get("auction_date")

        if old_date and current_auction_date and old_date != current_auction_date:
            return {
                "previous_auction_date": old_date,
                "previous_isin": isin,
                "previous_maturity_date": maturity,
                "previous_result_id": stable_id(result),
            }

    return None


# =========================================================
# AUCTION ROUND CLASSIFICATION
# =========================================================

def classify_announcements(product_data):
    announcements = product_data["announcements"]
    results = product_data["results"]

    for announcement in announcements:
        auction_date = announcement.get("auction_date")
        isin = announcement.get("isin")

        # Never infer a round from submission deadline.
        if not auction_date:
            announcement["status"] = "Awaiting Results"
            announcement["status_reason"] = (
                "Auction date is not confirmed."
            )
            continue

        same_round_results = [
            result for result in results
            if result.get("auction_date") == auction_date
        ]

        matching_result = next(
            (
                result for result in same_round_results
                if isin and result.get("isin") == isin
            ),
            None
        )

        if matching_result:
            if is_zero_result(matching_result):
                announcement["status"] = "Cancelled"
                announcement["status_reason"] = (
                    "Matching result contains zero numeric amounts."
                )
            else:
                announcement["status"] = "Published"
                announcement["status_reason"] = (
                    "Matching ISIN and auction date found."
                )

            announcement["matched_result_id"] = stable_id(
                matching_result
            )

        elif same_round_results:
            announcement["status"] = "Cancelled"
            announcement["status_reason"] = (
                "Other results from the same product and auction "
                "round were published, but this ISIN was absent."
            )

        else:
            announcement["status"] = "Awaiting Results"
            announcement["status_reason"] = (
                "No results found for this auction round."
            )


# =========================================================
# HISTORICAL STORAGE
# =========================================================

def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "schema_version": 2,
            "created_at": now_utc(),
            "updated_at": now_utc(),
            "legacy_snapshots": [],
            "products": {}
        }

    with open(STATE_FILE, "r", encoding="utf-8") as file:
        old_data = json.load(file)

    # Preserve the previous format without discarding its contents.
    if old_data.get("schema_version") != 2:
        return {
            "schema_version": 2,
            "created_at": now_utc(),
            "updated_at": now_utc(),
            "legacy_snapshots": [old_data],
            "products": {}
        }

    old_data.setdefault("legacy_snapshots", [])
    old_data.setdefault("products", {})

    return old_data


def merge_records(existing, incoming):
    """
    Merge by stable record identity.
    Existing historical records are retained.
    """
    records = {}

    for item in existing:
        records[stable_id(item)] = item

    for item in incoming:
        key = stable_id(item)

        if key in records:
            # Update the existing record with newly extracted fields.
            merged = dict(records[key])
            merged.update({
                k: v for k, v in item.items()
                if v is not None
            })
            records[key] = merged
        else:
            records[key] = item

    return list(records.values())


def update_history(state, current_data):
    for product, data in current_data.items():
        product_history = state["products"].setdefault(
            product,
            {
                "announcements": [],
                "results": [],
                "page_last_updated": None,
                "last_checked": None
            }
        )

        product_history["announcements"] = merge_records(
            product_history["announcements"],
            data["announcements"]
        )

        product_history["results"] = merge_records(
            product_history["results"],
            data["results"]
        )

        if data.get("page_last_updated"):
            product_history["page_last_updated"] = (
                data["page_last_updated"]
            )

        product_history["last_checked"] = now_utc()

    state["updated_at"] = now_utc()
    return state


def save_state(state):
    temporary_file = STATE_FILE + ".tmp"

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2,
            default=str
        )

    os.replace(temporary_file, STATE_FILE)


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

    print("Requesting all six auction sources from Gemini...")

    for product, url in SOURCES.items():
        data = fetch_source(client, product, url)

        classify_announcements(data)

        # Detect possible reopening against historical results
        # from previous saved runs.
        historical_results = state.get("products", {}).get(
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
            f"{product}: "
            f"{len(data['announcements'])} announcements, "
            f"{len(data['results'])} results"
        )

        for announcement in data["announcements"]:
            print(
                product,
                "|",
                announcement.get("tenor"),
                "|",
                announcement.get("isin"),
                "|",
                announcement.get("status"),
                "| Reopening:",
                bool(announcement.get("reopening"))
            )

    state = update_history(state, current_data)
    save_state(state)

    total_announcements = sum(
        len(data["announcements"])
        for data in current_data.values()
    )

    total_results = sum(
        len(data["results"])
        for data in current_data.values()
    )

    statuses = {}

    for data in current_data.values():
        for announcement in data["announcements"]:
            status = announcement.get("status", "Unknown")
            statuses[status] = statuses.get(status, 0) + 1

    print("\nSUCCESS: All six sources processed.")
    print("Current announcements:", total_announcements)
    print("Current results:", total_results)
    print("Current status summary:", statuses)
    print("Historical state saved:", STATE_FILE)
    print("NO TELEGRAM MESSAGES SENT")


if __name__ == "__main__":
    main()
