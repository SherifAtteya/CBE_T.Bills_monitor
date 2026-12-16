
import os
import json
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

Read all SIX official CBE pages below using URL context:

{urls}

For EACH page, extract TWO separate sections:
1. Announcement / Issuance data.
2. Published auction Results data.

Return ONLY valid JSON. No Markdown and no explanations.

Required structure:

{{
  "page_accessed": true,
  "checked_at": "ISO date and time",
  "sources": {{
    "t_bills": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }},
    "bonds_fixed": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }},
    "bonds_frn": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }},
    "bonds_zero": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }},
    "sukuk_fixed": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }},
    "sukuk_floating": {{
      "page_last_updated": null,
      "announcements": [],
      "results": []
    }}
  }}
}}

Every announcement record must contain:
- isin
- tenor
- tenor_unit (days or years)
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

Rules:
- Preserve original numerical precision.
- Amounts must be expressed in EGP millions (Mio).
- Do not round monetary amounts.
- Use null for unavailable fields, never invent values.
- Do not confuse coupon with yield or sukuk return.
- Keep Fixed, FRN and Zero Coupon separate.
- Keep Fixed and Floating Sukuk separate.
- Match announcement and result records using ISIN whenever possible.
- Include all records currently visible on each page, not just one tenor.
- An empty results section must remain an empty array.
- Do not classify missing results as cancelled at this stage.
- If a page cannot be accessed, set its source_accessed field to false.
- Never substitute data from another product or another currency.

Add source_accessed: true or false inside every source object.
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
        raise RuntimeError("Gemini could not access the auction sources.")

    extracted_sources = data.get("sources")

    if not isinstance(extracted_sources, dict):
        raise RuntimeError("Invalid sources structure.")

    required_sources = set(SOURCES.keys())

    if set(extracted_sources.keys()) != required_sources:
        raise RuntimeError("One or more auction sources are missing.")

    total_announcements = 0
    total_results = 0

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

        total_announcements += len(announcements)
        total_results += len(results)

        print(
            f"{name}: "
            f"{len(announcements)} announcements, "
            f"{len(results)} results"
        )

    data["source_urls"] = SOURCES
    data["checked_at"] = datetime.now(timezone.utc).isoformat()

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    print("\nSUCCESS: All six sources passed validation.")
    print("Total announcements:", total_announcements)
    print("Total published results:", total_results)
    print("Saved:", STATE_FILE)
    print("\nDATA EXTRACTION COMPLETED")


if __name__ == "__main__":
    main()
