
import os
import json
from datetime import datetime
from google import genai

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"
STATE_FILE = "last_result.json"


def main():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    client = genai.Client(api_key=api_key)

    prompt = f"""
Read the latest published EGP Treasury Bills auction results
from this official URL:
{CBE_URL}

Return ONLY valid JSON with this structure:

{{
  "page_accessed": true,
  "source_url": "{CBE_URL}",
  "page_last_updated": "DD Mon YYYY",
  "auctions": [
    {{
      "auction_date": "DD/MM/YYYY",
      "tenor_days": 91,
      "submitted": {{
        "nominal_value_egp": 0,
        "number_of_bids": 0,
        "min_yield": 0,
        "max_yield": 0,
        "weighted_avg_yield": 0
      }},
      "accepted": {{
        "nominal_value_egp": 0,
        "number_of_bids": 0,
        "min_yield": 0,
        "max_yield": 0,
        "weighted_avg_yield": 0
      }}
    }}
  ]
}}

Include all available latest published tenors.
Do not invent numbers.
If access fails, page_accessed must be false and auctions empty.
"""

    print("Requesting auction data from Gemini...")

    response = client.interactions.create(
        model="gemini-3.5-flash-lite",
        input=prompt,
        tools=[{"type": "url_context"}],
        store=False
    )

    if response.status != "completed":
        raise RuntimeError("Gemini interaction did not complete.")

    raw = response.output_text or ""
    data = json.loads(raw.strip())

    if data.get("page_accessed") is not True:
        raise RuntimeError("CBE page was not accessed.")

    auctions = data.get("auctions")

    if not isinstance(auctions, list) or not auctions:
        raise RuntimeError("No auction results returned.")

    seen_tenors = set()

    for auction in auctions:
        tenor = auction["tenor_days"]

        if not isinstance(tenor, int) or tenor <= 0:
            raise ValueError("Invalid tenor.")

        if tenor in seen_tenors:
            raise ValueError(f"Duplicate tenor: {tenor}")

        seen_tenors.add(tenor)

        datetime.strptime(auction["auction_date"], "%d/%m/%Y")

        for section in ("submitted", "accepted"):
            values = auction[section]

            required = [
                "nominal_value_egp",
                "number_of_bids",
                "min_yield",
                "max_yield",
                "weighted_avg_yield"
            ]

            for field in required:
                value = values[field]

                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f"Invalid {field} for tenor {tenor}")

                if value < 0:
                    raise ValueError(f"Negative {field} for tenor {tenor}")

            if values["number_of_bids"] <= 0:
                raise ValueError("Invalid number of bids.")

            if values["min_yield"] > values["max_yield"]:
                raise ValueError("Minimum yield exceeds maximum yield.")

    # Save validated results
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)

    print("\nSUCCESS: Auction data passed validation.")
    print("Page updated:", data.get("page_last_updated"))
    print("Number of tenors:", len(auctions))
    print("Saved monitoring state:", STATE_FILE)

    for auction in sorted(auctions, key=lambda x: x["tenor_days"]):
        print(
            f'{auction["tenor_days"]} Days | '
            f'Date: {auction["auction_date"]} | '
            f'Accepted Avg: {auction["accepted"]["weighted_avg_yield"]}%'
        )

    print("\nVALIDATION AND SAVE COMPLETED")


if __name__ == "__main__":
    main()
