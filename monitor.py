
import requests
from bs4 import BeautifulSoup

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    response = requests.get(
        CBE_URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    tables = soup.find_all("table")

    print("TOTAL TABLES:", len(tables))

    for index, table in enumerate(tables, start=1):
        print(f"\n========== TABLE {index} ==========")

        rows = table.find_all("tr")

        for row in rows:
            cells = row.find_all(["th", "td"])
            values = [
                cell.get_text(" ", strip=True)
                for cell in cells
            ]

            if values:
                print(" | ".join(values))

    print("\nTABLE INSPECTION COMPLETED")

if __name__ == "__main__":
    main()
