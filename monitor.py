

import os
import json
import re
from datetime import datetime, timezone
from google import genai

STATE_FILE = "last_result.json"

SOURCES = {
    "t_bills": "https://www.cbe.org.eg/en/auctions/egp-t-bills",
    "bonds_fixed": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-fixed-coupon",
    "bonds_frn": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-frn",
    "bonds_zero": "https://www.cbe.org.eg/en/auctions/egp-t-bonds-zero-coupon",
    "sukuk_fixed": "https://www.cbe.org.eg/en/auctions/egp-fixed-sukuk",
    "sukuk_floating": "https://www.cbe.org.eg/en/auctions/egp-floating-sukuk"
}

REOPENING_PRODUCTS = {
    "t_bills",
    "bonds_fixed",
    "bonds_frn",
    "bonds_zero",
    "sukuk_fixed",
    "sukuk_floating"
}


def normalize_date(value):
    if not value:
        return None

    value = str(value).strip()

    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass

    # Handles dates such as "Thursday, 17/12/2026"
    match = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", value)

    if match:
        try:
            return datetime.strptime(
                match.group(1), "%d/%m/%Y"
            ).date().isoformat()
        except ValueError:
            pass

    return None


def is_zero_result(result):
    numeric_fields = [
        "required_amount_mio",
        "submitted_amount_mio",
        "submitted_number_of_bids",
        "accepted_amount_mio",
        "accepted_number_of_bids"
    ]

    values = []

    for field in numeric_fields:
        value = result.get(field)

        if value is not None:
            try:
                values.append(float(value))
            except (ValueError, TypeError):
                pass

    return bool(values) and all(value == 0 for value in values)


def analyze_source(source_name, source):
    announcements = source.get("announcements", [])
    results = source.get("results", [])

    analyzed = []

    for announcement in announcements:
        announcement = dict(announcement)

        deadline = normalize_date(
            announcement.get("submission_deadline")
        )

        announcement_isin = announcement.get("isin")
        announcement_maturity = normalize_date(
            announcement.get("maturity_date")
        )

        # Results belonging to the same auction round.
        round_results = [
            result for result in results
            if normalize_date(result.get("auction_date")) == deadline
        ] if deadline else []

        # Exact ISIN match within the same auction round.
        matched_results = [
            result for result in round_results
            if announcement_isin
            and result.get("isin") == announcement_isin
        ]

        if matched_results:
            matched_result = matched_results[0]

            if is_zero_result(matched_result):
                status = "Cancelled"
            else:
                status = "Published"

        elif round_results:
            # Other results in this round were published,
            # but this announced auction has no matching result.
            status = "Cancelled"
            matched_result = None

        else:
            # No results for this round yet.
            status = "Awaiting Results"
            matched_result = None

        # Detect possible reopening of an existing issuance.
        reopening_candidate = False

        if source_name in REOPENING_PRODUCTS and announcement_isin:
            for old_result in results:
                if old_result.get("isin") != announcement_isin:
                    continue

                old_maturity = normalize_date(
                    old_result.get("maturity_date")
                )

                if (
                    announcement_maturity
                    and old_maturity == announcement_maturity
                    and normalize_date(old_result.get("auction_date"))
                    != deadline
                ):
                    reopening_candidate = True
                    break

        announcement["auction_status"] = status
        announcement["auction_round_date"] = deadline
        announcement["reopening_candidate"] = reopening_candidate

        if matched_result:
            announcement["matched_result_auction_date"] = (
                matched_result.get("auction_date")
            )
        else:
            announcement["matched_result_auction_date"] = None

        analyzed.append(announcement)

    return analyzed


def main():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    client = genai.Client(api_key=api_key)

    urls = "\n".join(
        f"{name}: {url}" for name, url in SOURCES.items()
    )

    prompt = f"""
You are extracting official Egyptian government auction data.

Read all SIX official CBE pages using URL context:

{urls}

Return ONLY valid JSON. No Markdown or explanations.

Required structure:

{{
  "page_accessed": true,
  "sources": {{
    "t_bills": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }},
    "bonds_fixed": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }},
    "bonds_frn": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }},
    "bonds_zero": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }},
    "sukuk_fixed": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }},
    "sukuk_floating": {{
      "page_last_updated": null,
      "source_accessed": true,
      "announcements": [],
      "results": []
    }}
  }}
}}

Every announcement record must contain:
- isin
- tenor
- tenor_unit
- announced_amount_mio
- issue_date
- maturity_date
- submission_deadline
- coupon_rate
- coupon_at_issuance
- return_rate
- benchmark
- indicative_spread

Every results record must contain:
- isin
- auction_date
- issue_date
- maturity_date
- tenor
- tenor_unit
- required_amount_mio
- submitted_amount_mio
- submitted_number_of_bids
- submitted_min_yield
- submitted_max_yield
- submitted_weighted_avg_yield
- accepted_amount_mio
- accepted_number_of_bids
- accepted_min_yield
- accepted_max_yield
- accepted_weighted_avg_yield
- coupon_rate
- coupon_at_issuance
- benchmark_at_issuance
- spread
- return_rate

IMPORTANT RULES:

1. Extract announcements and published results separately.
2. Include all currently visible records on each page.
3. Preserve original numerical precision.
4. Amounts must be in EGP millions (Mio).
5. Use null for unavailable fields. Never invent values.
6. Do not confuse coupon, yield and sukuk return.
7. Keep all six products separate.
8. Match records using exact ISIN whenever possible.
9. Treasury bonds, sovereign sukuk and 364-day T-Bills
   may be reopenings of existing issuances.
10. For reopenings, preserve the original ISIN and maturity
    where the official page shows them. Do not invent a new ISIN.
11. Do not treat historical results as results of a newer
    auction merely because the tenor is the same.
12. Results must retain their actual auction dates.
13. Do not classify cancellations. The Python program
    will determine auction status.
14. If a page cannot be accessed, set source_accessed to false.
15. Never substitute data from another product or currency.
"""

    print("Requesting all six auction sources from Gemini...")

    response = client.interactions.create(
        model="gemini-3.5-flash-lite",
        input=prompt,
        tools=[{"type": "url_context"}],
        store=False
    )

    if response.status != "completed":
        raise RuntimeError("Gemini interaction did not complete.")

    raw = (response.output_text or "").strip()

    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1]
        raw = raw.rsplit("```", 1)[0].strip()

    data = json.loads(raw)

    if data.get("page_accessed") is not True:
        raise RuntimeError("Gemini could not access the sources.")

    extracted_sources = data.get("sources")

    if not isinstance(extracted_sources, dict):
        raise RuntimeError("Invalid sources structure.")

    if set(extracted_sources.keys()) != set(SOURCES.keys()):
        raise RuntimeError("One or more sources are missing.")

    total_announcements = 0
    total_results = 0
    status_counts = {
        "Published": 0,
        "Cancelled": 0,
        "Awaiting Results": 0
    }

    for name in SOURCES:
        source = extracted_sources[name]

        if source.get("source_accessed") is not True:
            raise RuntimeError(f"Source access failed: {name}")

        announcements = source.get("announcements")
        results = source.get("results")

        if not isinstance(announcements, list):
            raise RuntimeError(f"Invalid announcements: {name}")

        if not isinstance(results, list):
            raise RuntimeError(f"Invalid results: {name}")

        analyzed = analyze_source(name, source)

        source["announcements"] = analyzed

        for announcement in analyzed:
            status = announcement["auction_status"]
            status_counts[status] += 1

            print(
                f"{name} | "
                f"{announcement.get('tenor')} "
                f"{announcement.get('tenor_unit')} | "
                f"{announcement.get('isin')} | "
                f"{status} | "
                f"Reopening candidate: "
                f"{announcement.get('reopening_candidate')}"
            )

        total_announcements += len(analyzed)
        total_results += len(results)

        print(
            f"{name}: "
            f"{len(analyzed)} announcements, "
            f"{len(results)} results"
        )

    data["source_urls"] = SOURCES
    data["checked_at"] = datetime.now(timezone.utc).isoformat()

    data["analysis_summary"] = {
        "total_announcements": total_announcements,
        "total_results": total_results,
        "status_counts": status_counts
    }

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    print("\nSUCCESS: All six sources passed validation.")
    print("Total announcements:", total_announcements)
    print("Total published results:", total_results)
    print("Status summary:", status_counts)
    print("Saved:", STATE_FILE)
    print("\nNO TELEGRAM MESSAGES SENT")


if __name__ == "__main__":
    main()
