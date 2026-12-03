"""Build the fictional supplier portfolio without replacing original records."""
import csv
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import random
import re

DATA = Path(__file__).with_name("data")
START, END = 7, 200
FIRST_PO = 2001
CENT = Decimal("0.01")
CITIES = [
    ("Austin", "TX", "78701", 512), ("Denver", "CO", "80202", 303),
    ("Long Beach", "CA", "90802", 562), ("Newark", "NJ", "07102", 973),
    ("Portland", "OR", "97204", 503), ("Phoenix", "AZ", "85004", 602),
    ("Seattle", "WA", "98101", 206), ("Boston", "MA", "02108", 617),
    ("Raleigh", "NC", "27601", 919), ("Tampa", "FL", "33602", 813),
    ("Minneapolis", "MN", "55401", 612), ("Kansas City", "MO", "64106", 816),
    ("Pittsburgh", "PA", "15222", 412), ("Detroit", "MI", "48226", 313),
    ("San Diego", "CA", "92101", 619), ("Providence", "RI", "02903", 401),
    ("Boise", "ID", "83702", 208), ("Nashville", "TN", "37219", 615),
    ("Milwaukee", "WI", "53202", 414), ("Richmond", "VA", "23219", 804),
]
STREETS = (
    "Foundry Lane", "Millrace Drive", "Cedar Run", "Harbor Exchange", "Quarry Road",
    "Orchard Way", "Pioneer Court", "Gateway Avenue", "Granite Park Drive",
    "Rail Yard Road", "Brookside Circle", "Commerce Place", "Union Wharf", "Windsor Terrace",
)
FIRST_NAMES = ("Alicia", "Tariq", "Nina", "Noah", "Janelle", "Mateo", "Sana", "Derek",
               "Robin", "Emilia", "Ibrahim", "Jade", "Evan", "Tessa", "Jules", "Anika", "Luis")
LAST_NAMES = ("Carter", "Reyes", "Patel", "Nguyen", "Wells", "Hayes", "Ibarra", "Walsh",
              "Kim", "Bennett", "Vega", "Sharma", "Allen", "Park", "Bishop", "Hughes", "Flores")
BANKS = ("Timber Vale Commercial Bank", "Copper Meadow Trust", "Silver Harbor Business Bank",
         "Red Basin Community Bank", "Meridian Grove Bank", "Baystone Settlement Bank",
         "Windrow Business Trust", "Juniper Commerce Bank")
# Each trade supplies two coherent billable items and uses the corresponding receipt policy.
TRADES = [
    ("Industrial Supply", "Industrial consumables", "Operations", "Maya Chen", True,
     ("Bearing assembly kit", "kits", 90), ("Machine guard panel", "panels", 140)),
    ("Packaging", "Packaging and shipping materials", "Operations", "Maya Chen", True,
     ("Double wall carton pack", "packs", 26), ("Tamper resistant seal roll", "rolls", 15)),
    ("Lab Materials", "Laboratory consumables", "Research", "Iris Ford", True,
     ("Sample vial case", "cases", 74), ("Calibration solution set", "sets", 110)),
    ("Workplace Furnishings", "Office furniture and fixtures", "Facilities", "Colin Price", True,
     ("Ergonomic chair", "chairs", 195), ("Height adjustable desk base", "units", 210)),
    ("Electrical", "Electrical fittings and controls", "Facilities", "Colin Price", True,
     ("Three pole relay", "units", 67), ("Industrial cable reel", "reels", 150)),
    ("Printworks", "Commercial printing and labels", "Marketing", "Nadia Ross", True,
     ("Product sheet print lot", "lots", 85), ("Label proof set", "sets", 42)),
    ("Freight", "Freight and delivery services", "Logistics", "Priya Shah", True,
     ("Regional pallet delivery", "deliveries", 230), ("Liftgate handling", "stops", 45)),
    ("Environmental Testing", "Environmental field services", "Facilities", "Colin Price", True,
     ("Site sampling visit", "visits", 185), ("Water quality field panel", "panels", 120)),
    ("Building Services", "Building inspection and maintenance", "Facilities", "Colin Price", True,
     ("Preventive maintenance visit", "visits", 210), ("Equipment inspection", "inspections", 88)),
    ("Software", "Software licensing and support", "Engineering", "Daniel Rivera", False,
     ("Reporting workspace access", "seat-month", 38), ("Support workspace access", "seat-month", 58)),
    ("Data Services", "Data reporting and digitization", "Engineering", "Daniel Rivera", False,
     ("Indexing job", "jobs", 125), ("Validation report", "reports", 78)),
    ("Learning Studio", "Training and instructional design", "People", "Leah Ortiz", False,
     ("Workshop facilitation", "sessions", 260), ("Participant materials pack", "packs", 32)),
    ("Safety Equipment", "Worksite safety equipment", "Operations", "Maya Chen", True,
     ("Fall protection kit", "kits", 130), ("Eye protection case", "cases", 49)),
    ("Foodservice", "Breakroom and catering supplies", "Workplace", "Leah Ortiz", True,
     ("Compostable serviceware case", "cases", 55), ("Reusable tray set", "sets", 68)),
    ("Specialty Metals", "Fabricated metal stock", "Operations", "Maya Chen", True,
     ("Aluminum channel bundle", "bundles", 149), ("Stainless bracket set", "sets", 95)),
    ("Graphic Studio", "Creative production and design", "Marketing", "Nadia Ross", False,
     ("Layout production brief", "briefs", 165), ("Campaign asset revision", "revisions", 75)),
]
ROOTS = (
    "Alder Span", "Arbor Finch", "Ashen Brook", "Aspen Ledger", "Banner Trace", "Bay Laurel",
    "Birch Lantern", "Black Sedge", "Blue Tern", "Boreal Field", "Bracken Vale", "Bramble Point",
    "Bright Shoal", "Bronze Trestle", "Brook Reed", "Cairn Row", "Canyon Lark", "Cedar Meridian",
    "Chalk Bluff", "Cinder Hollow", "Clear Estuary", "Cloud Fern", "Coal Ridge", "Copper Thicket",
    "Coral Mill", "Crescent March", "Crown Alder", "Dewstone", "Drift Elm", "Dune Osprey",
    "East Barrow", "Echo Orchard", "Elm Ledger", "Ever Slope", "Fair Aster", "Fallow Bridge",
    "Far Meadow", "Fern Atlas", "Field Kestrel", "Fir Lantern", "Flint Moor", "Foxtail Foundry",
    "Gannet Cove", "Garnet Ash", "Glass Heron", "Golden Ledge", "Granite Finch", "Gray Juniper",
    "Green Cairn", "Grove Beacon", "Harbor Sedge", "Hawthorn Bend", "Hearth Pine", "Hemlock Vale",
    "Hidden Acre", "High Oriel", "Hollow Reed", "Iron Plover", "Ivory Run", "Juniper Shoal",
    "Keel Maple", "Kestrel Wood", "Kingfisher Run", "Lake Wren", "Larch Beacon", "Lark Thistle",
    "Laurel Shelf", "Linden Bough", "Little Cairn", "Loam Crest", "Long Alder", "Mallow Ridge",
    "Maple Lantern", "Marl Cove", "Marsh Juniper", "Meadow Wren", "Meridian Birch", "Mill Alder",
    "Mist Quarry", "Moon Alder", "Moss Bridge", "Narrow Elm", "New Tern", "North Hay",
    "Oak Estuary", "Ochre Hill", "Old Lantern", "Onyx Bluff", "Open Meadow", "Orchard Rill",
    "Osprey Yard", "Otter Brook", "Overlook Pine", "Pebble Reach", "Pine Meridian", "Plover Flint",
    "Prairie Ledge", "Quartz Lantern", "Quiet Elm", "Rain Foundry", "Raven Spire", "Red Fescue",
    "Reed Oriel", "River Aster", "Rock Wren", "Rose Quarry", "Rowan Peak", "Rush Lantern",
    "Sable Brake", "Sage Flint", "Salt Birch", "Sand Alder", "Scarlet Moor", "Sedge Beacon",
    "Shale Landing", "Silver Marrow", "Slate Tern", "Snow Finch", "Solstice Reed", "South Tallow",
    "Sparrow Reach", "Spruce Gable", "Stone Aster", "Stone Kestrel", "Sundial Brook", "Swift Marl",
    "Tallow Crest", "Tamarack Knoll", "Tern Orchard", "Thicket North", "Thistle Pier", "Three Elms",
    "Timber Ledger", "Tin Osprey", "Topaz Lane", "Torch Alder", "Twin Ledges", "Umber Meadow",
    "Union Aster", "Vale Orchard", "Verdant Slate", "Vesper Bend", "Violet Cairn", "Walnut Beacon",
    "Water Elm", "Wave Hemlock", "West Finch", "Wheat Lark", "White Oriel", "Wild Quill",
    "Willow Arch", "Wind Laurel", "Winter Sedge", "Wood Lark", "Wren Archive", "Yarrow Shore",
    "Yellow Kestrel", "York Alder", "Zenith Brook", "Zinnia Ridge", "Acorn Passage", "Amber Bracken",
    "April Ridge", "Autumn Keel", "Balsam Switch", "Beech Lock", "Bellflower Hill", "Bluebell Wharf",
    "Boathouse Fern", "Boulder Haze", "Buttercup Vale", "Cattail Works", "Chert Landing", "Citron Vale",
    "Clover Porch", "Cricket Gate", "Dogwood Mile", "Eider Rest", "Ember Wake", "Fathom Trail",
    "Fleet Aster", "Frosted Ledge", "Gable Tern", "Golden Hush", "Gull Garden", "Heather Steps",
    "Hickory Wall", "Hushed Cedar", "Indigo Run", "Iris Landing", "Jasper Switch", "Jetty Willow",
    "Limestone Bend", "Lotus Spur",
)


def build_records():
    rng = random.Random(20261129)
    contacts = [(first, last) for first in FIRST_NAMES for last in LAST_NAMES]
    rng.shuffle(contacts)
    vendors, orders, lines = [], [], []
    po_base = date(2026, 9, 1)
    area_counts = Counter()
    for offset, number in enumerate(range(START, END + 1)):
        vendor_id = f"V{number:03d}"
        po_number = f"PO-{FIRST_PO + offset}"
        trade_index = rng.randrange(len(TRADES))
        trade, category, department, owner, receives, *items = TRADES[trade_index]
        root = ROOTS[offset]
        suffix, entity, classification = rng.choice((
            (" LLC", "Domestic limited liability company", "Partnership"),
            (" Inc.", "Domestic corporation", "C corporation"),
            (" Co.", "Domestic corporation", "S corporation"),
            ("", "Sole proprietor", "Individual or sole proprietor"),
        ))
        brand = f"{root} {trade}"
        slug = re.sub(r"[^a-z0-9]+", "-", root.lower())
        city, state, zip_code, area_code = rng.choice(CITIES)
        locality = f"{city}, {state} {zip_code}"
        phone = f"{area_code}-555-{150 + area_counts[area_code]:04d}"
        area_counts[area_code] += 1
        street = f"{rng.randrange(100, 9800)} {rng.choice(STREETS)}"
        address = f"{street}, Suite {rng.randrange(100, 780)}, {locality}"
        remit = rng.choice([address, f"PO Box {rng.randrange(1200, 29000)}, {locality}"])
        first, last = contacts[offset]
        terms_days = rng.choice((15, 30, 30, 45, 60))
        terms = f"NET {terms_days}"
        status = ("onboarding_hold" if number % 17 == 0 else "suspended" if number % 29 == 0
                  else "inactive" if number % 37 == 0 else "active")
        approved = status == "active"
        po_date = po_base + timedelta(days=rng.randrange(0, 61))
        reviewed = po_date - timedelta(days=rng.randrange(4, 45))
        risk = rng.choice(("low", "medium", "medium", "high")) if approved else "high"
        evidence = "signed receipt" if receives else "service confirmation"
        vendors.append(dict(
            vendor_id=vendor_id, legal_name=brand + suffix, dba_name=rng.choice((root, brand)),
            approved=str(approved).lower(), vendor_status=status, entity_type=entity, currency="USD",
            bank_account_last4=f"{(number * 83) % 10000:04d}",
            bank_name=rng.choice(BANKS) if approved else "Verification pending", bank_country="US",
            bank_change_verified_on=reviewed.isoformat() if approved else "",
            tax_id=f"00-{6700000 + number * 191:07d}",
            tax_form_status="W-9 on file" if approved else "W-9 under review",
            tax_classification=classification, registration_country="US",
            vendor_address=address, remit_address=remit, remit_contact_name=f"{first} {last}",
            ap_email=f"{rng.choice(('billing', 'invoices', 'remit', 'receivables', 'ar'))}@{slug}.example",
            phone=phone,
            website=f"https://{slug}.example", service_category=category, payment_terms=terms,
            payment_method=rng.choice(("ACH on verified master record", "Check to verified remit address"))
                           if approved else "Payment on hold",
            onboarding_date=(reviewed - timedelta(days=rng.randrange(35, 1140))).isoformat(),
            last_review_date=reviewed.isoformat(), risk_tier=risk,
            insurance_expiry=(date(2027, 1, 1) + timedelta(days=rng.randrange(5, 360))).isoformat()
                             if receives else "Not required for this service",
            internal_owner=owner,
            notes=f"Fictional {category.lower()} supplier. Include the PO and {evidence} on billing."
                  if approved else f"Fictional supplier. AP status is {status.replace('_', ' ')}.",
        ))
        total = Decimal("0")
        for index, (description, unit, base_price) in enumerate(items, 1):
            quantity = rng.randrange(6, 26)
            received = rng.randrange(3, quantity + 1) if receives else None
            price = Decimal(base_price) + Decimal(rng.randrange(-10, 18)) + rng.choice(
                (Decimal("0.00"), Decimal("0.25"), Decimal("0.50"), Decimal("0.75")))
            line_total = (quantity * price).quantize(CENT)
            total += line_total
            lines.append(dict(
                po_number=po_number, line_number=index, item_code=f"S{number:03d}-{index:02d}",
                description=description, category=category, quantity_ordered=quantity, unit=unit,
                unit_price=price, line_total=line_total, quantity_received=received,
                receipt_or_service_reference=f"{'RCV' if receives else 'SVC'}-{number:03d}-{index:02d}",
                line_status="open" if approved else "closed", receiving_required=str(receives).lower(),
                quantity_invoiced_before_app=0,
            ))
        cost_center = f"{department[:3].upper()}-{410 + offset % 48}"
        orders.append(dict(
            po_number=po_number, vendor_id=vendor_id, amount=f"{total:.2f}", amount_invoiced="0.00",
            status="open" if approved else "on_hold", currency="USD", po_date=po_date.isoformat(),
            description=f"{category} for {city} operations", department=department,
            requester=owner, requester_email=f"{owner.lower().replace(' ', '.')}@zamp.example",
            approver=rng.choice(("Amira Patel", "Evan Brooks", "Natalie Green", "Jon Sato")),
            approver_email="", approval_reference=f"PR-{number:03d}-26",
            approval_date=(po_date - timedelta(days=rng.randrange(1, 5))).isoformat(),
            cost_center=cost_center, gl_account=f"{6100 + trade_index * 10}",
            project_code=f"{department[:3].upper()}-Q4-{city.split()[0].upper()}",
            contract_reference=f"AGR-{slug.upper()}-26",
            delivery_address=f"{200 + offset * 9} Exchange Way, {locality}",
            delivery_due=(po_date + timedelta(days=rng.randrange(10, 35))).isoformat(),
            payment_terms=terms, receiving_required=str(receives).lower(),
            receipt_status=("received or partially received" if receives else "not_applicable") if approved else "on_hold",
            budget_owner=owner, change_order="none",
            notes=f"Reference {cost_center} and attach the {evidence} for line-level matching.",
            line_baseline_reconciled="true",
        ))
        orders[-1]["approver_email"] = f"{orders[-1]['approver'].lower().replace(' ', '.')}@zamp.example"
    return vendors, orders, lines


def main():
    vendors, orders, lines = build_records()
    pending = []
    for filename, generated, identity in (
        ("vendors.csv", vendors, ("vendor_id",)), ("pos.csv", orders, ("po_number",)),
        ("po_lines.csv", lines, ("po_number", "line_number")),
    ):
        path = DATA / filename
        with path.open(newline="", encoding="utf-8") as source:
            saved = csv.DictReader(source)
            fields, rows = saved.fieldnames, list(saved)
        def key(row):
            return tuple(str(row[column]) for column in identity)

        expected = {key(row) for row in generated}
        overlap = expected & {key(row) for row in rows}
        if overlap and overlap != expected:
            raise ValueError(f"{filename} contains only part of the generated portfolio.")
        pending.append((path, fields, rows, generated if not overlap else []))
    if any(not generated for _, _, _, generated in pending) and any(generated for _, _, _, generated in pending):
        raise ValueError("Portfolio must be present in all three files or absent from all three.")
    for path, fields, rows, generated in pending:
        if generated:
            target = path.with_suffix(".csv.tmp")
            with target.open("w", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows + generated)
            target.replace(path)
    print(f"Supplier portfolio ready: {END - START + 1} added vendor records.")


if __name__ == "__main__":
    main()
