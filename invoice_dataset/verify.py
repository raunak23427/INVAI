"""Check frozen labels, split isolation, file identity and scenario coverage."""
import argparse
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import random

from catalog import GROUPS
from layouts import FAMILIES, poppler
from oracle import Oracle
from reference import HERE, SPLITS, read_csv, read_labels, validate


def verify(root, preview=False):
    vendors, orders, lines = [read_csv(root / f"{name}.csv") for name in ("vendors", "pos", "po_lines")]
    vendors = [{**row, "layout_family": int(row["layout_family"])} for row in vendors]
    validate(vendors, orders, [{**row, "qty": int(row["qty"])} for row in lines])
    vendor_index = {v["vendor_id"]: v for v in vendors}
    rows = read_labels(root)
    file_index = {}
    oracle = Oracle(vendors, orders, lines)
    coverage = defaultdict(list)
    for row in rows:
        file = row["file"]
        if file in file_index:
            raise ValueError(f"Repeated asset path: {file}")
        path = root / file
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError(f"Content changed after labels froze: {file}")
        if row["layout_family"] not in SPLITS[row["split"]]:
            raise ValueError(f"Layout leakage: {file}")
        vendor = vendor_index.get(row["vendor_id"])
        if vendor and (vendor["split"] != row["split"] or int(vendor["layout_family"]) != row["layout_family"]):
            raise ValueError(f"Vendor leakage: {file}")
        for predecessor in row["depends_on"]:
            before = file_index.get(predecessor)
            if not before or before["split"] != row["split"] or before["processing_order"] >= row["processing_order"]:
                raise ValueError(f"Invalid processing order for {file}")
        if row.get("same_file_of") and file_index[row["same_file_of"]]["sha256"] != row["sha256"]:
            raise ValueError(f"Replay differs from its original: {file}")
        if oracle.assess(row) != (row["expected_route"], row["expected_reason_codes"]):
            raise ValueError(f"Expected route or reasons differ from reference policy: {file}")
        file_index[file] = row
        for scenario in row["scenario_ids"]:
            coverage[(row["split"], scenario)].append(row)

    expected = sorted({f"{prefix}{i}" for prefix, count in
                       zip("ABCDEFGHIJK", (10, 7, 10, 9, 9, 9, 13, 12, 5, 9, 7))
                       for i in range(1, count + 1)} | {"L"})
    configured = {code for codes in GROUPS.values() for code in codes.split()} | {"B1"}
    if set(expected) != configured:
        raise ValueError(f"Catalog differs from required IDs: {set(expected) ^ configured}")
    gaps = []
    for split in SPLITS:
        for code in expected:
            matches = coverage[(split, code)]
            families = {row["layout_family"] for row in matches}
            if len(matches) < 3 or len(families) < 3:
                gaps.append(f"{split}/{code}: {len(matches)} records, {len(families)} layouts")
            if code not in {"A2", "B1"} and not any(row["is_scan"] for row in matches):
                gaps.append(f"{split}/{code}: scan missing")
    if gaps:
        raise ValueError("Unmet coverage quotas:\n" + "\n".join(gaps))
    markers = {row["note_marker"] for row in rows if row.get("note_marker")}
    if len(markers) < 12:
        raise ValueError("Fewer than 12 distinct synthetic instruction phrases")
    if {row["vendor_id"] for row in rows} - {None} != set(vendor_index):
        raise ValueError("One or more suppliers lack fixture coverage")

    report = ["# Synthetic invoice benchmark coverage", "",
              f"**{len(rows)} records**, **{len(expected)} scenario IDs**, **{len(vendors)} vendors**, "
              f"**{len(orders)} POs**, **{len(FAMILIES)} layout families**.", "",
              "File hashes, dependency order, vendor and layout split isolation, independent route recomputation, and scenario quotas passed.",
              "A2 is exempt from the scan quota because its files are empty, corrupt, or have zero pages.",
              "B1 is exempt from the scan quota because it is the clean digital control.",
              "A1 includes a PNG scan, which remains an unsupported upload format.", "",
              "| Split | Records | Clean baseline | Approve | Review | Reject | Replay | Scan |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for split in SPLITS:
        subset = [row for row in rows if row["split"] == split]
        routes = Counter(row["expected_route"] for row in subset)
        report.append(f"| {split} | {len(subset)} | {len(coverage[split, 'CLEAN'])} | "
                      f"{routes['approve']} | {routes['review']} | {routes['reject']} | {routes['replay']} | "
                      f"{sum(row['is_scan'] for row in subset)} |")
    report.extend(("", "## Layouts", "", "| Family | Structure | Records |", "| --- | --- | ---: |"))
    for family, description in FAMILIES.items():
        report.append(f"| {family} | {description} | {sum(row['layout_family'] == family for row in rows)} |")
    report.extend(("", "## Scan conditions", "", "| Condition | Records |", "| --- | ---: |"))
    for condition, count in sorted(Counter(row["scan_quality"] for row in rows).items()):
        report.append(f"| {condition} | {count} |")
    report.extend(("", "## Scenario counts", "", "| Scenario | Dev | Validation | Test |", "| --- | ---: | ---: | ---: |"))
    for code in expected:
        report.append("| " + " | ".join((code, *(str(len(coverage[(split, code)])) for split in SPLITS))) + " |")
    if preview:
        (root / "rendered_samples").mkdir(exist_ok=True)
        selected = []
        rng = random.Random(261129)
        for split in SPLITS:
            eligible = [row for row in rows if row["split"] == split and row["page_count"] > 0
                        and row["document_state"] != "password_protected" and not row.get("same_file_of")]
            selected += rng.sample([row for row in eligible if row["is_scan"]], 2)
            selected += rng.sample([row for row in eligible if not row["is_scan"]], 2)
        report.extend(("", "## Twelve seeded PNG previews", ""))
        for row in selected:
            prefix = root / "rendered_samples" / row["file"].replace("/", "-").removesuffix(".pdf")
            output = poppler(root / row["file"], prefix)
            if len(output) != 1:
                raise ValueError(f"Could not render preview for {row['file']}")
            report.append(f"- [{output[0].name}](rendered_samples/{output[0].name})")
        (root / "coverage_report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"Verified {len(rows)} records and {len(expected)} catalog IDs.")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=HERE / "output")
    verify(parser.parse_args().dataset)
