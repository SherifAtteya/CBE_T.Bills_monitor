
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
    Read this exact Central Bank of Egypt page:
    {CBE_URL}

    Retrieve the latest published EGP Treasury Bills auction results.

    Extract for each tenor:
    - Auction Date
    - Tenor in days
    - Submitted Bids:
      Nominal Value, Number of Bids, Min Yield,
      Max Yield, Weighted Average Yield
    - Accepted Bids:
      Nominal Value, Number of Bids, Min Yield,
      Max Yield, Weighted Average Yield

    Also provide the page last updated date if available.

    Rules:
    1. Use the actual page content, not guessed information.
    2. Do not invent or estimate any figures.
    3. If the page cannot be accessed, write:
       PAGE NOT ACCESSED.
    4. Include the source URL.
    5. Clearly identify the auction dates.
    """

    print("Sending request through Gemini Interactions API...")

    interaction = client.interactions.create(
        model="gemini-3.5-flash-lite",
        input=prompt,
        tools=[
            {"type": "url_context"}
        ],
        store=False
    )

    print("\n========== GEMINI RESPONSE ==========")
    print(interaction.output_text or "No text returned.")

    print("\n========== INTERACTION STATUS ==========")
    print(interaction.status)

    print("\nGEMINI TEST COMPLETED")

if __name__ == "__main__":
    main()
