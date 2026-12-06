# SWEET-SURE results explorer

An entirely local Dash app for validated Pathways indicator results.
Every chart uses years on the X axis. The app reads the existing results and
does not recalculate inventories or indicators.

The default view is `results/stem_2026_11_24/dashboard_refined_metals`: the 60
refined-element input indicators and five alloy-mass indicators, across the
four SPS base scenarios and seven years (2020–2050). It excludes
EF 3.1 and RELICS indicators. This is a filtered view of the full validated
release at `results/stem_2026_11_24/refined_metals_oilroute_v6`, which reconciles
all 40,880 scenario-year-indicator totals and independent scores; see
[`results/stem_2026_11_24/VALIDATION.md`](../results/stem_2026_11_24/VALIDATION.md)
and the [release validation summary](../results/stem_2026_11_24/release_verification_oilroute_v6/validation.json).

From the repository root:

```bash
python3 -m venv .venv-dashboard
.venv-dashboard/bin/python -m pip install -r dashboard/requirements.txt
.venv-dashboard/bin/python -m dashboard.app
```

Open **http://127.0.0.1:8050**. Override the port with `--port 8051` or select
another completed batch with `--results /path/to/indicator-batch`.

The app contains only the four baseline scenarios and starts with a
refined-metal indicator. Shock and sensitivity scenarios are excluded from the
scenario selector and charts. Select one of the two material families, an
indicator, four sectors, three contribution locations or
101 final-energy uses. Refined elements are displayed in tonnes while retaining
kilograms in downloadable native values. Clear the final-energy dropdown to
include all uses. An empty scenario, sector or location selection shows an empty
chart.

The **Refined-metal inputs** family reports tonnes of contained element in
explicitly selected refined products; **Alloy inputs** reports tonnes of whole
alloy product. Both include direct suppliers and markets, excluding transfers
between selected forms of the same indicator. The scope notice and expandable
product list explain each boundary and factor. A JSON definition download carries
the product list, factors, sources and coverage gaps. These quantities can overlap
across indicators and must not be summed. Their location filter identifies the
consuming activity at the counted delivery, not the mining or refining origin.

The [November 2026 release validation](../results/stem_2026_11_24/release_verification_oilroute_v6/validation.json)
compares the current release with prior baseline totals and checks the
scenario-year results. Refined-metal coverage and calculation details are in the
selected batch's `method_registry.json` and `provenance.json`.

The selected batch is built from the 24 November 2026 STEM delivery using
Premise's upstream `master` branch and ecoinvent 3.12 cutoff. The full release
validation and build provenance record the resolved revisions, input hashes and
coverage details. Earlier batches remain available for comparison.

The boundary includes energy-specific equipment and its upstream manufacture.
Vehicle bodies, chassis, roads and general buildings are excluded. Quantities
are lifetime-attributed scenario totals, not annual equipment sales or marginal
policy additions. Numerical agreement does not certify complete physical metal
demand: boiler materials, transport proxies, fuel-cell CHP proxies and unresolved
aggregate equipment remain documented limitations. The expandable coverage
register and CSV/JSON exports carry this boundary. Primary/secondary shares are
not inferred. The previous `results/sps_base/` batch is retained for comparison.

- **Scenario comparison:** one line per scenario, with annual impacts or signed
  percentage changes from the fixed 2020 baseline.
- **Contributions:** one selected scenario, split by sector, contribution
  location or final-energy use. Annual bars preserve negative contributions;
  the dotted line shows the net total. The variable view groups all but the ten
  largest uses into an explicit residual so totals stay unchanged.
- **Period summary:** annual endpoint values and change relative to the absolute
  first-year value. Percentage changes from zero remain undefined.
- **Exports:** the current plotted series as CSV, including original units and
  values, quantity basis, selected products, location basis and limitations;
  an SVG image is available from the chart toolbar.

Data come from the selected batch's `df_final.parquet` and `method_registry.json`.
The app checks their SHA256 hashes, units, independent-check count and complete
scenario/year/indicator/energy-use/location grid. The filtered view keeps the
original validated score rows and metadata for the two material families.
Inactive uses and zero-valued indicators are explicit zeros. Negative
contributions retain their signs. Older six-indicator batches with a validated
`toby_export/` remain supported. Data stay on the local computer. Styles and
JavaScript are served locally.

Numerical and browser checks:

```bash
.venv-dashboard/bin/python -m pip install -r dashboard/requirements-dev.txt
.venv-dashboard/bin/python -m pytest tests/test_dashboard.py -q
PLAYWRIGHT_BROWSERS_PATH=.venv-dashboard/browsers .venv-dashboard/bin/python -m playwright install chromium --only-shell
# With the app running on port 8050:
.venv-dashboard/bin/python dashboard/browser_smoke.py
```

The numerical checks compare plotted annual totals with the validated indicator
totals. Browser screenshots and the interaction report are saved in a preview
directory under the selected results batch. The browser script accepts
`--results` for the artifact directory and `--url` for another running app.

Built with [Dash callbacks](https://dash.plotly.com/basic-callbacks),
[dropdowns](https://dash.plotly.com/dash-core-components/dropdown) and
[CSV downloads](https://dash.plotly.com/dash-core-components/download).
