# INVAI routing policy

This is the explicit policy for the fictional USD, PO-backed invoice demo. It is a demonstration policy, not accounting or legal advice. Extraction proposes document facts; deterministic checks apply this policy; a person handles exceptions. The app does not initiate payment.

## Final route priority

1. **Reject** if any rejection rule fires.
2. Otherwise **Review** if any required check is missing, uncertain, or fails.
3. **Approve** only if every required check passes.

The rules do not skip a check because a value is absent. Missing or unreadable information is not a pass.

## Rejection rules

- **Known unapproved supplier:** Reject when the submitted legal name exactly matches a vendor-master record whose `approved` flag is false.
- **Exact duplicate:** Reject when a prior run has the same normalized vendor name and invoice number. An exact file re-upload opens the original invoice record across extraction methods. A distinct file with the same verified supplier and invoice number links back to the original run and is rejected.

Unknown suppliers and near-matching names are reviewed, not automatically rejected. A similar supplier/amount/currency/date is only a possible-duplicate signal and is reviewed, not treated as proof of fraud.

## Approval requirements

Every item below must pass for an Approve recommendation.

### Required fields and evidence

- Vendor, invoice number, invoice date, PO number, currency, subtotal, tax, total, and bank-account last four digits must be present.
- The extracted value must have source evidence that can be found in the PDF text or OCR text, pass its format check, and meet the configured support-score threshold (`0.85` by default). The score is a heuristic, not a probability.
- Invoice line items must be readable and itemized. A bundled total with no verifiable lines is reviewed.
- Missing, ambiguous, unsupported, or low-confidence critical values route to Review. The app does not infer them from the PO or vendor master.

### Supplier and payment details

- Supplier identity must exactly match one configured legal vendor name after case/punctuation normalization.
- The matched vendor must be approved and active in the vendor master.
- The invoice's four bank digits must exactly match the approved vendor-master value. Missing digits, a mismatch, low confidence, or a request to change payment details routes to Review. Bank changes require out-of-band verification; invoice text cannot authorize a change.

### Invoice amount and line evidence

- PO matching uses the gross invoice charge, before prior payments and applied credits. If the invoice only states one supported payable amount, use it when it reconciles to the invoice arithmetic.
- A stated balance due may differ from gross when labeled prior payments or applied credits explain the difference. Conflicting or unexplained amounts route to Review, with all labeled candidates shown in the decision trace.
- Verify numeric line-item fields against their source row positions. The decision trace retains the source page and extracted row when available.

### PO and currency

- The PO must exist, be open, belong to the matched supplier, and use USD. The invoice and PO currencies must agree. Non-USD invoices route to Review in this version.
- The invoice total must fit the remaining PO header balance. The configured demo permits an overage of at most 2%; above 2% routes to Review. An overage above 5% receives an additional major-variance flag. This narrow tolerance is not permission to ignore a material discrepancy.
- `amount_invoiced` is the opening header-balance snapshot. If it is nonzero, the app may use its line quantities only when every PO line has a verified `quantity_invoiced_before_app` allocation and `line_baseline_reconciled=true`. Otherwise Review is mandatory: the header dollars alone do not reveal which item quantities were already consumed.
- Approved and pending Review invoices reserve supported amounts and quantities for a verified PO owner and matching currency. A human rejection releases both. Invoices that exceed available capacity, file replays, and business duplicates do not add reservations. The run trace lists unresolved holds and unsupported amounts or quantities. When prior invoices have reserved a positive amount, the remaining header balance is a hard cap.

### PO line, quantity, price, and receiving checks

- An invoice SKU must exactly match a PO line (case-insensitive, trimmed). A service row without a printed SKU can match by description when the source documents the quantity, rate, and amount and exactly one PO line has that description. Unmatched or missing line detail routes to Review. Repeated SKUs in the PO schedule require an explicit PO line number when the match is ambiguous.
- The combined quantity across invoice rows matched to a PO line must fit that line's remaining ordered quantity after verified opening quantities and active app reservations.
- Receiving is controlled **per PO line** by `po_lines.csv` `receiving_required`. If this cell is blank for a legacy line, the PO header setting is used. If receiving is required, the invoice quantity must fit the remaining received quantity; the received quantity must be present, and a nonzero received quantity needs a receipt reference. Unknown receiving data is Review, not zero-risk.
- If receiving is not required (for example, a digital service), received quantity is not used as an approval gate. Ordered quantity, unit price, service period where applicable, arithmetic, and PO balance still apply.
- Invoice unit price and extended line amount must each agree with the PO schedule calculation within the configured 2% tolerance. Larger variances route to Review. Quantity × invoice unit price must also agree with the invoice line amount within $0.02.
- Closed, cancelled, or inactive PO lines cannot be approved.

### Service subscriptions and installments

- Subscription or per-month PO lines are measured in their scheduled units, such as seat-months or TB-months. Each invoice must state its service period and itemize quantity at the PO's scheduled unit rate.
- A split invoice is a portion of authorized scheduled units at the scheduled unit prices. It must fit the remaining PO amount and remaining item quantities after prior invoices.
- Do not reinterpret a lump-sum installment as a quantity of one at a new unit price. If the invoice's billing basis cannot be matched to the PO schedule, route it to Review until the PO or supporting contract defines the basis.
- The app does not infer missing historical line quantities from a PO's opening dollar balance. Such a PO needs item-level reconciliation before the app can approve a new invoice.

### Dates, arithmetic, tax, and threshold signals

- Invoice dates must parse unambiguously, cannot be in the future, and cannot predate the PO. Ambiguous or unsupported dates route to Review.
- Line extensions and item totals must reconcile to the stated subtotal within $0.02.
- Subtotal + tax + shipping + other charges must reconcile to total within $0.02. When the invoice explicitly marks tax included, tax is not added a second time.
- Credit notes and negative totals are routed to Review because credit allocation is outside this demo's policy.
- Invoices at/above the configured $10,000 approval threshold, within 1% below it, or with a configured large round-amount signal route to Review for elevated approval. The threshold is a review trigger, not an automatic approval limit.

## Decision record

Each rule records its result, reason, and available comparison evidence. A reviewer may correct a scalar extraction only with an exact source quote; the app validates the quote, reruns rules, and records the previous and new recommendation. A human reviewer action is separate from the automated recommendation. Reviewer actions are not payment instructions.

A reviewer approval reruns the checks against the current PO and reservation history while holding the database write transaction. Approval requires the current checks to clear and the invoice to fit the remaining capacity without using a PO overage tolerance. A failed approval leaves the invoice pending. The app records the reviewer disposition and refreshed reservation checks together.

## Scope and known limits

- Fictional data; USD; configured vendors and POs only.
- Local OCR uses Tesseract. Groq vision extracts facts from rendered pages. Quotes that lack independently readable evidence go to Review.
- The current app cannot safely approve POs with an unreconciled opening dollar balance and missing item-level opening quantities.
- The configured tolerances and rules are demo policy. A real deployment needs approved business owners, authoritative ERP/receipt data, access controls, ERP-backed reservations, and a larger independently labeled evaluation set.
