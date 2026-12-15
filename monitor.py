
import os
import json
import hashlib
import requests
from bs4 import BeautifulSoup

CBE_URL = "https://www.cbe.org.eg/en/auctions/egp-t-bills"
STATE_FILE = "last_result.json"

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]


def send_telegram(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    response = requests.post(
        url,
        data={
            "chat_id": CHAT_ID,
            "text": message,
            "disable_web_page_preview": True
        },
        timeout=30
    )
    response.raise_for_status()


def get_cbe_results():
    response = requests.get(
        CBE_URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=40
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    page_text = " ".join(soup.stripped_strings)

    start = page_text.lower().find("results")
    end = page_text.lower().find("view historical data", start)

    if start == -1:
        raise RuntimeError("CBE results section was not found.")

    if end == -1:
        end = len(page_text)

    results = page_text[start:end].strip()

    if "Accepted Bids" not in results or "Auction Date" not in results:
        raise RuntimeError(
            "CBE results are not complete yet or the page format changed."
        )

    return results


def main():
    results = get_cbe_results()
    fingerprint = hashlib.sha256(results.encode("utf-8")).hexdigest()

    old_fingerprint = None

    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            old_fingerprint = json.load(file).get("fingerprint")

    if old_fingerprint is None:
        message = (
            "تم تشغيل مراقبة عطاءات أذون الخزانة المصرية بنجاح.\n\n"
            "تم تسجيل النتائج الحالية كنقطة بداية. "
            "سيتم إرسال تنبيه عند اكتشاف تغيير جديد.\n\n"
            + results[:3000]
        )
        send_telegram(message)

    elif fingerprint != old_fingerprint:
        message = (
            "تنبيه: تم اكتشاف تغيير في نتائج عطاءات أذون الخزانة "
            "على موقع البنك المركزي المصري.\n\n"
            + results[:3000]
            + "\n\nالمصدر الرسمي:\n"
            + CBE_URL
        )
        send_telegram(message)

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(
            {"fingerprint": fingerprint},
            file,
            ensure_ascii=False,
            indent=2
        )


if __name__ == "__main__":
    main()
