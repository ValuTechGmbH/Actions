# Sample project

A small KiCad 10 project to try the action. Its symbols are chosen to show every section of the report:

| Reference | Case | Expected in the report |
| --- | --- | --- |
| U1, C1, C2, R101, R201, D101, D201 | Valid order numbers, one in each supported field | Checked against the live stock |
| R1 | Well-formed number that does not exist | Unknown part number |
| C3 | `LCSC` = `TBD` | Unchecked, invalid number |
| J1 | No order number | Unchecked, missing number |
| C4 | Do not populate | Skipped |
| TP1 | Excluded from BOM | Skipped |

`led.kicad_sch` is used twice to cover repeated hierarchical sheets.
