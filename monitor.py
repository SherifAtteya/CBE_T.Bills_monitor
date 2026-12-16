
import requests
import re

URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )
    response.raise_for_status()

    html = response.text

    print("HTTP STATUS:", response.status_code)
    print("HTML SIZE:", len(html))

    patterns = [
        r"Accepted Bids",
        r"Weighted Avg",
        r"auction",
        r"api/",
        r"api\\/",
        r"__NEXT_DATA__",
        r"application/json",
        r"EGT9980"
    ]

    for pattern in patterns:
        matches = list(re.finditer(pattern, html, re.IGNORECASE))
        print("\nPATTERN:", pattern)
        print("MATCHES:", len(matches))

        for match in matches[:2]:
            start = max(0, match.start() - 300)
            end = min(len(html), match.end() + 500)
            print(html[start:end])

    print("\nSOURCE INSPECTION COMPLETED")

if __name__ == "__main__":
    main()
