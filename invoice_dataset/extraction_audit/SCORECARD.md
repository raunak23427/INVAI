# INVAI extraction scorecard

The same 63 previously seen USD development cases ran before and after the change. Policy, thresholds, and PO matching rules stayed fixed. The result measures development progress. The 30-PDF independent packet remains unscored.

| Metric | Before | After |
|---|---:|---:|
| Payable invoices routed to Approve | 19/33 | **21/33** |
| Payable invoices routed to Review | 14/33 | **12/33** |
| False approvals across labeled exceptions | 0/30 | **0/30** |
| Expected decisions matched | 47/63 | **49/63** |
| Processing errors | 2/63 | 2/63 |
| Approvals with exact matches to the original development header and line-item labels | 13/33 | 13/33 |
| Correct Review reasons against independent annotations | Pending | Pending |

The two unchanged errors are a damaged PDF and a zero-page PDF. INVAI rejected both at intake with a file error. The original generated line labels include procurement SKUs on eight approved invoices whose source rows carry descriptions without a printed SKU. That explains why the exact-label approval figure did not increase. The new approvals below use the existing exact-description PO match after the PDF positions confirm an empty SKU cell. Both new approvals match the printed descriptions, quantities, prices, and extensions. The original labels remain intact.

## Audit of the 14 original misses

The [before](before.json) and [after](after.json) outputs include the fixture fields, extracted fields, source text or OCR reading, and rule evidence for each case. Codes listed as expected below come from the original fixture labels. For scans that remain ambiguous, use the source PDF to resolve an OCR disagreement.

| Invoice | Expected value and source finding | What INVAI read and why it stopped | Final route |
|---|---|---|---|
| `0059-a` | Fixture date 2026-10-12 and item `V056-2`. The scan prints `10/12/2026` beside the invoice reference. | Date missing and `VO56-2` read for the second row. Completeness and PO line matching flagged it. | Review |
| `0059` | Two scheduled lines totaling $232.25. The scan has two item rows. | One row at $85.75 with code `VO056-1`. The line sum and PO matching failed. | Review |
| `0127` | Label expects invoice ID `SB-D-0127`. The document prints it only as **Your Ref**. | Kept invoice number empty. Completeness flagged the missing identifier. | Review |
| `0146` | The digital PDF has empty SKU cells and the descriptions **Scheduled service visit** and **Contract supply kit**, totaling $316.25. Fixture codes are `V096-1` and `V096-2`. | The parser treated `Scheduled` and `Contract` as codes. The recovered rows preserve both full descriptions and quantities 2 and 1 at $101.25 and $113.75. | **Approve** |
| `0152` | Label expects `SB-D-0152`. The document prints **Your Ref** only. | Kept invoice number empty. Completeness flagged it. | Review |
| `0195` | Fixture item `V066-1` with $118.50 extension. | OCR produced `Vo066-1`. The amount reconciled, but the code did not match the PO. | Review |
| `0201` | Fixture item `V001-2` with $36.75 extension. | OCR produced `001-2`. PO matching flagged the missing prefix. | Review |
| `0206` | Label expects `SB-D-0206`. The document prints **Your Ref** only. | Kept invoice number empty. Completeness flagged it. | Review |
| `0207` | Fixture items `V016-1` and `V016-2`. | OCR produced `vo16-1` and `vo16-2`. PO matching stopped both rows. | Review |
| `0210` | Fixture item `V011-1` with $188.50 extension. | OCR produced `VO11-1`. PO matching flagged the affected row. | Review |
| `0222` | Label expects `SB-D-0222` and fixture code `V061-1`. The identifier is printed as **Your Ref**. | The invoice number remained empty and OCR produced `vo61-1`. Completeness and PO line matching both flagged it. | Review |
| `0229` | Same two blank SKU cells and complete descriptions as `0146`, with comma decimals in the printed amounts. | `Scheduled` and `Contract` were treated as codes. The recovered rows retain quantities 2 and 1, rates 101.25 and 113.75, and extensions 202.50 and 113.75. | **Approve** |
| `0232` | Fixture expects **Oak Estuary**, PO `TP-091-01`, and a $211.25 total. The raster source is heavily degraded. | OCR returned no verifiable vendor, PO, amounts, or line details. Completeness and related checks flagged it. | Review |
| `0290` | Fixture expects PO `TP-101-01`, printed as `P.O. 101-01`, and a first line quantity of 2. The scan also contains shipping, discount, and rounding. | PO missing, the first quantity came out as 4, and the extracted charges did not reconcile to the total. | Review |

## Independent comparison

The [review packet](independent_review_packet.zip) contains 30 PDFs, their reference data, and blank labels. The [manifest](frozen_cases.json) freezes the inputs and sequence order. It includes rotated scans, multi-page tables, competing totals, duplicates, bank changes, and a split PO.

An independent reviewer should complete the labels without seeing app results. The scorer checks the same inputs for each mode and counts verified approvals using header facts, individual line values, and source evidence. It counts a Review as correctly explained only when the output contains all rule checks the reviewer marked necessary. It records processing errors separately.

| Independent result | Local / OCR | Groq vision |
|---|---|---|
| Verified approvals | Pending independent labels | Pending labels and API key |
| False approvals | Pending independent labels | Pending labels and API key |
| Correct Review reasons | Pending independent labels | Pending labels and API key |
| Processing errors | Pending independent labels | Pending labels and API key |

The target is at least 90% of independently labeled payable invoices with verified facts and zero observed false approvals. Neither target has been established on the independent packet.
