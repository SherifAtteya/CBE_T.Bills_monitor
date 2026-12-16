

import os
from google import genai

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    client = genai.Client(api_key=api_key)

    prompt = f"""
Read the latest published EGP Treasury Bills auction results
from this official Central Bank of Egypt URL:

{CBE_URL}

Return ONLY valid JSON. No Markdown and no explanations.

Use exactly this structure:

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

Rules:
- Include all available published tenors.
- Use numeric values, not formatted strings.
- Do not invent or estimate any figures.
- Use the latest published auction results, not future announcements.
- If the page cannot be accessed, return page_accessed as false
  and auctions as an empty array.
- Do not include historical auctions unless they are the latest
  published results.
"""

    print("Requesting structured auction data...")

    response = client.interactions.create(
        model="gemini-3.5-flash-lite",
        input=prompt,
        tools=[{"type": "url_context"}],
        store=False
    )

    print("\n========== STRUCTURED GEMINI DATA ==========")
    print(response.output_text or "No output returned.")

    print("\nINTERACTION STATUS:", response.status)

if __name__ == "__main__":
    main()
