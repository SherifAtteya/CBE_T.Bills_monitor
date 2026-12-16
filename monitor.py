

import os
from google import genai

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    api_key = os.environ.get("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing.")

    print("Connecting to Gemini...")

    client = genai.Client(api_key=api_key)

    prompt = f"""
    Open and read this exact official Central Bank of Egypt page:
    {CBE_URL}

    I need the latest published EGP Treasury Bills auction results.

    Extract:
    - Auction Date
    - Tenor (days)
    - Submitted Bids: Nominal Value, Number of Bids,
      Min Yield, Max Yield, Weighted Average Yield
    - Accepted Bids: Nominal Value, Number of Bids,
      Min Yield, Max Yield, Weighted Average Yield

    Important:
    1. Use only information actually retrieved from the URL.
    2. Do not invent or estimate any numbers.
    3. Include the page's last updated date if available.
    4. If you cannot access the page or retrieve its results,
       say clearly: PAGE NOT ACCESSED.
    5. Report the retrieved source URL.
    """

    print("Sending URL to Gemini...")

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config={
            "tools": [{"url_context": {}}]
        }
    )

    print("\n========== GEMINI RESPONSE ==========")
    print(response.text or "No text returned.")

    print("\n========== URL RETRIEVAL METADATA ==========")

    if response.candidates:
        metadata = response.candidates[0].url_context_metadata
        print(metadata)
    else:
        print("No candidate metadata.")

    print("\nGEMINI TEST COMPLETED")

if __name__ == "__main__":
    main()
