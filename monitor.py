
import requests

URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"

def main():
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )

    print("STATUS:", response.status_code)
    print("FINAL URL:", response.url)
    print("HEADERS:", dict(response.headers))
    print("BODY:")
    print(repr(response.text))

if __name__ == "__main__":
    main()
