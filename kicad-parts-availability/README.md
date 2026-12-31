# KiCad Parts Availability

Checks whether the parts of a KiCad project are in stock and publishes a report

- on the result page of the workflow run (job summary), and
- as a downloadable artifact (HTML, CSV and JSON).

Components that could not be checked, for example because the order number is missing, are listed too.

Supported vendors: **LCSC / JLCPCB** (`jlcpcb`).

## Usage

```yaml
name: Parts availability
on: [push, workflow_dispatch]

permissions:
  contents: read

jobs:
  parts:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: ValuTechGmbH/Actions/kicad-parts-availability@main
        with:
          project-path: hardware/my-board
          jlcpcb-app-id: ${{ secrets.JLCPCB_APP_ID }}
          jlcpcb-access-key: ${{ secrets.JLCPCB_ACCESS_KEY }}
          jlcpcb-secret-key: ${{ secrets.JLCPCB_SECRET_KEY }}
```

The runner needs Python 3.9 or newer, which GitHub's Ubuntu runners include. KiCad is not needed.

### Credentials

JLCPCB signs its API requests, so one key is not enough. You need the **app ID**, **access key** and
**secret key** of an app on the [JLCPCB API platform](https://api.jlcpcb.com/) with access to the
Components API. Store them as repository or organization secrets.

If the app has an [IP whitelist](https://api.jlcpcb.com/docs/ip-whitelist), it must include the runner.
GitHub-hosted runners have changing addresses, so either leave the whitelist off or use a self-hosted
runner with a fixed address.

GitHub does not pass secrets to pull requests from forks. The action fails there, but still writes its report.

### Inputs

| Input | Default | Description |
| --- | --- | --- |
| `project-path` | required | Folder containing the KiCad project, or the path of a `.kicad_pro` file |
| `jlcpcb-app-id` | | JLCPCB API app ID |
| `jlcpcb-access-key` | | JLCPCB API access key |
| `jlcpcb-secret-key` | | JLCPCB API secret key |
| `vendors` | `jlcpcb` | Comma-separated list of vendors to check |
| `board-quantity` | `1` | Number of boards to build, multiplied with the quantity per board |
| `own-stock` | `true` | Also show your own parts stored at JLCPCB. Set it to `false` in public repositories, because everyone who can see the run can see the quantities |
| `fail-on` | `none` | `none`: only report. `unavailable`: fail if a part is short, out of stock or unknown. `any`: also fail on parts without a usable order number |
| `artifact-name` | `parts-availability-report` | Must be unique within a run, so set it when checking several projects |

The action always fails if the project cannot be read or a vendor cannot be queried, so that a broken
check is never mistaken for a good result.

If the artifact cannot be uploaded, for example because the storage quota is used up, the action only
warns. The report is still on the result page, and `artifact-url` is empty.

### Outputs

`available-count`, `unavailable-count`, `unchecked-count`, `report-path`, `artifact-url`

## How parts are identified

The order number is read from the symbol properties. The first one with a valid number is used:

| Vendor | Properties, in order | Format |
| --- | --- | --- |
| LCSC / JLCPCB | `LCSC Part #`, `LCSC`, `JLCPCB`, `JLCPCB Part #` | `C` followed by digits |

| Status | Meaning |
| --- | --- |
| ✅ Available | JLC stock or my stock covers the needed quantity |
| ⚠️ Not enough stock | Some stock, but neither covers the needed quantity alone |
| ❌ Out of stock | Neither has any stock |
| ❓ Unknown part number | The vendor does not know the number |
| 🚫 Check failed | The vendor could not be queried |

Components without a valid number are listed as *unchecked*. Components marked as DNP or excluded from
the BOM are listed as *skipped*.

### Good to know

- *JLC Stock* is what the JLCPCB API reports for assembly. The LCSC shop can show a different number.
- *My Stock* is the parts library of the JLCPCB account the API key belongs to: parts bought from JLCPCB,
  ordered through global sourcing, or consigned. Parts you offer for resale are not counted. If it cannot
  be queried, the action warns and leaves the column empty.
- Prices are the JLCPCB list prices in USD at the tier for the needed quantity. The total covers all checked
  parts with a price, including those you already own or that are out of stock. It is an estimate: minimum
  order quantities, assembly and feeder fees, taxes and shipping are not included.
- Reused sheets need a project saved with KiCad 7 or newer.
- KiCad 10 design variants are not evaluated; the default variant is checked.

## Development

Run the tests:

```bash
python3 -m unittest
```

Check the [sample project](sample-project/) locally, with `JLCPCB_APP_ID`, `JLCPCB_ACCESS_KEY` and
`JLCPCB_SECRET_KEY` set in the environment. The report is written to `parts-availability-report/`:

```bash
INPUT_PROJECT_PATH=sample-project python3 -m parts_availability
```

### JLCPCB API reference

- [Official basics](https://api.jlcpcb.com/docs/start) and
  [request signature](https://api.jlcpcb.com/docs/api-request-signature). The endpoint details are not public.
- [Unofficial transcript of the endpoint documentation](https://github.com/holla2040/hendley/blob/HEAD/docs/api-reference.md),
  with corrections from live calls. For example, the private library is paged with `currentPage`, not `pageNum`.

### Adding a vendor

To add a vendor, implement `Vendor` from [vendors/base.py](parts_availability/vendors/base.py) and add it to
`VENDORS` in [vendors/\_\_init\_\_.py](parts_availability/vendors/__init__.py). Then add its credentials to
[action.yml](action.yml), both as inputs and in the `env` of the check step.
