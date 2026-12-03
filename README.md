# INVAI

USD, PO-backed invoice review for configured suppliers. **Extraction reads; rules decide; a person handles exceptions.** This take-home demo uses fictional sample data and does not initiate payments. It is intentionally scoped; it is not a universal invoice processor.

## Supplier portfolio

The demo includes 200 fictional vendors. The original six vendors and their orders remain available. The expanded register adds 194 vendors, each with a dedicated PO and two scheduled items. Profiles vary by trade, location, tax and banking status, payment terms, contact, and risk. New contact domains end in .example and bank data contains only fictional account suffixes.

Open **Setup & policy** to search vendors by name, ID, city, or category and inspect the selected vendor's orders and receiving schedule. To run a matching PDF, open **Process invoice → Demo library → Vendor portfolio**, then select a vendor. The app produces the invoice on demand from the associated demo PO. Start a fresh demo database if you need to replay a sequence without earlier reservations.

The 194 portfolio examples are designed to exercise vendor and PO linkage. The 80-case development regression and the frozen validation suite remain separate measures. The checked-in portfolio can be recreated from the original seed tables with the generate_vendor_portfolio.py script.

## Run locally

1. Install Python 3.10 or newer.
2. In a terminal, open this project directory.
3. Install dependencies: `python -m pip install -r requirements.txt`
4. Build the 80-case development corpus and render its PDFs: `python generate_scenarios.py; python generate_diverse_development.py; python generate_development_expansion.py; python generate_supplier_development.py; python validate_fixtures.py; python make_sample_pdfs.py; python make_scanned_samples.py`. Generators refuse to overwrite existing labeled fixtures. The PDF generator checks all 80 expected field facts and policy routes before rendering.
5. Start the app: `python -m streamlit run app.py`
6. Open **Guided demo** and choose **Duplicate detection** to start the walkthrough. Demo scenarios use Local / OCR and session-only invoice history. See the [five-minute demo script](DEMO_SCRIPT.md).

The app runs locally without an external API. Selectable PDF text is tried first across all pages. If text is short, key fields are missing, or no line items are found, the app tries optional Tesseract OCR. The local parser recognizes a bounded set of invoice labels and table layouts, normalizes supported US/EU amount formats and unambiguous dates. This is still heuristic extraction: unsupported tables and unreadable scans stay incomplete and go to Review. Every returned field and line item carries a quote; values without a quote found in the extracted text, or values the quote does not support, trigger Review.

### Optional local OCR on Windows

The Python packages `PyMuPDF`, `Pillow`, and `pytesseract` are included in `requirements.txt`; `pytesseract` is only a Python wrapper. You must separately install the Tesseract OCR executable using a trusted Windows distribution. Add the folder containing `tesseract.exe` to your user or system `PATH` (or configure `pytesseract.pytesseract.tesseract_cmd` in a local-only setup), then close and reopen the terminal/VS Code so the new PATH is loaded. Verify with `tesseract --version`, then launch the app from that same terminal. If the command is unavailable, the app explains OCR is unavailable, leaves unreadable fields blank, and routes the scan to Review. Regression tests cover OCR success and missing-executable behavior; success is simulated in tests, not a claim that Tesseract is installed on the test machine. Run them with `python -m unittest discover -s tests -v`.

In **Process invoice**, choose **Local / OCR** or **Groq vision**. Install Tesseract on the machine running Streamlit to process scans locally. Groq vision sends rendered pages to Groq and requires `GROQ_API_KEY` in the environment or local Streamlit secrets. INVAI applies policy checks locally with either method.

A file replay opens its existing invoice record. Select **Save a fresh extraction attempt on an existing invoice** to evaluate it again after changing the provider or model. The comparison is saved in the original run’s extraction history. Its recorded decision and reservation are preserved.

## Architecture

```text
Streamlit upload / demo input
          ↓
PDF text extraction → typed field extraction
          ↓
Deterministic checks: completeness, vendor, bank, duplicate,
PO ownership/status/balance, item-code/quantity/price/receipt match,
invoice date, line-item math, arithmetic, currency
          ↓
Approve / Review / Reject + explanations and evidence
          ↓
SQLite run history, extraction cache, reviewer actions and corrections
```

Run the prepared invoice evaluation from the terminal with `python -c "from evaluation import evaluate_samples; print(evaluate_samples())"`. The evaluation compares extracts and recommendations to `expected.json` in an isolated database. See [BUILD_GUIDE.md](BUILD_GUIDE.md) for the project walkthrough, scenario workflow, module map, and extension plan.

## Paired edge-case validation

The 15-case synthetic suite spans five suppliers. Labels and file hashes were frozen before the first run. Independent cases use fresh SQLite databases. The duplicate pair shares one database. The reviewer-capacity regression separately verifies that a blocked approval stays pending and that a successful retry reserves the current amount and units.

| Metric | First run | Same PDFs after OCR improvement |
| --- | --- | --- |
| False approvals | 0/5 | 0/5 |
| Clean approval recall | 8/10 | 10/10 |
| Sent to Review | 6/15 | 4/15 |
| Processing failures | 0/15 | 0/15 |
| Decision matches | 13/15 | 15/15 |

The first run missed line rows on two scans because the default OCR layout split table columns. The replay uses the identical PDFs and labels, following an OCR change prompted by those failures. It measures a regression on those cases. The original nine-PDF baseline remains below. See the [frozen labels](edge_validation/frozen_labels.json), [first run](edge_validation/first_report.json), and [replay](edge_validation/report.json). Run the paired suite with python evaluate_fresh.py --corpus edge_validation.

## Current frozen validation result

Nine synthetic PDFs were reviewed for layout and frozen with policy labels and SHA-256 hashes before evaluation. The saved-run workflow used fresh SQLite state for independent cases and shared state within the duplicate and split-PO sequences.

| Metric | Result |
| --- | --- |
| False approvals | 0/4 expected exceptions |
| Clean approval recall | 4/5 |
| Review rate | 4/9 |
| Processing failures | 0/9 |
| Decision matches | 8/9 |

The one miss was a payable invoice with a colon-free total label. Its total remained unverified and it went to Review. The set uses one fictional supplier, and the labels were prepared in-house. Reproduce with python evaluate_fresh.py. See the [frozen labels](fresh_validation/frozen_labels.json) and [case-by-case report](fresh_validation/report.json).

## Separate holdout evaluation

The separate holdout contains 25 synthetic invoices: 6 broad layout checks in `holdout_invoices/` and 19 additional scenarios in `reference_invoices/`. The scenarios cover duplicate and lookalike suppliers, missing fields, prompt-injection text, split PO installments, currency/tax cases, credit notes, scans, future dates, and multi-page invoices. The PDFs use fictional IDs, amounts, and layouts, separate from the 80 development cases. Original labels are in `holdout_expected.json` and `reference_expected.json`. A focused label review of the original expected-Approve cases is recorded as a **draft** in `holdout_adjudication_draft.json`; it has not been independently signed off and is not used by the evaluator. Preserve the original files/report and use a new holdout for future tuning.

Frozen baseline holdout run (local extractor, Python 3.13.3, Tesseract unavailable): **12/25 decisions correct (48.0%)**, **285/325 fields correct (87.7%)**, **180/215 line-item fields correct (83.7%)**, and **0/12 false approvals**. It predicted **0 approvals**: approval recall **0/13 (0%)**, approval coverage **0/25 (0%)**, and review rate **23/25 (92%)**; approval precision is undefined because it approved no cases. All 13 original expected approvals went to Review. This is the historical result before parser and policy updates; it has not been rerun. The separate policy review proposes changing 12 of those 13 expected-Approve labels to Review, pending human sign-off. This means the original holdout is not a balanced measure of automation usefulness. See [label review notes](holdout_label_audit.md) and [draft adjudication file](holdout_adjudication_draft.json). Do not present the draft as an independent human-reviewed answer key.

## Fresh validation set (used; do not tune against)

The separately labeled set in `validation_invoices/` and `validation_expected.json` contains **20 synthetic invoices**, below the preferred 50–100. Its target protocol was recorded in `validation_targets.md` before evaluation: **zero false approvals** and **at least 80% approval recall on designated clean cases**, while also reporting Review rate and accuracy. The labels and expected line items were written before the first run. The first evaluation is recorded in `validation_report.json`; post-run audit found the PDF layout generator flawed. Preserve this corpus and do not tune rules or claim representative accuracy from it. The corrected generator now creates a **new** set under `validation_next_invoices/` with labels in `validation_next_expected.json`; it refuses to overwrite existing files. Freeze the targets before evaluating this new set with `python evaluate_validation.py --invoices-dir validation_next_invoices --labels validation_next_expected.json --report validation_next_report.json`.

First recorded result: **0/11 false approvals**, **1/8 clean invoices approved (12.5% recall; target missed)**, **18/20 reviewed (90%)**, and **12/20 decisions correct (60%)**. Recall across all nine cases labeled expected Approve was **1/9 (11.1%)**, because the split-PO first installment is separately tagged from the eight ordinary clean cases and also went to Review. The report contains the confusion matrix, per-field results, and case-level evidence. It measured critical-field accuracy of 19/20 for vendor, invoice number, date, currency, total, and bank suffix, and 1/20 for PO; exact line-item match was 19/20 (95% recall, 100% precision). **Post-run visual audit found the validation PDF generator rendered the text in reverse reading order near the bottom of the page. These results are not representative performance estimates and should not be used to claim accuracy.** Preserve the report as an audit of that flawed corpus; see [post-run audit](validation_post_run_audit.md). The issue does reveal that the parser can mistake an earlier `Order Reference` for the PO, which should be fixed and regression-tested using development data before creating a new validation set.

**Diagnosis, without tuning:** In 18 of the 19 text-based validation PDFs, PDF text extraction presented `Order Reference: Synthetic validation purchase` before the actual `PO Number` line. The broad PO pattern accepts `Order Reference` as a PO, so the wrong value wins and the policy sends those invoices to Review because the PO is not found. Existing development PDFs expose the PO Number before the Order Reference, so this ordering failure is not represented by the development set. This is evidence that the development examples do not cover this layout ordering. The validation corpus is now used; do not change a rule just to pass it. Diagnose or improve this behavior with a new development fixture and create another separately labeled validation set for the next final check.

This is a small synthetic validation result, not real-world accuracy evidence. It uses two configured vendors, fictional records, and only one image-only scan; its expected scan route assumes Tesseract is unavailable. See the report for limitations and all per-case outcomes.

## Decision policy

See [assumptions.md](assumptions.md). An invoice must fit the remaining PO value and each invoice item must match a scheduled PO code, remaining ordered quantity, per-line receipt requirement, service-period rule where applicable, and unit price within the documented 2% tolerance. A nonzero opening PO balance cannot be approved unless item-level opening quantities are reconciled. Approved invoices and supported pending reviews reserve PO value and item quantity. A reviewer rejection releases both. Every comparison is available in the decision trace. Other missing or inconsistent information routes to Review; an exact duplicate or known unapproved/inactive vendor is rejected.

The invoice text is treated as untrusted data. Instructions written inside an invoice do not affect rules. An LLM extracts facts only; deterministic Python rules make the recommendation. The scorecard measures this fictional labeled corpus and is not a claim of real-world accuracy.

## Known limitations and next steps

- No ERP, email-send, or payment integrations. Vendor emails are drafts only.
- Local extraction remains heuristic: new supplier layouts, ambiguous dates/numbers, handwritten content, and complex line-item tables may need OCR or human review. Ambiguous dates and unclear numeric formats are left blank rather than guessed.
- Local confidence is a support heuristic based on label/evidence/format and arithmetic checks, not a calibrated probability. Values without verifiable evidence route to Review.
- Reviewers can correct a supported scalar field only by supplying an exact quote from the extracted PDF text. The app checks that the quote supports the correction, reruns the policy engine, and records the prior/new value and decision. This is a local demo workflow; human approval/rejection remains a separate action.
- Sample invoices include supplier and buyer details, tax IDs, addresses, terms, due dates, PO references, coded line items, quantities, unit prices, tax, shipping, and remittance instructions.
- Vendor profiles and purchase orders contain onboarding, tax, payment-verification, approval, budget, contract, delivery, and receiving context. `data/po_lines.csv` powers SKU-level matching and declares receipt requirement per item. A nonzero opening invoice balance is held for human review until source-backed opening item quantities are entered and reconciled.
- Sample vendors and amounts are fictional; bank details use last four digits only.
- Runs store the original PDF locally in SQLite for review preview. Do not use real sensitive invoices in this demo.
- Set `GROQ_API_KEY` to enable Groq vision. Local / OCR works without an API key.
- `health_app.py` exposes a standalone `/health` endpoint: `python -m uvicorn health_app:app --port 8000`.
### Deploy on Vercel

1. In Vercel, import this repository with the repository root as the project directory. The included `vercel.json` selects **Container**, and the Dockerfile installs Streamlit and Tesseract. Enable **Fluid compute** for the Streamlit WebSocket connection.
2. Leave the port at its default of `80`. To enable **Groq vision**, set `GROQ_API_KEY` as a sensitive environment variable in Vercel. Local / OCR works without a key.
3. Deploy, open the public URL in a fresh browser, and process the fictional **Clean invoice** and a **Bank-change request**. Check that **Run history** contains both results in that session.

The Container Runtime is a beta. Its filesystem is temporary. INVAI uses `/tmp/invai.db` on this target, so run history, uploaded PDFs, and simulated batches can reset or differ between instances. Use fictional invoices. See [Vercel’s container guide](https://vercel.com/docs/functions/runtimes/container), [WebSocket guidance](https://vercel.com/docs/functions/websockets), and [filesystem limits](https://vercel.com/docs/functions/runtimes#file-system-support).

### Deploy with persistent run history

Import the repository as a Render Blueprint to use the included Docker service and persistent disk. The blueprint specifies a paid Starter service and mounts the SQLite database under `/var/data`. SQLite history, uploaded PDFs, and payment records persist on the disk. Changes to vendor CSVs and policy files in the running container are reset on redeploy. See [Render’s Blueprint reference](https://render.com/docs/blueprint-spec) and [persistent disks](https://render.com/docs/disks).
- Before production, add authenticated reviewer identity, role-based access, ERP-backed invoice reservations, and authoritative PO and receipt history. The CSV and SQLite data here are not an authoritative accounting ledger.

## Development regression checks

Run `python validate_fixtures.py` before creating PDFs; it checks all 80 development source fixtures against their labeled facts and policy routes. `python make_sample_pdfs.py` runs this check automatically. The saved evaluation report breaks down accuracy for vendor, invoice number, invoice date, PO, currency, total, bank suffix, and line-item count. The line-item metric is count-only; it does not claim per-code, quantity, or price accuracy. Each parsed line still has an evidence quote, and PO matching shows per-line comparison details. Current regression suite: **35/35 passed**, including PDF-based evaluation of all 80 cases. This synthetic development run scored **80/80 decisions**, with **24/24 expected Approves**, **0/56 false approvals**, **24/24 approval recall**, **30% approval coverage**, and **54/80 Review rate (67.5%)**. Critical field/count accuracy: vendor **75/80**, invoice number **75/80**, invoice date **75/80**, PO **75/80**, currency **75/80**, total **76/80**, bank suffix **76/80**, and line-item count **75/80**. The five image-only scans are expected to be reviewed without Tesseract, so their extracted fields remain blank in this environment. The set now covers five configured suppliers, with a Northstar-heavy case mix; the 20 added cases improve coverage for Blue Oak, Harborlight, Metro Paper, and Redwood. These development examples were authored with the rules and are not independent generalization evidence. The flawed separate validation set remains used and is documented above; use a new validation set for independent measurement.
