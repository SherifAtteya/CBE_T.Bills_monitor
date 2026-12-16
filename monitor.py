

import requests
from bs4 import BeautifulSoup

URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    keywords = [
        "Results",
        "Auction Date",
        "Accepted Bids",
        "Submitted Bids",
        "Weighted Avg. Yield"
    ]

    for keyword in keywords:
        print("\n==========", keyword, "==========")

        found = soup.find_all(
            string=lambda text: text and keyword.lower() in text.lower()
        )

        print("Matches:", len(found))

        for item in found[:3]:
            element = item.parent

            for level in range(4):
                if element is None:
                    break

                print(
                    "LEVEL", level,
                    "TAG:", element.name,
                    "CLASS:", element.get("class"),
                    "ID:", element.get("id"),
                    "TEXT:", element.get_text(" ", strip=True)[:500]
                )

                element = element.parent

    print("\nINSPECTION COMPLETED")

if __name__ == "__main__":
    main()
