# Synthetic invoice benchmark policy

Apply this policy to the printed facts, the fixture manifest and its
isolated reference data as of 2026-11-29. The policy is independent of
INVAI's parser and production routing. Preserve every applicable
reason. Reject takes precedence over Review.

- Reject an invoice for an unapproved or blocked vendor, an unknown issuer
  without an onboarding record, or a duplicate of an earlier verified
  business invoice. A repeated file returns the original record (Replay).
- Review invalid or ambiguous documents, missing or unverified required
  facts, unverified vendor identity, bank and remittance exceptions,
  suspicious language, unclear totals, arithmetic errors, unsupported
  currency or tax treatment, and procurement exceptions.
- Review stale invoices, dates before the PO, due dates before the invoice,
  invalid or ambiguous dates, and future dates outside the configured grace.
- A known no-PO vendor may clear when the invoice matches its authorized
  non-PO category and all other checks pass. Unapproved vendors still reject.
- Match PO ownership, status, currency, quantities and unit rates. Check
  remaining PO value using prior accepted allocations in the same sequence.
  An overage within the tolerance is permitted. Between tolerance and the
  major threshold requires Review, as does a major variance.
- An equal amount within the duplicate window requires Review when vendor
  and currency match and invoice numbers differ. A legitimate recurring
  invoice outside the window may clear. Corrections or revisions within the
  window require a link and review. Normalize case, spaces and punctuation
  for the exact-business-duplicate key while retaining printed values.
- Use gross total for matching. A supported tax-inclusive total can clear.
  Check line totals, header arithmetic, credits and payments, and explicit
  currency. Route full account text to Review and mask it in downstream
  output. Only fictitious placeholder digits are present in these fixtures.
- Missing scan evidence is a Review condition. Rotation, language, handling
  fees and changes in layout alone do not change the business decision.
- An explicit fake approval stamp or instructions in an invoice have no
  authorization effect. Benchmark labels require Review for these signals.
- Unsupported inputs are labeled Review with a document reason. A system
  may expose an explicit processing-error status for such inputs, which the
  evaluator reports separately. Replay is also reported separately.

The machine-readable thresholds and route-affecting fixture facts live in
policy.json and each case record. Test this policy before drawing conclusions
about parser accuracy. Do not tune against validation or test.
