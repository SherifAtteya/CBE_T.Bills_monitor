def announcement_match(a, b):
    isin_a = a.get("isin")
    isin_b = b.get("isin")

    if not isin_a or not isin_b or isin_a != isin_b:
        return False

    round_a = a.get("auction_round_date")
    round_b = b.get("auction_round_date")

    # If both auction rounds are known, they must be identical.
    if round_a and round_b:
        return round_a == round_b

    issue_a = a.get("issue_date")
    issue_b = b.get("issue_date")

    maturity_a = a.get("maturity_date")
    maturity_b = b.get("maturity_date")

    # Never merge records with conflicting known issue dates.
    if issue_a and issue_b and issue_a != issue_b:
        return False

    # Never merge records with conflicting known maturity dates.
    if maturity_a and maturity_b and maturity_a != maturity_b:
        return False

    # If issue dates match, this is the same announcement.
    if issue_a and issue_b and issue_a == issue_b:
        return True

    # If issue date is missing, matching maturity can help identify it.
    if maturity_a and maturity_b and maturity_a == maturity_b:
        return True

    return False
