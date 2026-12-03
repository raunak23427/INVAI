"""Copy the app's fictional vendors and build isolated benchmark procurement data."""
import csv
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from collections import Counter

HERE = Path(__file__).resolve().parent
SPLITS = {"dev": (1, 2, 3, 4, 5, 6, 7, 8), "validation": (9, 10, 11), "test": (12, 13, 14)}
COUNTRIES = (("US", "USD", "00-{n:07d}"), ("CA", "CAD", "{n:09d}RT0001"),
             ("DE", "EUR", "DE{n:09d}"), ("FR", "EUR", "FR00{n:09d}"),
             ("ES", "EUR", "ESA{n:08d}"))


def read_csv(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_labels(root):
    return [row for split in SPLITS for row in
            json.loads((root / split / "labels.json").read_text(encoding="utf-8"))]


def reference():
    source = read_csv(HERE.parent / "data/vendors.csv")
    if len(source) != 200:
        raise ValueError("The checked-in app vendor master must contain exactly 200 vendors.")
    vendors, orders, lines = [], [], []
    layouts_by_approval = Counter()
    first_approved = set()
    for index, row in enumerate(source):
        split = "dev" if index < 120 else "validation" if index < 160 else "test"
        group = split, row["approved"]
        layout = SPLITS[split][layouts_by_approval[group] % len(SPLITS[split])]
        layouts_by_approval[group] += 1
        no_po = row["approved"] == "true" and (layout not in first_approved or index % 13 == 0)
        if row["approved"] == "true":
            first_approved.add(layout)
        country, currency, tax_format = COUNTRIES[index % 5]
        ident = row["vendor_id"]
        vendors.append({
            "vendor_id": ident, "legal_name": row["legal_name"], "trade_name": row["dba_name"],
            "legacy_name": f"{row['dba_name']} Legacy Division",
            "country": country, "currency": currency, "status": "approved" if row["approved"] == "true" else "blocked",
            "tax_id": tax_format.format(n=index + 1), "bank_last4": row["bank_account_last4"],
            "bank_country": country, "remit_address": row["remit_address"] if country == "US"
            else f"Suite {101 + index}, Test Commerce Park, {country}",
            "contact_email_domain": f"supplier-{ident.lower()}.example",
            "payment_terms": row["payment_terms"], "layout_family": layout, "split": split,
            "no_po": no_po, "category": row["service_category"],
        })
        for offset in range(3 + index % 4):
            code = f"TP-{ident[1:]}-{offset + 1:02d}"
            status = ("open", "partial", "closed", "cancelled", "expired", "open")[offset]
            price = Decimal(24 + (index % 12) * 7) + Decimal(".25")
            second = price + Decimal("12.50")
            orders.append({"po_number": code, "vendor_id": ident, "amount": f"{price * 12 + second * 8:.2f}",
                           "amount_invoiced": "0.00", "status": status, "currency": currency,
                           "issue_date": (date(2026, 10, 1) + timedelta(days=index % 9)).isoformat()})
            for line, unit_price, quantity in ((1, price, 12), (2, second, 8)):
                lines.append({"po_number": code, "code": f"{ident}-{line}", "description":
                              "Scheduled service visit" if line == 1 else "Contract supply kit",
                              "qty": quantity, "unit_price": f"{unit_price:.2f}"})
    validate(vendors, orders, lines)
    return vendors, orders, lines


def validate(vendors, orders, lines):
    assert Counter(row["split"] for row in vendors) == {"dev": 120, "validation": 40, "test": 40}
    ids = {row["vendor_id"] for row in vendors}
    assert len(ids) == len(vendors) == len({row["tax_id"] for row in vendors})
    for family in range(1, 15):
        assert len({row["split"] for row in vendors if row["layout_family"] == family}) == 1
    assert len({row["po_number"] for row in orders}) == len(orders)
    assert all(3 <= count <= 6 for count in Counter(row["vendor_id"] for row in orders).values())
    assert {row["vendor_id"] for row in orders} == ids
    amounts = Counter()
    for line in lines:
        amounts[line["po_number"]] += Decimal(line["unit_price"]) * line["qty"]
    assert all(amounts[row["po_number"]] == Decimal(row["amount"]) for row in orders)


if __name__ == "__main__":
    vendors, orders, lines = reference()
    print(f"{len(vendors)} vendors, {len(orders)} orders, {len(lines)} PO lines, 14 isolated layouts")
