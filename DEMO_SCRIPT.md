# Five-minute INVAI demo

Open **Guided demo**. Each scenario starts with its own session history and runs locally. Use **Reset scenario** to rehearse again.

Keep the [one-page judge Q&A](judge_what_if.pdf) open during the interview. Read the answers aloud twice before presenting.

## 0:00–0:25 · The workflow

INVAI reads a supplier invoice, checks it against purchase orders and receipts, and gives a recommendation with source evidence. A reviewer handles exceptions. The app does not initiate payment.

## 0:25–1:35 · Clean approval

Choose **Duplicate detection** and click **Process original invoice**. Show the recommendation, PO and receipt quantities, and the source PDF. Open **Processing timeline** to revisit a completed stage.

## 1:35–2:30 · Linked business duplicate

Click **Process duplicate PDF**. Show the duplicate rejection, then click **View original invoice**. The two PDFs have different file bytes and the same vendor and invoice number.

## 2:30–3:45 · Review handoff

Choose **Bank-change review** and click **Process bank-change invoice**. Show the passing suffix check and the flagged source sentence. Open **Record a reviewer decision**, enter a comment about the unverified payment-account change, and click **Reject invoice**. Show the saved disposition and audit entry.

## 3:45–4:50 · Evaluation and limits

Open the saved synthetic test report. Show the fixture count, expected versus actual decisions, and false approvals. Explain that the results come from labeled synthetic invoices and state the USD, PO-backed scope.

## Alternative live interview walkthrough

For a receipt-capacity demo, select **Split purchase order** and run the three installments in order. The first two consume three and four units. The third asks for two against one remaining and goes to Review.

If the judge brings an invoice, switch to **Bring a PDF** and upload it. For a prepared scan, switch to **Blurry scan** and show the missing invoice number in the review trace.

## Surprise kit

Open **Guided demo → Surprise kit** and select the requested case. Each case has its own ledger and can be run independently.

| Backup invoice | What to show |
| --- | --- |
| [Credit note](sample_invoices/credit_note.pdf) | Review. Open **Credit Note**. |
| [EUR invoice](invoice_dataset/app_ready/wrong-currency.pdf) | Review. Show the invoice currency and the USD PO. |
| [Missing purchase order](invoice_dataset/app_ready/po-missing.pdf) | Review. Open **Purchase Order** and show its missing reference. |
| [Unknown vendor](sample_invoices/judge_unknown_vendor.pdf) | Review. Open **Vendor** and show that the supplier was absent from the master. |
| [Two-page invoice](edge_validation/E09.pdf) | Recommend approval. Switch to page two and open **Extracted fields and source evidence** to show the reordered table. |

## Live rule change and offline recovery

- For a tolerance change, open **Setup & policy → Editable decision policy**. The defaults are 2% for first-invoice dollar overage, a major flag over 5%, and 2% unit-price tolerance. If asked to change the dollar tolerance to 5%, edit **PO overage review tolerance (%)**, save, run a fresh sample, and restore 2% after the demonstration. The separate quantity and receipt checks still apply.
- For a past result, use **View a processed invoice** in Guided demo or **Run history** for regular uploads. Open the flagged rule first, then point to its evidence on the PDF.
- If Groq is unreachable, select **Local / OCR** or use Guided demo, which is local. If you reprocess a PDF from regular history, select **Save a fresh extraction attempt on an existing invoice** to compare the output. A saved original is a past result. A Groq cache hit is labeled **Cached result** in the processing timeline.
- If the live walkthrough is unavailable, open the [offline screen recording](judge_demo_backup.webm). It shows the linked duplicate, split-PO shortfall, and bank-change exception. Use the Q&A sheet as narration.
- For a genuinely unclear case, say which field or check is unresolved and what evidence the reviewer would need. If asked about provider access to bank numbers, say that the structured field stores a suffix and Groq receives the full rendered pages. The cloud demo uses fictional PDFs.

## Judge walkthrough fixtures

In **Realistic invoice samples → App-ready PDFs → Judge walkthrough**:

- Run the clean invoice followed by the disguised duplicate. The original
  clears and the suffix variant goes to Review.
- Run the urgent bank-change sample and show the suffix mismatch and the
  bank-change reason. Run the untrusted approval claim to show the
  independent document-instruction check.
- Run the three split-PO installments in order in a fresh database. The
  first two clear and the third goes to Review.
- Run the grayscale missing-number sample to show how OCR evidence and
  missing critical fields appear in the same review trace.

These paths appear in the app-ready smoke report with their observed routes.
