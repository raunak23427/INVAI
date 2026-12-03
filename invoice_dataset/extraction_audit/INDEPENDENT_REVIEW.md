# INVAI independent invoice review

This packet contains 30 fictional PDFs from the validation and test partitions. The cases include rotated scans, multi-page tables, competing totals, duplicates, bank changes, and split purchase orders. PDF bytes, policy, and procurement data are frozen in the manifest. The existing generated expectations and app decisions are intentionally omitted.

Review each PDF against the vendor register, purchase orders, line schedules, and INVAI's policy. Resolve dependency cases in the order listed in the manifest. Earlier approved and eligible pending invoices affect PO capacity. Save the filled template as independent_labels.json and enter your name or reviewer ID. Use approve, review, or reject for expected. For Review, enter the rule keys that a good result must surface, such as completeness, invoice_total_selection, urgent_bank_change, po_line_match, or arithmetic. List each material reason you consider necessary.

For expected Approve, provide the supported vendor, invoice_number, invoice_date, po_number, currency, subtotal, tax, total, and bank_last4 in fields. Include line_items in document order with item_code, description, quantity, unit_price, and amount. Use an empty string for a SKU that is physically absent from the invoice. Use decimal values or decimal strings and a three-letter currency. For Review or Reject, label readable values where practical. Omit facts that cannot be verified. An ambiguous label such as Your Ref requires stronger context before you treat it as the invoice number. Complete the labels without seeing predictions.

Run the scorer from the INVAI project folder after labeling:

```powershell
python -m invoice_dataset.extraction_scorecard --labels invoice_dataset/extraction_audit/independent_labels.json --out invoice_dataset/extraction_audit/independent_results.json
```

The scorer uses both modes by default. It records Groq as pending if `GROQ_API_KEY` is absent. Use a new held-out set if you tune the app using these results.
