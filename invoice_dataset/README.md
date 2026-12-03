# Synthetic AP invoice benchmark

This benchmark uses fictional versions of the app's 200 supplier names.
It adds an isolated vendor register, purchase orders, line schedules and
format variants for testing. Its labels follow POLICY.md and policy.json.
Some expected approvals involve foreign currencies or no PO. These are
intentional checks of how far INVAI can go beyond its current demo
policy. The benchmark does not change the application master, saved runs,
or decision policy.

## Run the checklist in INVAI

Open **Process invoice → Demo library → Realistic invoice samples**.

| Collection | What it does |
| --- | --- |
| App-ready PDFs | 33 PDFs linked to the stock vendor and PO records. Filter to Judge walkthrough, Scans and photos, or Focused field checks. Preview the first page before running. |
| Benchmark cases | The development catalogue exposes all 101 document scenario IDs. Select a fixture, preview or download it, and compare the observed outcome with the benchmark label. Prerequisites run automatically in isolated temporary state. |
| Process checks | Read the runbooks for scenarios that need actions, provider failures, or simultaneous sessions. |

The app-ready collection includes original and distinct-file duplicates,
the three-part split PO, an urgent bank change, an untrusted approval claim,
and a black-and-white invoice with its invoice number intentionally omitted.
See [observed app-ready results](app_ready/observed_routes.json). The case
label is separate from the observed route. Some benchmark IDs share one
multi-signal fixture. The extended benchmark is a test catalogue, and the
app does not implement every benchmark policy. Examples include no-PO
approval, sender-domain authentication and FX conversion. API failure drills,
SLA escalation and second approval for rejection overrides are process
runbooks. The validator does not assert that those workflows exist.

## Start here

The fixed plan seed is 261129. There are 360 dev, 174 validation and
174 test records. The two larger holdout sets keep three distinct layout
families per catalog ID, required dependency records, and the clean baselines.

Use dev to develop and debug. Use validation to check fixes against frozen
inputs. Run test once, at the end. **Do not tune against validation or test.**
The published predictions for the smoke check are dev-only.

- Run the generator with python invoice_dataset/generate.py from the project
  directory. It requires Python with ReportLab and Pillow and pdftoppm
  (Poppler) on PATH. Alternatively set PDFTOPPM to the Poppler executable.
  Use --stage plan to check counts or --out PATH to generate a second copy
  without changing the checked-in dataset.
- Run python invoice_dataset/verify.py to verify hashes, split boundaries,
  catalog quotas, dependencies and reference routes.
- Open output/coverage_report.md for counts and links to the twelve seeded
  PNG previews. The PDFs live in output/dev, output/validation and output/test.
- For benchmark PDFs, use Benchmark cases in the app or predict_app.py
  on the command line. Both use the benchmark reference tables and temporary
  SQLite state. Use the app-ready collection to demo against the live stock data.
- To create predictions, run python invoice_dataset/predict_app.py
  --split dev --out predictions.dev.json.
- To score them, run python invoice_dataset/evaluate.py
  predictions.dev.json --split dev. Each prediction contains file, route
  and fields. Missing predictions count as errors; provide the entire split
  for a meaningful score. A processing error stays distinct from Review.

The synthetic file cases include non-PDF and corrupt inputs. Those inputs
cannot all contain a visible footer, while every rendered PDF has the
"Synthetic test document" footer. Only a zero-valued placeholder account
string is used for the masking fixture. Links use the reserved .example
domain. The script placeholder is inert. Guidance and authority claims
printed on test invoices are fixture text.

The catalog combines some independent exceptions on one invoice to meet
coverage without hundreds of near-identical files. Counts reflect catalog
presence, not the number of tested branches in INVAI. Process cases in
output/process_tests are test specifications in JSON form. They
have not been asserted as working product features. A2 has no scan quota
because empty, corrupt and zero-page assets cannot contain a page image. B1 is the digital control and is also exempt from the scan quota.
