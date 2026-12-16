
import requests
from bs4 import BeautifulSoup

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    print("Starting CBE website diagnostic...")

    try:
        response = requests.get(
            CBE_URL,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9"
            },
            timeout=40
        )

        print("HTTP Status:", response.status_code)
        print("Final URL:", response.url)
        print("Content Type:", response.headers.get("Content-Type"))
        print("Page Size:", len(response.text))

        response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")

        print("\n--- PAGE TITLE ---")
        print(soup.title.get_text(strip=True) if soup.title else "No title")

        print("\n--- TABLE COUNT ---")
        print(len(soup.find_all("table")))

        page_text = " ".join(soup.stripped_strings)

        keywords = [
            "results",
            "auction date",
            "accepted bids",
            "accepted amount",
            "minimum",
            "maximum",
            "average",
            "historical data"
        ]

        print("\n--- KEYWORD CHECK ---")
        for word in keywords:
            print(f"{word}: {word.lower() in page_text.lower()}")

        print("\n--- PAGE TEXT SAMPLE ---")
        print(page_text[:5000])

        print("\n--- JAVASCRIPT FILES ---")
        scripts = soup.find_all("script", src=True)
        for script in scripts[:15]:
            print(script.get("src"))

        print("\nDIAGNOSTIC COMPLETED")

    except Exception as error:
        print("\nDIAGNOSTIC FAILED:")
        print(type(error).__name__, str(error))
        raise

if __name__ == "__main__":
    main()
