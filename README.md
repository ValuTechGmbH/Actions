# Actions

Reusable GitHub Actions. Each action lives in its own folder with its own README.

| Action | Purpose |
| --- | --- |
| [kicad-parts-availability](kicad-parts-availability/) | Reports the availability of the parts in a KiCad project at LCSC / JLCPCB |

Reference an action by its folder:

```yaml
- uses: ValuTechGmbH/Actions/kicad-parts-availability@main
```

If this repository is private, allow other repositories to use it under
*Settings → Actions → General → Access*.
