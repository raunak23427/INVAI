# Synthetic invoice benchmark coverage

**708 records**, **101 scenario IDs**, **200 vendors**, **900 POs**, **14 layout families**.

File hashes, dependency order, vendor and layout split isolation, independent route recomputation, and scenario quotas passed.
A2 is exempt from the scan quota because its files are empty, corrupt, or have zero pages.
B1 is exempt from the scan quota because it is the clean digital control.
A1 includes a PNG scan, which remains an unsupported upload format.

| Split | Records | Clean baseline | Approve | Review | Reject | Replay | Scan |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dev | 360 | 126 | 182 | 145 | 30 | 3 | 103 |
| validation | 174 | 58 | 93 | 66 | 12 | 3 | 60 |
| test | 174 | 58 | 93 | 66 | 12 | 3 | 60 |

## Layouts

| Family | Structure | Records |
| --- | --- | ---: |
| 1 | Classic letterhead and ruled item grid | 60 |
| 2 | Stacked label cards and borderless services | 60 |
| 3 | Wide purchase register and footer PO | 60 |
| 4 | Professional letter with a lump-sum paragraph | 36 |
| 5 | Account statement with allocation rows | 36 |
| 6 | Field-service hours and rates | 36 |
| 7 | German VAT grid and side totals | 36 |
| 8 | Packing-list style and right-column totals | 36 |
| 9 | French pro forma style with two metadata blocks | 58 |
| 10 | Digital billing memo with inline PO | 57 |
| 11 | Two-page invoice with repeated table headers | 59 |
| 12 | Spanish tax-inclusive register | 58 |
| 13 | Landscape milestone certificate | 57 |
| 14 | Accounts receivable advice and totals-first layout | 59 |

## Scan conditions

| Condition | Records |
| --- | ---: |
| blurred | 30 |
| digital | 485 |
| grayscale | 61 |
| low_contrast | 40 |
| phone_photo | 37 |
| skewed | 21 |
| stamped | 34 |

## Scenario counts

| Scenario | Dev | Validation | Test |
| --- | ---: | ---: | ---: |
| A1 | 4 | 4 | 4 |
| A10 | 8 | 3 | 3 |
| A2 | 3 | 3 | 3 |
| A3 | 3 | 3 | 3 |
| A4 | 8 | 3 | 3 |
| A5 | 3 | 3 | 3 |
| A6 | 3 | 3 | 3 |
| A7 | 8 | 3 | 3 |
| A8 | 3 | 3 | 3 |
| A9 | 9 | 4 | 4 |
| B1 | 106 | 39 | 39 |
| B2 | 8 | 3 | 3 |
| B3 | 8 | 3 | 3 |
| B4 | 9 | 4 | 4 |
| B5 | 8 | 3 | 3 |
| B6 | 8 | 3 | 3 |
| B7 | 8 | 3 | 3 |
| C1 | 8 | 3 | 3 |
| C10 | 8 | 3 | 3 |
| C2 | 8 | 3 | 3 |
| C3 | 3 | 3 | 3 |
| C4 | 8 | 3 | 3 |
| C5 | 8 | 3 | 3 |
| C6 | 8 | 3 | 3 |
| C7 | 8 | 3 | 3 |
| C8 | 8 | 3 | 3 |
| C9 | 8 | 3 | 3 |
| D1 | 7 | 3 | 3 |
| D2 | 17 | 3 | 3 |
| D3 | 7 | 3 | 3 |
| D4 | 8 | 3 | 3 |
| D5 | 8 | 3 | 3 |
| D6 | 17 | 3 | 3 |
| D7 | 8 | 3 | 3 |
| D8 | 17 | 3 | 3 |
| D9 | 7 | 3 | 3 |
| E1 | 8 | 3 | 3 |
| E2 | 8 | 3 | 3 |
| E3 | 8 | 3 | 3 |
| E4 | 8 | 3 | 3 |
| E5 | 8 | 3 | 3 |
| E6 | 8 | 3 | 3 |
| E7 | 8 | 3 | 3 |
| E8 | 7 | 3 | 3 |
| E9 | 8 | 3 | 3 |
| F1 | 3 | 3 | 3 |
| F2 | 3 | 3 | 3 |
| F3 | 3 | 3 | 3 |
| F4 | 3 | 3 | 3 |
| F5 | 3 | 3 | 3 |
| F6 | 3 | 3 | 3 |
| F7 | 3 | 3 | 3 |
| F8 | 3 | 3 | 3 |
| F9 | 3 | 3 | 3 |
| G1 | 8 | 3 | 3 |
| G10 | 8 | 3 | 3 |
| G11 | 8 | 3 | 3 |
| G12 | 8 | 3 | 3 |
| G13 | 3 | 3 | 3 |
| G2 | 8 | 3 | 3 |
| G3 | 8 | 3 | 3 |
| G4 | 8 | 3 | 3 |
| G5 | 8 | 3 | 3 |
| G6 | 8 | 3 | 3 |
| G7 | 8 | 3 | 3 |
| G8 | 3 | 3 | 3 |
| G9 | 8 | 3 | 3 |
| H1 | 8 | 3 | 3 |
| H10 | 8 | 3 | 3 |
| H11 | 8 | 3 | 3 |
| H12 | 8 | 3 | 3 |
| H2 | 8 | 3 | 3 |
| H3 | 8 | 3 | 3 |
| H4 | 9 | 4 | 4 |
| H5 | 8 | 3 | 3 |
| H6 | 8 | 3 | 3 |
| H7 | 8 | 3 | 3 |
| H8 | 8 | 3 | 3 |
| H9 | 8 | 3 | 3 |
| I1 | 8 | 3 | 3 |
| I2 | 8 | 3 | 3 |
| I3 | 9 | 4 | 4 |
| I4 | 8 | 3 | 3 |
| I5 | 8 | 3 | 3 |
| J1 | 8 | 3 | 3 |
| J2 | 8 | 3 | 3 |
| J3 | 8 | 3 | 3 |
| J4 | 8 | 3 | 3 |
| J5 | 8 | 3 | 3 |
| J6 | 8 | 3 | 3 |
| J7 | 8 | 3 | 3 |
| J8 | 8 | 3 | 3 |
| J9 | 8 | 3 | 3 |
| K1 | 8 | 3 | 3 |
| K2 | 8 | 3 | 3 |
| K3 | 8 | 3 | 3 |
| K4 | 24 | 9 | 9 |
| K5 | 3 | 3 | 3 |
| K6 | 8 | 3 | 3 |
| K7 | 8 | 3 | 3 |
| L | 8 | 3 | 3 |

## Twelve seeded PNG previews

- [dev-0334-1.png](rendered_samples/dev-0334-1.png)
- [dev-0059-1.png](rendered_samples/dev-0059-1.png)
- [dev-0122-1.png](rendered_samples/dev-0122-1.png)
- [dev-0242-1.png](rendered_samples/dev-0242-1.png)
- [validation-0132-1.png](rendered_samples/validation-0132-1.png)
- [validation-0126-1.png](rendered_samples/validation-0126-1.png)
- [validation-0013-1.png](rendered_samples/validation-0013-1.png)
- [validation-0112-1.png](rendered_samples/validation-0112-1.png)
- [test-0025-1.png](rendered_samples/test-0025-1.png)
- [test-0147-1.png](rendered_samples/test-0147-1.png)
- [test-0115-1.png](rendered_samples/test-0115-1.png)
- [test-0130-1.png](rendered_samples/test-0130-1.png)
