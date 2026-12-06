# Refined metal demand from STEM capacity additions

This exercise covers `SPS1_bas0`, `SPS2_bas0`, `SPS3_bas0` and `SPS4_bas0` in
Switzerland. It will link annual capacity additions to construction activities
and use Edges to calculate refined metal demand.

## Lifecycle schedules and timelines

The lifecycle schedule covers 14,007 new-installation cohorts across 145
technology designs. The [maintenance review](MAINTENANCE_CLOSURE.md) explains the
source evidence, inventory boundaries and remaining gaps. The December STEM
delivery, extracted scenario inputs, licensed Brightway data and generated
results are local inputs and outputs.

The lifecycle results directory contains two PDFs. The asset-type overview
shows 23 representative cohorts on 24 pages. The detailed PDF includes one
timeline for each of the 145 designs. Both use the signed lifecycle schedule.
Regenerate them from the repository root after producing the lifecycle ledger.

```sh
python -B dev/stem_construction_metals/report_maintenance_closure.py
python -B dev/stem_construction_metals/plot_lifecycle_timelines.py
python -B dev/stem_construction_metals/plot_asset_type_timelines.py
python -B dev/stem_construction_metals/verify_lifecycle_schedule.py
```

## Scenario inputs

- [STEM capacity and additions](inputs/stem_sps_baselines.csv) contains 463
  rows per baseline, copied from the four baseline workbooks in
  `~/OneDrive/OneDrive_1_03-12-2026.zip`. The ZIP's SHA-256 is
  `f797a64e6b8b1c0af546b47ddec9e989c0d571e5eba16431d91b43de4e3a992b`.
  `extract_capacity.py` reads the saved Excel values and preserves the source
  variable names, units and blanks. The top-level fuel synthesis additions
  row is blank in each workbook. The individual fuel synthesis technology
  rows contain values.
  The 119 vehicle addition rows cover cars, urban buses, coaches, light duty
  vehicles and heavy duty vehicles. Cars are reported in millions and the
  other groups in thousands. Vehicle totals and their detailed rows are both
  preserved, including the source label `Cars stock additions additions` for
  the car total. Use only the detailed rows when summing technology demand.
- [Full Premise input](inputs/stem_sps_baselines_full.csv) contains 2,355 rows
  per baseline. Formatting the December ZIP produces a byte-for-byte match
  to the scenario CSV used to build all 28 Brightway databases.
- [Baseline workbooks](inputs/workbooks) are the local copies extracted from
  the November delivery. Their SHA-256 hashes match the four workbook members
  in the December ZIP.

To reproduce the capacity CSV with the Premise environment active:

```sh
python -B dev/stem_construction_metals/extract_capacity.py \
  --archive "$HOME/OneDrive/OneDrive_1_03-12-2026.zip"
```

The reporting years are 2020, 2022, 2025, 2030, 2035, 2040 and 2050. The
workbooks describe capacity additions as newly installed capacity reported
for the whole period represented by each milestone. The CSV preserves the
workbook's `/yr.` unit labels and the reported figures without annualizing them.

## Additions dashboard

Open `results/stem_construction_metals/additions_dashboard/index.html` in a
browser to compare the four baselines by technology. The dashboard is self
contained and defaults to the 2025–2050 comparison. The **Full timeline** option
shows 2021–2050. The adjacent
`annual_additions.csv` has both windows. Filter `phase` to `projection` to
select 2025–2050. The 2025 estimate is the final annual value from the
2023–2025 reporting period. The dashboard adds only that annual value to the
comparison totals, while the source table shows the full period total.

The default estimate fits a monotone cubic curve (PCHIP) to cumulative
additions at the milestones and takes the increase in each calendar year.
It fits periods through 2025 and later periods separately. The early jump
in the reported additions therefore has no effect on the fit from 2026 onward.
The even split is also available and assigns the same amount to each year of
a reporting period. Both estimates preserve each reported period total. The
CSV contains the smoothed estimate in `annual_additions` and the even split
in `even_additions`. Each series is smoothed independently, so a smoothed
aggregate can differ from the sum of its smoothed components in an individual
year. The 2020 opening value appears in the reported totals table because the
source does not specify the start of its period. Vehicle additions are
converted to vehicle counts.

Rebuild with `python -B dev/stem_construction_metals/build_additions_dashboard.py`
in the Premise environment.

### Baseline lifecycle scores

Open `results/stem_construction_metals/additions_dashboard/lifecycle_comparison.html`
to compare SPS1–SPS4. The comparison shows totals relative to SPS4, separate
annual and cumulative charts, and breakdowns by event type or technology group.
Each scenario links to a detailed pivot with scheduled totals, weighted per-bundle
scores and filtered CSV downloads. The dashboard shows the 65 RELICS extraction
indicators. The full run exports also include the two Edges copper-route indicators.
Scheduled values below 1 kg in magnitude display as zero after aggregation.
The same cutoff applies to filtered pivot downloads. The annual source CSVs
retain full precision.

Run the scorer against the signed lifecycle ledger, verify each export, then
regenerate the dashboard. Use the Premise environment for scoring and the path
to a Python environment with `scikit-umfpack` for the sparse solver.

```sh
for scenario in SPS1_bas0 SPS2_bas0 SPS3_bas0 SPS4_bas0; do
  python -B -m dev.stem_construction_metals.score_lifecycle \
    --scenario "$scenario" --linear --solver-python /path/to/umfpack/python \
    --material-corrections "results/stem_construction_metals/material_corrections/${scenario}_corrections.parquet"
  python -B -m dev.stem_construction_metals.verify_lifecycle_scores \
    --scenario "$scenario" \
    --output "results/stem_construction_metals/maintenance/lifecycle/scores/${scenario}_linear"
done
python -B dev/stem_construction_metals/build_additions_dashboard.py
```

The `results/stem_construction_metals/maintenance/lifecycle/scores/` directory
contains the four scenario runs, each with the method registry, endpoint
weights and reconciliation report. The combined annual CSV is next to the
comparison dashboard. Dated scores interpolate between matching suppliers in
year-specific Premise databases. The 2050 edition supplies later scores where
matched. Undated events and suppliers without a matching endpoint use the
ledger edition. See each scenario's `interpolation_coverage.csv`.

Passenger BEV and gasoline plug-in hybrid construction uses the Porsche
Taycan non-cell battery hardware from the Glans et al. teardown inventories
published in CLIC. The calculation preserves the existing NMC622 cell
suppliers and quantities and uses the existing pack rating of 0.155 nominal
kWh/kg to scale the teardown recipe. It cancels the original non-cell
production inputs, including the generic electronics and battery management
system. Pack assembly electricity, the factory input and market transport
still follow the original inventories. The same rule applies to explicit
passenger traction-pack replacements if scheduled. The cut-off retirement
ledger uses the original vehicle's waste quantities and treatment. The
manufacturing comparison holds capacity and cell mass fixed. For the large
BEV, the Taycan recipe represents about 278 kg of non-cell materials at
97.3 kWh, alongside the original 448 kg of cells. Retirement is still
scheduled on the original 628 kg basis. The small
plug-in hybrid packs use a capacity-scaled BEV hardware proxy. The
`vehicle_pack_hardware_deltas.csv.gz` export records the signed supplier
changes, and `--legacy-pack-hardware` reproduces the original score basis.

The approved glider, stationary LFP control, hydro winding and condensing
boiler inventories are applied as signed changes to the lifecycle ledger.
The [material correction report](../../results/stem_construction_metals/material_corrections/README.md)
documents their sources, scope and before-and-after scores. Each released run
records the signed exchanges in `material_correction_deltas.csv.gz` and the
source ledger checksum in its validation manifest. The dashboard release
reconciles the recalculated lifecycle scores to the approved correction deltas
and checks the sensitivity references against the new baseline.

### Component sensitivities

Open `results/stem_construction_metals/additions_dashboard/component_sensitivities.html`
for construction comparisons against each SPS baseline. The view compares a
2 MW direct-drive wind turbine, passenger EV battery chemistries, NMC622
stationary packs, ground and rooftop CdTe PV, two utility PV module mixes,
and SOEC instead of PEM hardware. The case YAML identifies the affected
equipment, material indicators and documented battery pack energy densities.

The substitutions use the original installation dates and scheduled bundles.
Use equal documented gross pack capacity and assume the same usable fraction.
The passenger EV LFP, NMC811 and NCA cases pair their respective cell
suppliers with the BYD Tang, Tesla Model Y AWD and Tesla Model S non-cell
inventories. A separate EQS case replaces only the Taycan hardware while
keeping the NMC622 cells. The material coverage of pack electronics follows
the published teardown and generic component suppliers. These are specific
hardware designs, so their tantalum scores support sensitivity analysis.
The utility PV mix cases retain total panel area and the source's common
nameplate power per square metre. CdTe uses the matching complete installation
inventory and its own panel area. The hardware-only electrolyser case scales
both stack and balance of plant to equal hydrogen output capacity.

The construction comparison removes transferred retirement burdens from the
alternate construction activities using the reviewed retirement links. The
separate CdTe module treatment view uses the existing module retirement and
early-failure dates, scales discarded mass to the alternate system's embedded
treatment quantity, and uses the CdTe treatment inventory. This view covers
module treatment only. The other cases cover construction.

The refined-metal inputs follow the reviewed product boundaries and include
direct deliveries where a first-build recipe is flattened. RELICS results
measure in-ground extraction. The two measures appear separately.

Run in the Premise environment, with the same solver environment used above.

```sh
for scenario in SPS1_bas0 SPS2_bas0 SPS3_bas0 SPS4_bas0; do
  python -B -m dev.stem_construction_metals.score_component_sensitivities \
    --scenario "$scenario" --solver-python /path/to/umfpack/python
  python -B -m dev.stem_construction_metals.score_component_sensitivities \
    --scenario "$scenario" --solver-python /path/to/umfpack/python --pv-treatment
done
python -B dev/stem_construction_metals/build_additions_dashboard.py
```

The annual CSV in the dashboard folder reports baseline, variant and signed
change in kilograms. The scenario-level files under
`results/stem_construction_metals/maintenance/lifecycle/component_sensitivities/`
contain the signed supplier substitutions and validation checks.

## Construction mapping

`construction_mapping.yaml` records equipment choices, reference capacities,
and unresolved conversions. `map_construction.py` resolves those selections
against the Brightway project. It covers the 232 detailed STEM addition rows,
including those with no reported additions. Aggregate rows are kept in the
source data and excluded from the construction crosswalk to avoid double counting.

The output directory `results/stem_construction_metals/construction_mapping/`
contains the asset crosswalk, the component list, and an activity lookup by
scenario and year. The crosswalk reports the workbook unit, the equipment
rating, and the bundle quantities per workbook unit and per annual CSV unit
where the units can be reconciled. Use the quantity stated for each component
in the bundle. For example, 1 GW of wind additions needs 500 bundles, each with one
2 MW turbine and one matching grid connection. The annual CSV uses actual
vehicle counts, while the workbook uses millions for cars and thousands for
other vehicles.

`matched` identifies a construction reference with a documented capacity.
`proxy` uses a representative technology or scale. `needs_basis` means the
equipment exists and a conversion input is missing. `partial` identifies an
incomplete construction bundle. `unresolved` means there is no defensible
candidate in the checked inventory. `existing_stock` identifies a vehicle
row that describes the existing stock. `partial_conversion_approved` identifies
an approved conversion for the mapped equipment only, such as the packs in
centralized, service-sector, industrial and residential battery storage.

Before scoring, review proxies for representativeness and inspect the
construction scope flags. Several vehicle and equipment activities include
replacement or end-of-life within their foreground exchanges. The component
list records the direct lifecycle links identified at the 2025 SPS1 reference.
The corresponding inventories need a construction-only demand before they
can be used to estimate first-installation metal requirements.

For both PEM size classes and SOEC, `initial_build_demands.csv` provides
the supplier demands per reference installation in each scenario database.
Use this recipe in place of the two unadjusted equipment activities. One
installation delivers about 0.618 MW of hydrogen on an LHV basis, calculated
from 2,964,315.35 kg over 20 years at 8,000 operating hours per year and
120 MJ/kg. The recipe retains the complete 1 MWe stack once. Its hardware
amounts match Table 2 in Bareiß et al. (2019) for one stack, despite the
provider's conflicting replacement note. The operating inventory separately
counts stack replacements. The balance-of-plant inputs are retained with one
75 kW motor drive instead of the two included over the plant lifetime.
Large PEM systems use repeated 1 MWe modules with separate balance of plant.
The modular proxy may overstate equipment shared across a large installation.
SOEC uses approximately 0.788 MW of hydrogen output per 1 MWe reference
installation, using 42.3 kWh/kg of input electricity and a 120 MJ/kg hydrogen
LHV. It retains one stack and one balance of plant, with five initial 15 kW
motor drives and one initial 1.1 kW drive.

The industrial gas heat-pump mapping uses a local manufacturing workbook
under `results/stem_construction_metals/industrial_gas_heat_pump/`.
Rebuild it from the local source ledger with
`python dev/stem_construction_metals/build_industrial_gas_heat_pump.py` before
compiling the crosswalk. The 19.1 kWth package is a low-temperature proxy.
The crosswalk writes signed supplier amounts for one package in each scenario
database to `initial_build_demands.csv`. Treat waste-treatment amounts as
signed demands. The workbook and ledger are for internal analytical use.

The single-family, multi-family and services-sector gas fuel-cell CHP
routes share a 1 kWe domestic SOFC design from Staffell, Ingram and Kendall
(2012), DOI 10.1016/j.ijhydene.2011.10.060.
It includes one stack, the gas processor and the balance of plant. Rebuild
the local workbook from its source ledger under
`results/stem_construction_metals/services_sofc/` with
`python dev/stem_construction_metals/build_services_sofc.py` before compiling
the crosswalk. One MWe of additions requires 1,000 packages. The workbook
records the auxiliary alloy assumption and the ceramic precursor conversions.
For multi-family buildings, linear scaling may overestimate materials when
several modules share equipment.

The retirement recipe covers 79.041 kg of first-fit dry materials per 1 kWe
unit, including the equipment, first stack and two catalyst charges.
The oxide catalyst charges use two-year and five-year service proxies for
desulphurisation and reforming. The balance of plant and fuel processor
hardware retire at ten years. Accumulate annual STEM equivalent full-load
hours up to 20,000 hours per stack, and retire the final installed stack
with the plant. For missing projection years after 2050, use the last year's
full-load hours. Exclude stack manufacturing binders and solvent from the
retired mass. Keep the high-chromium alloy intact as a scrap handoff.

The separated nickel oxide and yttria-stabilised zirconia have 0.667 kg of
oxide-equivalent feed per stack. Count the electricity, reagents and rinse
water from Mori et al.'s small-pilot route scaled to this fraction. The
result is about 1,035 kWh per 1 kWe stack. This treatment intensity depends
strongly on scale. The recovery benefit is zero. The LSM coating is a
separate physical handoff. Pollutant loading, disassembly, additional
processing, residue and wastewater disposal, and alternative waste routes
remain open. Run `verify_micro_sofc_retirement.py` after compiling the schedule.
[Staffell et al. design and life](https://doi.org/10.1016/j.ijhydene.2011.10.060) ·
[Mori et al. pilot inventory](https://doi.org/10.1016/j.ijhydene.2024.08.411) ·
[SOFC alloy and ceramic separation](https://doi.org/10.1002/aenm.202201805)

For services-sector CHP using hydrogen directly, the initial-build recipe
expands the 1 kWe PEM assembly used by the Swiss operating inventory.
It counts one stack and one balance-of-plant unit per kWe. The assembly's
5.263 stacks represent 20,000 hours of operation. Building-side heat
recovery and shared installation equipment are unquantified.

The district-heating hydrogen CHP recipe uses a 100 kWe net stationary PEM
system with Magnaval et al.'s HTWOL v0.3 stack and balance-of-plant sizing.
The 124 kW gross rating uses the electrical loss allowance from LBNL's
100 kWe CHP design. One on-site heat exchanger is included. Rebuild the
workbook with `python dev/stem_construction_metals/build_district_hydrogen_pem.py`.
The source files and traceable supplier ledger are under
`results/stem_construction_metals/district_hydrogen_pem/`.

The industrial hydrogen CHP recipe uses a 2 MWe net-equivalent DEMCOPEM
plant with 336 installed stacks and six inverter groups. The workbook
documents the graphite-composite plate assumption, the HTWOL sizing of
shared equipment, and the four on-site heat-exchanger duties. Rebuild it with
`python dev/stem_construction_metals/build_industrial_hydrogen_pem.py`.
It reads the HTWOL source files shared with the district recipe and the
DEMCOPEM final report under
`results/stem_construction_metals/industrial_hydrogen_pem/`.

The pumped-storage route uses the incremental 900 MW Nant de Drance
project. The workbook counts six reversible machines, plant electrical
equipment, the dedicated underground cable and the new civil works,
including the upper dam raising. The pre-existing dams and reservoirs
are outside its scope. Rebuild the recipe with
`python dev/stem_construction_metals/build_nant_de_drance.py`. The workbook
and material ledger are under `results/stem_construction_metals/nant_de_drance/`.

The natural gas reforming route without carbon capture uses the NREL plant
design at 187.25 MW of hydrogen output on a lower-heating-value basis. The
workbook includes the four on-site materials in Table 2 and documents the
provider and density assumptions. Rebuild it with
`python dev/stem_construction_metals/build_smr.py`. The workbook and ledger
are under `results/stem_construction_metals/smr/`.

The CCS variant uses that reformer with an additional IEAGHG Case 1A
MDEA capture, dehydration and compression package. The inventory scales the
capture equipment to the same hydrogen output and covers materials through
the on-site 11 MPa CO₂ export point. Build the no-capture recipe first,
then run `python dev/stem_construction_metals/build_smr_ccs.py`. The workbook
and source ledger are under `results/stem_construction_metals/smr_ccs/`.

The pellet factory recipe takes the initial materials from the Swiss-reference
ecoinvent plant and expands the buildings and silos to remove explicit
replacement and retirement flows. Its rated pellet output is 30 MW at
50,000 tonnes per year, 8,000 operating hours and 4.8 kWh/kg. Rebuild with
`python dev/stem_construction_metals/build_pellet_factory.py`. The workbook
and material ledger are under `results/stem_construction_metals/pellet_factory/`.

Manure fermentation uses the initial materials of the 500 m³ covered
Swiss agricultural digester. The output rating is 0.27623 MW of raw biogas
from 350,000 m³ per year at 22.73 MJ/m³ and 8,000 operating hours. Rebuild
with `python dev/stem_construction_metals/build_manure_digester.py`. The
workbook and ledger are under `results/stem_construction_metals/manure_digester/`.

Biomethane upgrading uses the HZI 250 Nm³/h amine package, with an estimated
material split constrained by its declared 18.9 t weight. Its output is
1.26665 MW of recovered methane on a lower-heating-value basis. Rebuild
with `python dev/stem_construction_metals/build_biomethane_upgrader.py`.
The workbook and ledger are under `results/stem_construction_metals/biomethane_upgrader/`.

At retirement, route the screened 18.9 t dry hardware through the bulk
metal handoffs and Swiss treatment of the floor, 423 kg of packing,
120 kg of field cable and 30 kg of controls. Use the waste-fibreboard
composition as a proxy for the 655 kg plywood floor and model Swiss
incineration with collection. The polypropylene packing route assumes
that the material can be decontaminated and accepted.

Drain the 2 m³ vendor-specified aqueous MDEA charge once at retirement.
Use 1,045 kg/m³ as the density proxy and count Swiss collection and one
electrodialysis pass with 11.78 kWh of electricity and 4.88 g of sodium
sulfate per package. The model treats the vendor equipment weight as dry.
The solvent concentration, spent brine and membrane treatment, and
replacement quantities for packing and adsorbents remain open. The
digester and routine operating chemical use have separate inventories.
Use the large amine plant's 20-year technical lifetime as a proxy.
The treatment assigns zero recovery credit. Run
`verify_biomethane_upgrader_retirement.py` to check equipment and solvent
mass, providers and cohort dates.
[HZI package specification](https://www.avesco.ch/fileadmin/user_upload/ProduktDaten_Amine_Scrubbing_EN_web_Avesco.pdf#page=2) ·
[Danish Energy Agency lifetime](https://ens.dk/sites/ens.dk/files/Analyser/version_11_-_technology_data_for_renewable_fuels.pdf#page=73) ·
[MDEA pilot treatment, Table 4](https://www.deswater.com/DWT_articles/vol_196_papers/196_2020_48.pdf#page=9) ·
[Swiss waste wood guidance](https://www.bafu.admin.ch/en/waste-wood)

The BECCS retirement recipe moves the BIGCC dismantling service from the
Swiss operating inventory to the scheduled plant retirement. Its original
positive allowance matches the construction allowance per kWh in each
design database. Apply the exported negative adjustment only to operating
output attributed to the modeled new cohorts.

For the nominal 450 MWe base-plant bundle, use the source ratio of capture
service to construction to estimate 3.85 Mt of CO₂ captured per year over
the 25-year design period. Scale the VTT power-plant example to the implied
incoming CO₂ at 90% capture. The resulting 326 t of 30% aqueous
monoethanolamine represents the estimated final charge. Count Swiss
collection and about 2.34 TJ of reclaimer heat, 206 t of feed water and
1.22 t of pure sodium hydroxide equivalent. These rates come from the
Mongstad campaign and the reclaimer curves in Figures 6 and 7. Routine
solvent degradation remains part of operation. The final residue route,
capture hardware and shared transport and storage decommissioning still
need inventories. The capture service embeds generic lifetime counts for
equipment such as 10 MW gas turbines, whose scale and replacement basis
need confirmation before using them as installed hardware. Recovered
solvent earns zero credit. Run `verify_beccs_retirement.py` after rebuilding.
[CLIC BECCS operating inventory](https://clic.psi.ch/datasets/electricity-production-at-biomass-fired-igcc-power-plant-post-pipeline-200km-storage-1000m/) ·
[VTT MEA inventory proxy](https://finalreports.fi/wp-content/uploads/2023/12/D129-Data-package-about-EHS-requirements-related-to-the-capture-transfer-and-intermediate-storage-of-CO2-in-Finland.pdf#page=17) ·
[Mongstad reclaimer measurements](https://tcmda.com/app/uploads/sites/5/2021/01/MEA_Papers_final.pdf#page=151)

Power-to-gas methanation uses the Falkenhagen catalytic demonstration
addition. The 576 kW HHV maximum is 0.51811 MW LHV. The inventory covers
the installed methanation equipment and site works, including the dedicated
CO₂ receiving system. The project reused its electrolyzers and grid
equipment. Rebuild with
`python dev/stem_construction_metals/build_falkenhagen_methanation.py`.
The workbook and ledger are under `results/stem_construction_metals/falkenhagen_methanation/`.

Wood gasification uses the Swiss ecoinvent gasifier construction inventory.
Its 5 MW syngas reference corresponds to 3.60125 MW of finished biomethane
from 33.5 tonnes of dry wood per day, 0.270 Nm³/kg dry wood and 34.4 MJ/Nm³
LHV. The partial recipe covers wood preparation, gasification and syngas
conditioning. Dedicated methanation and methane compression equipment fall
outside the documented construction scope. Each scenario uses the material
and construction energy suppliers linked to its Swiss gas factory. Rebuild with
`python dev/stem_construction_metals/build_wood_gasification.py`.
The workbook and ledger are under `results/stem_construction_metals/wood_gasification/`.

Dry renewable waste gasification uses the GAYA demonstration plant. The
construction recipe treats the reported 400 kW SNG rating as LHV and uses
the published methanation reactor geometry and grade. The waste handling,
gasifier, cleanup equipment and dedicated site works use screening estimates
based on the plant layout. The conversion uses demo-scale material intensity
per MW. Rebuild with `python dev/stem_construction_metals/build_gaya_waste_gasification.py`.
The workbook and source ledger are under `results/stem_construction_metals/gaya_waste_gasification/`.

Wet renewable waste gasification uses PSI HydroPilot, at an estimated
66 kW of methane LHV in the raw product gas. This rating applies PSI's
commercial throughput-to-output ratio to the pilot's 110 kg/h wet feed
capacity. The partial recipe estimates initial equipment and media through
gas-liquid separation. It records the initial ruthenium mass separately
because the scenario backgrounds lack a ruthenium supplier. Rebuild with
`python dev/stem_construction_metals/build_hydropilot.py`. The workbook,
source ledger and unlinked metal amount are under
`results/stem_construction_metals/hydropilot/`.

Wood ethanol uses the stand-alone New Bern design in NREL/TP-421-7942.
The rated 21,700 lb/hour of anhydrous ethanol corresponds to 73.2753 MW LHV.
The material estimate follows the report's equipment schedule, including
tile-lined concrete fermentation tanks, stainless pretreatment and distillation
equipment, lignin dewatering, dedicated boiler and site works. Shared pulp
mill services fall outside the construction boundary. Rebuild with
`python dev/stem_construction_metals/build_new_bern_ethanol.py`. The workbook and
source ledger are under `results/stem_construction_metals/new_bern_ethanol/`.

Fischer–Tropsch diesel from wood uses Tijmensen et al.'s poplar IGT-R
design. The 150.7 MW raw liquid output gives 89.11 MW LHV of finished diesel
after hydrocracking and product separation. Shared construction is allocated
across finished liquids and net electricity by energy. The finishing train
is allocated across liquids only, and dedicated diesel storage goes to diesel.
Rebuild with `python dev/stem_construction_metals/build_poplar_ft_diesel.py`.
The workbook and unallocated quantities are under
`results/stem_construction_metals/poplar_ft_diesel/`.

Power-to-liquid diesel uses the GTL plant and paired RWGS reactor activities
linked by the Premise route. Van der Giesen Table S3 gives 3,314.86 MW LHV of
diesel, 36.503% of the four liquid products by energy. This partial recipe
uses first catalyst and sorbent charges in the RWGS pairs and records the
unrated blending tank and unquantified FT catalyst as scope gaps. The recipe
covers the conversion plant from supplied hydrogen and carbon dioxide. Rebuild
with `python dev/stem_construction_metals/build_ptl_diesel.py`. The workbook and
source ledger are under `results/stem_construction_metals/ptl_diesel/`.

Power-to-liquid gasoline uses the NREL methanol-to-gasoline equipment design
with synthesis and methanol-water distillation adapted for captured CO₂ and
hydrogen feed. The reference produces 163.19 MW LHV of gasoline. The recipe
assigns 88.50% of shared construction to gasoline by energy and includes the
dedicated gasoline tank in full. Equipment materials and initial catalyst
amounts use screening estimates. Upstream feed plants and the CLIC-specific
hydrofinishing step fall outside the recipe. Rebuild with
`python dev/stem_construction_metals/build_ptl_gasoline.py`. The workbook and
source ledger are under `results/stem_construction_metals/ptl_gasoline/`.

The below-60 kW, 60–100 kW, 100–140 kW and above-140 kW conventional
gasoline hybrids use the pinned CLIC EURO-6d Mini, Small, Medium and Large
inventories, rated at 56.606, 79.615, 130.483 and 148.312 kW.
Their first-build recipes retain one traction pack and the factory inputs
and remove vehicle, glider, engine and auxiliary battery retirement. Direct
glider factory emissions are outside the refined-metal recipe. Each workbook
records the actual suppliers by scenario and year. Rebuild with
`python dev/stem_construction_metals/build_gasoline_hybrid.py large`, or
pass `mini`, `small` or `medium` for those vehicles. Each workbook and ledger is
under its `results/stem_construction_metals/gasoline_hybrid_<size>/` folder.

The below-60 kW, 60–100 kW, 100–140 kW and above-140 kW conventional
diesel hybrids use the pinned CLIC Mini, Small, Medium and Large EURO-6d
inventories, rated at 56.618, 79.630, 130.509 and 148.342 kW.
The source uses a shared combustion equipment recipe for both fuels
without a separate diesel aftertreatment inventory. Rebuild with
`python dev/stem_construction_metals/build_conventional_hybrid.py diesel large`,
or pass `mini`, `small` or `medium` for those vehicles. Each workbook and ledger is under
its `results/stem_construction_metals/diesel_hybrid_<size>/` folder.

The above-140 kW gasoline mild hybrid uses the Large gasoline car inventory
and the Audi A7 55 TFSI 48 V electrical system as a component reference.
The first-build recipe subtracts the conventional alternator and keeps the
12 V battery and starter. It adds one 8.92 kg mild-hybrid pack, a 10 kg
starter-generator and inverter proxy, the 2.5 kg DC converter and estimated
48 V cable. Rebuild with
`python dev/stem_construction_metals/build_gasoline_mild_hybrid_large.py`.
The workbook and ledger are under
`results/stem_construction_metals/gasoline_mild_hybrid_large/`.

The below-60 kW gasoline mild hybrid uses the Mini gasoline car and the
51.5 kW Fiat Panda Hybrid's 12 V system. It replaces the conventional
alternator and keeps the lead-acid battery and separate starter. The
first-build recipe includes a 2.64 kg estimated 11 Ah lithium-ion pack,
a 9 kg starter-generator with integrated electronics and estimated wiring.
Assist magnet and tensioner changes remain unquantified. Rebuild with
`python dev/stem_construction_metals/build_gasoline_mild_hybrid_mini.py`.
The workbook and ledger are under
`results/stem_construction_metals/gasoline_mild_hybrid_mini/`.

The 60–100 kW gasoline mild hybrid uses the Small gasoline car and the 92 kW
Ford Fiesta EcoBoost Hybrid's 48 V system. The first-build recipe replaces
the conventional alternator and adds a 6 kg pack, a 10 kg starter-generator
with inverter, a separate 2.5 kg converter and estimated wiring. Component
masses and materials use comparable hardware. Rebuild with
`python dev/stem_construction_metals/build_gasoline_mild_hybrid_small.py`.
The workbook and ledger are under
`results/stem_construction_metals/gasoline_mild_hybrid_small/`.

The 100–140 kW gasoline mild hybrid uses the Medium gasoline car and the
114 kW Fiesta variant. The variants share the 48 V electrical recipe.
The alternator deduction uses the Medium car's original engine amount.
Rebuild with `python dev/stem_construction_metals/build_gasoline_mild_hybrid_small.py --size medium`.
The workbook and ledger are under
`results/stem_construction_metals/gasoline_mild_hybrid_medium/`.

The 60–100 kW diesel mild hybrid uses the Medium diesel car and the 85 kW
Kia Sportage 1.6 CRDi's 48 V system. It deducts the conventional alternator
and adds an estimated 7.33 kg battery for 0.44 kWh, a 10 kg starter-generator
with inverter, a 2.5 kg converter and estimated wiring. It retains the base
12 V battery and cold-start motor as proxies for the downsized parts.
Rebuild with `python dev/stem_construction_metals/build_diesel_mild_hybrid_small.py`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_mild_hybrid_small/`.

The 100–140 kW diesel mild hybrid uses the Medium diesel car and the 110 kW
Ford Kuga 2.0 EcoBlue Hybrid's 48 V system. Its 10 Ah pack is estimated at
7.5 kg using an 8 Ah Bosch pack. The recipe uses the same starter-generator,
converter and rear wiring proxies as the 60–100 kW diesel mild hybrid.
Rebuild with `python dev/stem_construction_metals/build_diesel_mild_hybrid_small.py --size medium`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_mild_hybrid_medium/`.

The above-140 kW diesel mild hybrid uses the Medium diesel car as a body
and engine proxy and the 210 kW Audi A7 50 TDI as the electrical reference.
The gasoline and diesel A7 V6 variants share a 48 V architecture, so the
diesel mapping reuses the gasoline A7's electrical recipe and applies
the alternator deduction to the Medium diesel engine inventory.
Rebuild with `python dev/stem_construction_metals/build_gasoline_mild_hybrid_large.py --fuel diesel`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_mild_hybrid_large/`.

The below-60 kW diesel mild hybrid uses the CLIC Mini diesel body and engine
and the 50 kW Citroën C3 e-HDi 70 micro-hybrid system. It replaces the
conventional alternator and the CLIC reference's full-hybrid equipment with
a 9 kg reversible starter-alternator, 0.52 kg supercapacitor cells, booster
electronics and wiring. It retains the 12 V battery and separate starter.
Rebuild with `python dev/stem_construction_metals/build_diesel_mild_hybrid_mini.py`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_mild_hybrid_mini/`.

The Maxi diesel-hybrid urban bus uses CLIC's 13 m single-deck EURO-VI
vehicle, version 1.0.1. Count one first build per STEM vehicle addition.
The recipe preserves the archived manufacturing exchanges, including the
7 kWh battery, motor, inverter and high-voltage distribution unit. It
removes maintenance, vehicle retirement and retirement within the battery mix.
Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_bus_maxi/`.

The Midi diesel-hybrid urban bus uses CLIC's 9 m EURO-VI midibus, version
1.0.1, with a 4.12 kWh battery. It uses the same first-build boundary as
the Maxi bus. Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size midi`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_bus_midi/`.

The Mini diesel-hybrid urban bus uses the same 9 m first-build recipe at
one vehicle per STEM addition. The 9 m proxy may overestimate materials
for smaller Mini vehicles. Both rows refer to the same supplier recipe.

The Mega diesel-hybrid urban bus uses CLIC's 18 m articulated EURO-VI bus,
version 1.0.1, with an 8.3 kWh battery. It uses the same first-build boundary
as the Midi and Maxi buses. Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size mega`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_bus_mega/`.

The Maxi diesel-hybrid coach uses CLIC's 13 m single-deck EURO-VI coach,
version 1.0.1, with a 9.4 kWh battery. Its first-build recipe preserves
manufacturing and excludes maintenance and retirement of the coach and battery.
Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size coach-maxi`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_coach_maxi/`.

The Mega diesel-hybrid coach uses CLIC's 13 m double-deck EURO-VI coach,
version 1.0.1, as the higher-capacity proxy. The first-build recipe
retains the 10.6 kWh battery and follows the Maxi coach boundary. Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size coach-mega`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_coach_mega/`.

The Midi diesel-hybrid coach scales the 13 m single-deck coach's frame and
lightweighting by the ratio of the TEMSA MD9's 9.48 m length to the source
length. The net frame mass reduction reduces the assembly amount. The
drivetrain and 9.4 kWh battery use the Maxi coach quantities as proxies.
Rebuild with `python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size coach-midi`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_coach_midi/`.

The Mini diesel-hybrid coach uses the same structural scaling method with
the 8.475 m Otokar Navigo T 8 as the length reference. The first-build
drivetrain and 9.4 kWh battery use the Maxi coach quantities as proxies.
Rebuild with `python dev/stem_construction_metals/build_diesel_hybrid_bus_maxi.py --size coach-mini`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_coach_mini/`.

The 3.5 t diesel-hybrid light-duty lorry uses CLIC version 1.0.1. Its
first-build recipe excludes maintenance and lorry and traction battery
retirement. It retains the archived NMC622 manufacturing proxy and
divides the lifetime lead-acid purchase by the source model's starter
battery count to keep one first-fit starter. Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_lorry.py`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_lorry_light/`.

The 26 t diesel-hybrid heavy-duty lorry uses CLIC version 1.0.1 and the
same first-build boundary. Divide the source's lifetime starter battery
purchase by 1.589041 and its lifetime traction battery purchase by
1.10925994 to retain the first-fit batteries. One lorry uses 76.496 kg of
lead-acid starter battery and 63.537 kg of the NMC622 traction-battery
manufacturing proxy. Rebuild with
`python dev/stem_construction_metals/build_diesel_hybrid_lorry.py --size heavy`.
The workbook and ledger are under
`results/stem_construction_metals/diesel_hybrid_lorry_heavy/`.

## End of life

Run `audit_end_of_life.py` for source screening,
`schedule_end_of_life.py` for the reviewed mappings in
`end_of_life_mapping.yaml`, and `verify_retirement_schedule.py` to reconcile
the coverage, cohort quantities, construction deductions and retirement
schedule. The verifier checks the linked treatment amounts against the
Brightway exchanges and archived CLIC snapshots, and reconciles operating
deductions to the scheduled treatment quantities. It runs
`audit_recycling_credits.py` to check the
treatment providers and linked waste routes for substitution and avoided
production. This audit can also run on its own. End-of-life
scoring includes collection, treatment and associated emissions. Recovered
metal, recovered energy and avoided virgin production earn zero credit.
The audit resolves the actual Brightway activity or biosphere flow for
every recipe provider and checks its exported metadata, reference
production and database edition. Each scheduled line must match a verified
recipe. Physical scrap providers must lead to empty cut-off activities.
Treatment demand signs are checked against reference production. Physical
handoffs, direct emissions and recovered products from separately normalized
scrap processes carry zero technosphere demand. Direct emissions retain
their physical amounts for biosphere accounting. All write to
`results/stem_construction_metals/end_of_life/`.

`end_of_life_scrap_processing.yaml` identifies treatment processes whose
burdens are attached to previously scheduled scrap handoffs. The rule uses
the original physical amount and dates. The reference product of the
recycling process carries no scoring demand.

- `retirement_coverage.csv` gives the status for all 232 detailed rows.
  A partial recipe covers only the equipment and services listed in its
  scope. The verifier checks the coverage against the detailed STEM source
  variables, reconciles the annual additions to each source period and
  checks every recipe and installation cohort. It writes
  `retirement_coverage_summary.csv` with the construction review note,
  lifetime provenance, cohort counts for each SPS baseline, opening-stock
  exclusions, first and last retirement years, treatment locations and
  separate counts for treatment, direct emission and physical handoff
  lines. Use the `equipment` column to find the corresponding per-bundle
  amounts and suppliers in `retirement_recipes.csv`.
- `retirement_cohorts.csv` keeps each positive new-build addition once for
  2025–2050, with the construction bundle conversion and retirement year.
  `opening_stock_exclusions.csv` records the identified opening stock.
  The verifier compares first-projection additions with the installed
  stock in the previous and first projection years. It reports exact
  matches to an unchanged stock for review and independently tests the
  configured exclusions against the full STEM input. The four 2025 nuclear
  entries meet this check and represent the existing reactor fleet.
  The retirement year is the installation year plus the documented whole-year lifetime
  plus one. Later retirement years are retained. Each cohort uses the
  equipment design in its scenario's most recent available model year.
  A verified first-fit component life can set the treatment date
  independently of the asset. For the 125 kW SOFC, use two whole stack
  waste charges at installation year plus 7 and plus 11. The plant uses
  the same ten-year service life as the auxiliary equipment.
- For assets linked to it in the coverage file, use
  `construction_demands.csv` as the per-bundle technosphere demand
  vector. Sum the signed rows by database and code. The
  `remove_embedded_retirement` rows cancel the reviewed services in the
  original activity's supply chain. For assets linked to
  `construction_biosphere_adjustments.csv`, apply that table's signed
  quantities per bundle to the resulting construction inventory by
  biosphere database and code. These adjustments remove direct emissions
  that belong to retirement. Both corrections work without editing the
  source database.
  Custom first-build recipes with retirement already removed are carried
  through without a second deduction.
- The 400 MWe combined-cycle, 10 MWe open-cycle and 100 MWe gas CHP
  construction references use Swiss waste treatment for the modeled
  polyethylene and, where present, stone wool and ceramic tile. Use a
  separated polyethylene incineration scenario with the Swiss polyethylene
  market's road and rail collection quantities. Ecoinvent's Swiss market
  for nonreinforced concrete includes 0.0437 MJ/kg of on-site demolition
  diesel in each treatment option. The 10 and 100 MWe recipes add 0.0217
  MJ/kg to reach the FOEN screening rate of 0.0654 MJ/kg. The 400 MWe
  reference already bundles dismantling energy in the construction
  inventory. Cancel the concrete market's equivalent diesel there and
  book it once through the market at retirement. The source does not
  specify the remaining fuel split. The CCS rows follow the applicable
  base plant. Capture equipment, mechanical dismantling and site
  remediation still need inventories.
  [PSI gas plant construction inventory](https://www.psi.ch/sites/default/files/import/ta/PublicationTab/Bauer_2008.pdf#page=32) ·
  [FOEN demolition inventory, Table 27](https://www.bafu.admin.ch/dam/de/sd-web/AZteNSLIvKfD/harmonisierte-oekobilanzen-der-entsorgung-von-baustoffen.pdf) ·
  [FOEN construction waste guidance](https://www.bafu.admin.ch/dam/bafu/de/dokumente/abfall/uv-umwelt-vollzug/entsorgungstabelle-bauabfaelle.pdf.download.pdf/de_BAFU_UV-1826_VVEA_Modul_Bauabfaelle_Anhang_3_bf.pdf#page=5)
- The gas power references use Swiss bulk-iron freight and sorting for
  stainless equipment steel where present. Use only the market's freight
  coefficients for separated reinforcing steel, aluminium and copper.
  The 400 MWe inventory separately lists 6,300 kg nickel, 976 kg chromium
  and 720 kg cobalt. Schedule those 7,996 kg of alloying-metal input
  equivalents for specialist handoff and use the same freight proxy for
  them. Their carrier alloy mass and actual processing remain open. This
  handling occurs after removal and carries zero recovery credit.
  [PSI gas plant construction inventory, Table 3.16](https://www.psi.ch/sites/default/files/import/ta/PublicationTab/Bauer_2008.pdf#page=32) ·
  [FOEN metal collection and sorting](https://www.bafu.admin.ch/en/metals) ·
  [Gas turbine alloy scrap segregation](https://www.tms.org/superalloys/10.7449/Superalloys/2016/Superalloys_2016_591_599.pdf#page=1)
- The 187.25 MW H₂ reformer uses the 20-year operating life in its
  NREL construction source. The integrated capture variant uses the
  IEAGHG Case 1A 25-year economic design period as a service-life proxy.
  Both include 40 tonnes of cast iron at scrap handoff and supplement the
  concrete market's demolition diesel to the FOEN screening rate, using the
  first-build 2,400 kg/m³ density. In the capture variant, use the
  whole-cable separation process for the
  separately inventoried cable and Swiss incineration for the separate
  compressor plastics. The retirement-only media ledger uses industrial
  charge analogues scaled to the selected 1.5 million Nm³/day H₂ design.
  The primary nickel catalyst and both shift stages use the five-year
  interval in Spath and Mann. The zinc guard and hydrogen PSA media use
  two- and ten-year proxies. Count collection of each separate spent charge
  and the published processing inputs for the primary and both shift
  catalysts. Use one whole final charge even where the last charge has not
  completed its replacement interval. The dry zinc guard uses the partial
  processing inventory below.
  [NREL reformer inventory](https://www.energy.gov/sites/prod/files/2014/03/f12/27637.pdf) ·
  [Industrial reformer catalyst volumes](https://patents.google.com/patent/BR102018013483B1/en) ·
  [National Research Council Canada SMR inventory](https://publications.gc.ca/collections/collection_2022/cnrc-nrc/NR16-399-2022-eng.pdf#page=47) ·
  [EIGA SMR waste management](https://www.eiga.eu/uploads/documents/DOC155.pdf#page=34) ·
  [Swiss Federal Office for the Environment on landfill acceptance](https://www.bafu.admin.ch/en/landfills)
- Split each hydrogen purification bed charge into 49.25% activated
  carbon and 50.75% zeolite by dry mass. This is a design proxy from the
  Air Products pilot's 60:40 volume split and bulk densities of 440 and
  680 kg/m³. Use the existing ten-year screening interval and move the
  whole last charge at asset retirement. Count the gross burdens of
  carbon reactivation using the European hard-coal inventory with Swiss
  collection. The Wimmis operator documents reactivation of carbon from
  gas purification. Use the Swiss waste-zeolite market for the mineral
  fraction, including its collection and landfill, conditional on waste
  acceptance. The actual bed composition, additional off-gas or residue
  treatment, and operator acceptance remain open. The CO₂ capture dryer
  beds are separate. Recovered carbon earns zero credit.
  [Air Products pilot, Example 2](https://patents.google.com/patent/US7404846B2/en) ·
  [Carbon bulk density, Table 1](https://www.mdpi.com/1996-1073/13/3/682#t1-energies-13-00682) ·
  [5A zeolite bulk density](https://www.jalonzeolite.com/wp-content/uploads/2020/05/SP-MS-5A.pdf) ·
  [Wimmis reactivation service](https://www.sarpi.veolia.com/sites/g/files/dvc2626/files/document/2020/09/EN_Brochure_Activated%20Carbon_BATREC_May20..pdf)
- For the iron–chromium high-temperature shift catalyst, use 0.24 kg of
  sodium hydroxide per kg of dry catalyst from the Bureau of Mines roast
  trials. Its plant design gives partial utility inputs of 0.746 kWh of
  electricity, 5.27 kg of process water and 10.24 MJ of industrial heat
  per kg. The utility inputs come from reported annual costs and design
  throughput. The subsequent reagent charges and chromium-bearing residue
  disposal still need inventories. For the copper–zinc low-temperature
  shift catalyst, use the two-stage laboratory recipe for the same catalyst
  type. The single-pass inputs per kg of dry catalyst are 2.00 kg of pure
  sodium hydroxide equivalent, 1.39 kg of sulfuric acid and 15.06 kg of
  separate water. The acid input depends on an estimated dry residue mass
  from the first leach. Industrial chemical recirculation, peroxide, heat,
  leachate and residue disposal remain unquantified. No credit is assigned
  to recovered metals or other products.
  [Bureau of Mines high-temperature shift study](https://stacks.cdc.gov/view/cdc/10354/cdc_10354_DS1.pdf) ·
  [Małecki and Gargul low-temperature shift study](https://doi.org/10.3390/met8030177)
- The SMR capture package uses a four-year replacement interval for its two
  CO₂ dryer beds and one final withdrawal of the aqueous MDEA solution.
  The Swiss mineral-disposal scenario assumes the spent sieve meets the
  acceptance criteria. The MDEA volume scales the documented Quest charge
  to the Case 1A capture duty. Count domestic freight and a pilot-based
  electrodialysis pass with 5.89 kWh/m³ and about 2.44 g of sodium sulfate
  per m³ of wet feed. The sulfate amount comes from the reported chemical
  cost and salt removal rate. The pilot uses spent MDEA from gas
  desulfurization. Acid wash, membrane use and brine disposal still need
  inventories. The operating Selexol degradation waste stays in the
  linked capture process. Run `build_smr_retirement_ledger.py`
  before rebuilding the schedule and `verify_smr_media_retirement.py` to
  reconcile both SMR variants across the scenario databases. The treatment
  inventories assign zero recycling credit.
  [IEAGHG Case 1A](https://ieaghg.org/publications/techno-economic-evaluation-of-smr-based-standalone-merchant-hydrogen-plant-with-ccs/) ·
  [CO₂ dryer replacement period](https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/1057604/KKD_CO2_Compression_and_Dehydration_Unit_Report.pdf#page=50) ·
  [Quest circulating solvent volume](https://open.alberta.ca/dataset/00bafb16-6e20-407b-9752-77acec295ff7/resource/c9d793d5-2381-4508-be37-6af329828c68/download/quest-2017-annual-summary-report.pdf#page=22) ·
  [Chen et al. pilot electrodialysis, Table 4](https://www.deswater.com/DWT_articles/vol_196_papers/196_2020_48.pdf#page=9)
- The PtL diesel reference uses one mixed-bed charge of RWGS catalyst and
  zeolite every four years. The gasoline reference uses a separate methanol
  catalyst on four-year intervals and a ZSM-5 charge every year. Apply the
  dry first-charge quantities from the allocated construction ledgers to
  each removal, including the final charges at year 20. Count road and rail
  collection once per stream using the Swiss hazardous-waste freight proxy.
  Keep the RWGS mixture together for specialist handling. The gasoline
  methanol catalyst has a separate one-pass laboratory acid-leach proxy for
  its first processing step, with 4.682 kg pure acid and 20.291 kg deionised
  water per kg of catalyst. Reagent recirculation, process energy, leachate
  treatment, downstream recovery and final treatment of the RWGS bed and
  ZSM-5 remain open. All recovered products earn zero credit. Run
  `verify_ptl_media_retirement.py` to check the first-build quantities,
  freight coefficients and the full sequence of scheduled removals.
  [Van der Giesen et al., RWGS supporting inventory](https://ndownloader.figshare.com/files/3918448#page=7) ·
  [NREL catalyst replacement, Table 22](https://task33.ieabioenergy.com/wp-content/uploads/sites/33/2022/06/Biomass_to_gasoline.pdf#page=43) ·
  [Methanol catalyst leach study](https://doi.org/10.1016/j.mineng.2026.110224)
- The poplar Fischer–Tropsch design has four separately scheduled media
  charges. The two zinc oxide guard beds use a two-year interval. The nickel
  reformer catalyst, cobalt synthesis catalyst and nickel–molybdenum
  hydrocracker catalyst use three-year intervals. Include all four final
  charges at plant retirement. Use the approved dry first fills with their
  respective diesel allocation factors. Count Swiss road and rail collection
  and the documented initial leach reagents for the reformer and synthesis
  catalysts. The hydrocracker uses the Argonne bioprocessing adaptation for
  treatment power, heat and soda ash. Use the dry zinc guard treatment
  below. Complete processing and downstream residues still need inventories.
  [NETL gasification handbook](https://netl.doe.gov/sites/default/files/2026-02/Gasification%20Handbook.pdf#page=99) ·
  [REDIFUEL reformer study](https://redifuel.eu/wp-content/uploads/2020/04/REDIFUEL_D5.4_Comparison-of-BtL-drop-in-biof-with-transport-fuels_FINAL.pdf#page=13) ·
  [Nikiski catalyst demonstration](https://doi.org/10.1595/205651321X16143384043486) ·
  [Argonne catalyst inventory](https://publications.anl.gov/anlpubs/2015/10/121493.pdf#page=18)
- At each scheduled discharge of the dry zinc guard in either SMR route,
  poplar Fischer–Tropsch or GAYA, count 0.205 kg of calcium carbonate
  and 2.53 kWh of cell electricity per kg of sorbent. The study treats
  a spent natural-gas zinc guard. Use it as an analogue for the two dry
  biomass syngas guards. Drying and grinding, chlorination heat and
  reagents, electrolyte makeup, off-gas control and residues still need
  inventories. Report the dry handoff and treatment inputs with zero
  credit for recovered zinc or chlorine. The hydrothermal guard needs a
  route verified against its spent-media composition.
  [De Micco et al., Figure 3 and Tables 3–4](https://doi.org/10.9734/IRJPAC/2017/35288)
- The poplar gasifier barrel refractory follows a ten-year engineering
  proxy. Use the Swiss mineral-disposal branch and its upstream collection
  freight as a scenario conditional on acceptance. The GAYA gasifier liner
  follows the same ten-year proxy and the separate char combustor liner is
  recorded at plant retirement. GAYA's waste-derived feed makes separate
  characterization necessary before assigning a final liner treatment.
  [DOE non-slagging gasifier assessment](https://www.energy.gov/sites/default/files/2014/08/f18/EA-1616-S1-FEA-2014.pdf#page=24) ·
  [Swiss VeVA waste code directory](https://www.veva-online.admin.ch/veva/selectionImpl/showWasteCodeTreeOriginEU.cmd?expanded=1611)
- Model the GAYA syngas zinc guard and nickel catalyst with two-year
  screening intervals and a full final charge. Use the permit's nominal
  nickel-oxide and support composition for the initial dry catalyst and
  count the first alkaline leach and collection. Use the separate installed
  granular carbon bed for the final-retirement reactivation proxy. Count the
  verified European process inputs, ash disposal and direct emissions per
  kg of carbon feed. Replace the global feed freight with Swiss collection.
  Pollutant loading, carbon renewals and final zinc guard residues remain
  open. The permit's flue-gas powdered carbon belongs to operation.
  [GAYA permit](https://www.rhone.gouv.fr/contenu/telechargement/61443/416588/file/Plateforme%20GAYA_Projets%20nouveaux%20intrants_DAEU_Dossier%20consultation%20publique.pdf) ·
  [FOEN spent activated carbon recovery entries](https://www.bafu.admin.ch/dam/de/sd-web/M8imjlm5Aopc/OECD-TBM%20pre-consented%20recovery%20facilities%20SWITZERLAND%20and%20LIECHTENSTEIN%2030.03.2026.pdf)
- The HydroPilot retirement adds Swiss whole-cable, controls and wool
  treatment. Keep the Ru catalyst and ZnO guard as separate dry handoffs
  with Swiss collection. The catalyst handoff includes the supported Ru
  recorded in the first-build direct-metal ledger. Its replacement dates,
  contamination and specialist treatment destination remain unresolved.
  Verify all three designs with `verify_gasifier_retirement.py`.
  [PSI HydroPilot description](https://www.psi.ch/en/cpe/hydropilot)
- The Falkenhagen methanation extension uses a two-year screening interval
  for the separate nickel polishing pellets. Include one full final charge,
  Swiss collection and the documented initial caustic leach. Keep the
  honeycomb washcoat separate from its carrier steel and record the coating
  handoff at plant retirement. Earlier recoating, separation and the
  complete treatment routes remain open. The two fuel designs assign zero
  recycling credit. Run `verify_fuel_catalyst_retirement.py` to compare the
  scheduled mass and treatment demands against their construction ledgers.
  [Falkenhagen honeycomb design](https://pmc.ncbi.nlm.nih.gov/articles/PMC6743715/) ·
  [Nickel methanation design proxy](https://pmc.ncbi.nlm.nih.gov/articles/PMC8978205/) ·
  [Spent methanation catalyst leach](https://doi.org/10.1016/j.jclepro.2019.118731)
- Record the installed bulk metals in these six gas plant and reformer
  designs and the industrial coal furnace as physical scrap feed at cut-off.
  Track the named steel, aluminium and copper amounts without scoring
  incineration or estimating recovered output. Site-specific metal
  separation and handling remain open. Recheck concrete fuel and scrap
  quantities with `verify_stationary_concrete_and_metals.py`.
  [Swiss metal waste guidance](https://www.bafu.admin.ch/en/material-recovery-recycling)
- Seven active power-sector CCS rows use base-plant construction
  proxies. The hydrogen CCS row includes on-site capture and compression
  through the 11 MPa export point. The linked CLIC combined-cycle capture
  process already treats spent solvent per kg captured. A separate final
  solvent treatment needs the residual charge and a reconciliation with this
  operating treatment. STEM's domestic sequestration,
  utilisation and export rows report annual CO₂ throughput in Mt/year.
  To schedule retirement of shared transport and storage assets,
  associate those flows with a network layout, equipment capacities,
  commissioning and closure dates, and a rule for allocating jointly
  used assets across emitters. Schedule shared pipeline and well closure
  using their own service lives.
  [CLIC combined-cycle capture pathway](https://clic.psi.ch/datasets/electricity-production-at-natural-gas-fired-combined-cycle-power-plant-post-pipeline-200km-storage-1000m/versions/1.0.0/) ·
  [CLIC candidate for a 50 km pipeline and geological storage](https://clic.psi.ch/datasets/curated-20261109-storage-3-12/versions/1.0.0/)
- The four fuel-cell passenger car designs use the installed dry 700 bar
  tank mass. The original electronics-plastic treatment is canceled in
  construction and replaced with the original freight, physical steel and
  aluminium handoffs, treatment of the separated HDPE liner and PU foam,
  and a milling electricity proxy of 2.03 MJ/kg of composite. The
  first-fit tank is scheduled in installation year plus 16. Track body,
  drivetrain and battery at the car's existing retirement date. The
  tank removal and separation work, processed composite fate and any
  subsequent tanks remain open.
  [CLIC dry tank inventory](https://clic.psi.ch/datasets/fuel-tank-compressed-hydrogen-gas-700bar-with-hdpe-liner/versions/1.0.1/) ·
  [Toyota 15-year tank service life](https://assets.sipb.toyota.com/publications/en/omms-s/T-MMS-25Mirai/pdf/T-MMS-25Mirai.pdf#page=35) ·
  [Composite milling electricity](https://doi.org/10.1016/j.jclepro.2014.06.023) ·
  [German Environment Agency tests of composite waste](https://www.umweltbundesamt.de/publikationen/moeglichkeiten-grenzen-der-entsorgung)
- The passenger fuel-cell cars now use the CLIC drivetrain waste route
  for the traction motor, converter, inverter and power distribution
  unit only. The source's grouped waste line also included the stack
  and fuel-cell auxiliaries. Their separate routes include stack
  disassembly and the BEST4Hy catalyst treatment inputs, steel and
  copper handoffs, and auxiliary metals and polymers. The archive's
  200,000 km and moving-cycle speed of 53.48 km/h imply about 3,740
  operating hours before vehicle retirement. This schedules one
  first-fit stack under the archive's 4,000-hour life assumption. The
  archived carculator waste estimate uses 0.447 kg/kWe for the stack.
  The separate treatment uses the linked CLIC stack's dry material inputs,
  totaling 0.720 kg/kWe before treatment.
  Spent chemical solutions and remaining membrane treatment need
  separate inventories.
  [CLIC passenger fuel-cell car](https://clic.psi.ch/datasets/passenger-car-fuel-cell-electric-large/versions/1.0.1/) ·
  [BEST4Hy treatment inventory, Table 2](https://best4hy-project.eu/wp-content/uploads/2023/09/BEST4Hy_D5.1-Environmental-profile-of-EoL-tech.pdf#page=17)
- For the BEST4Hy catalyst routes, schedule collection freight for both
  reported process outputs per 14.79 g catalyst-coated membrane. Table 2
  lists 120.01 g filtrate and 224.17 g filtration residue. The residue
  quantity is a wet-mass proxy because it exceeds the dry input mass.
  Figure 7 implies about 131 g filtrate on the same basis. Use the 120.01 g
  in the inventory table for consistency with the other treatment
  quantities. Apply the Swiss hazardous-waste market's freight factors. The
  chemistry, acid neutralisation demand and downstream treatment remain
  open. For CLIC stacks, separately treat silicone and PET from
  disassembly. The HTWOL and DEMCOPEM glass-wool seals keep their own route.
  [BEST4Hy treatment inventory, Table 2](https://best4hy-project.eu/wp-content/uploads/2023/09/BEST4Hy_D5.1-Environmental-profile-of-EoL-tech.pdf#page=17) ·
  [FOEN chemical waste classification and treatment](https://www.bafu.admin.ch/de/klassierung-von-abfaellen-aus-der-chemischen-oberflaechenbearbeitung-von-metallen)
- The fuel-cell urban bus, coach and both lorry designs use the linked
  CLIC dry cylinder counts and subtract the source's 5% fabrication loss
  from the purchased materials before calculating retirement. Replace
  generic composite incineration with the same specialist milling-energy
  proxy as the passenger-car tanks. Model collection and the separated
  liner, metals, protective plastics and lorry glass. Count the common
  mounting and control hardware once per vehicle, including the bus
  electronics module or the lorry populated board. The vehicle retires
  before the source vessel design life, so the first-fit vessels retire
  with the chassis. Removal and sorting energy, composite residue fate
  and small brass fractions remain open.
  [CLIC bus cylinder](https://clic.psi.ch/datasets/hydrogen-fuel-tank-production-bus-type-4-cylinder-350-bar/versions/1.0.0/) ·
  [CLIC lorry cylinder](https://clic.psi.ch/datasets/hydrogen-fuel-tank-production-truck-cylinder-350-bar/versions/1.0.0/) ·
  [CLIC bus mounts](https://clic.psi.ch/datasets/hydrogen-fuel-tank-mounting-and-control-system-production-bus/versions/1.0.0/) ·
  [CLIC lorry controls](https://clic.psi.ch/datasets/hydrogen-fuel-tank-control-system-production-truck-350-bar/)
- For PV inverters, separate the equipment polymers listed in rows 20,
  25, 26, 28 and 30 of the IEA PVPS workbook from the linked mixed
  polyethylene treatment in row 99. One 10 kW inverter contributes
  2.032 kg and one 100 kW inverter contributes 5.638 kg. The first set
  retires at 15 years and the second at plant retirement. Keep the
  remaining linked mass with packaging and unallocated material. Keep
  board-associated plastics in the existing board treatment boundary.
  [IEA PVPS inverter inventory, §2.2.2 and workbook X-inverter](https://iea-pvps.org/key-topics/t12-lci-pv-systems-2026/)
- The Swiss 30 kW log furnace has 4.5 kg of purchased stone wool.
  Its source repeats the 457 kg steel input in the wool disposal row.
  Cancel that disposal amount and route 3 kg at furnace retirement
  and 1.5 kg at the modeled 80-year chimney date. Of the 352 kg
  documented concrete disposal, 70 kg belongs to the furnace and the
  remaining 282 kg follows the chimney timing as a source-equivalent
  proxy. Transfer the linked thermal-store polyurethane and distribution
  polyethylene at furnace retirement. Record the installed metals as
  scrap handoffs and retain the 0.6 kg processing-oil treatment in
  construction.
  [Bauer (2007), Tables 7.2–7.4 and 7.7](https://de.scribd.com/document/1070781841/2007-Wood-Energy-Bauer)
- The coal stove's European producer links 486 kg of waste concrete.
  The rest-of-world producer links zero. Both buy 0.0725 m³ of normal
  concrete. Cancel the linked disposal and schedule about 170.4 kg of
  concrete at installation year plus 81, using the documented chimney life
  as a timing proxy for the concrete fraction. Keep linked mineral-wool
  disposal at stove retirement. Add Swiss handling of 155.3 kg of named
  cast iron and low-alloy steel at installation year plus 31. The stove and
  chimney material split, the separately listed 138 kg of reinforcement
  and dismantling work remain unresolved.
  [Coal stove equipment documentation](https://ecoquery.ecoinvent.org/3.11/undefined/dataset/106122) ·
  [FOEN waste metals guidance](https://www.bafu.admin.ch/en/metals)
- The waste-to-energy and stand-alone waste-boiler recipes share the
  Swiss 100,000 tonne/year reference plant. At its 40-year retirement,
  transfer the linked civil demolition waste. Use the source’s
  2,800 tonnes of separated steel for Swiss freight and sorting and a
  physical cut-off handoff. Retired steel and energy earn zero credit.
  The 41,200 tonnes of reinforced concrete already include 1,236
  tonnes of rebar. Move one demolition year of construction-site
  occupation (3,000 m²·year) out of the bundled 15,000 m²·year.
  The 12,000 m²·year for construction stay in the construction
  inventory. The steel amount is a source-equivalent total without
  an earlier maintenance split. Turbines, generators and capture
  equipment still need separate construction and retirement inventories.
  [Doka (2003), §3.3.9 and Table 3.14](https://www.doka.ch/13_II_WasteIncineration.pdf#page=55)
- The 125 kW gas SOFC uses 702.45 kg of ceramic waste and 9.7625 kg
  of nickel-bearing material per spent stack from the original tubular
  design. Transfer the original stack treatment once out of first build
  and add a whole replacement stack at plant retirement. The projected
  design databases keep the original 7.68 kg nickel-input equivalent and
  change the lanthanum oxide input. Use the historical ceramic waste as a
  proxy until the revised stack's material output is known. At plant
  retirement also transfer foundation demolition, sanitary wool and
  the 50 fitted inverters' linked boards. Collect the annual 1.25 kg zinc
  desulphuriser proxy at each change and the final charge at retirement.
  Factory wastewater and unresolved packaging, plastics and foundation
  wood stay with construction. Updated stack waste, the catalyst's final
  treatment and replacement manufacture remain open.
  [Primas (2007), §§3.7–3.9 and Tables 3.10–3.13](https://www.scribd.com/document/1070781192/2007-LCI-New-CHP-Systems-Primas)
- The 2 MW Vestas wind inventory lists 23,657.7 kg of blade prepreg inputs
  and corresponding waste across its glass-fibre and epoxy rows. The
  exchange notes specify 21,507 kg installed at 60% glass fibre and 40%
  epoxy. The quantities contain a 10% addition for manufacturing offcuts.
  Keep 2,150.7 kg of offcuts in construction and route the installed 21,507 kg
  to cement-kiln co-processing in Switzerland. Model 200 km of road freight,
  0.17 MJ/kg of downstream shredding electricity and direct fossil CO₂
  from complete oxidation of the 40% epoxy matrix, using C21H24O4 as a resin
  proxy. Exclude fuel and clinker-feedstock credits. The 144,299 kWh source
  electricity input covers assembly, mounting and removal together. A dated
  split of that input and kiln-specific pollutants remain open.
  [Swiss wind-industry treatment route](https://suisse-eole.ch/fr/blog/les-eoliennes-se-recyclent/) ·
  [Vestas V80 transport assumption, §3.4.9](https://www.vestas.com/content/dam/vestas-com/global/en/sustainability/reports-and-ratings/lcas/LCA_V802MW_version1.pdf.coredownload.inline.pdf#page=33) ·
  [Nagle et al. shredding assumption, §2.2.6](https://pureadmin.qub.ac.uk/ws/files/377722296/A_comparative_life_cycle_assessment.pdf#page=6)
- The gas CHP recipes follow the three complementary construction datasets
  for each size. They transfer linked disposal of the foundation, cabinet,
  electricals and insulation once per plant. The machinery inventory
  includes 1.25 sets of engine, generator and heat-exchanger materials.
  Assign 80% to the first replacement after 80,000 operating hours and the
  remaining 20% to plant retirement as a prorated equivalent. Matching the
  source's 100,000-hour plant life to the 25-year engineering proxy gives
  4,000 hours per year. The retirement events are installation year plus
  21 and plus 26. The standalone motor's 70,000-hour metadata would move
  its date earlier. The mapping follows the multiplier in the parent CHP
  inventory. Frame, enclosure, duct, tank and sanitary metals follow
  the plant lifetime.
  [Heck (2007), Tables 4.30, 4.43 and 4.49](https://de.scribd.com/document/1070777287/2007-Combined-Heat-Power-Generation-Heck) ·
  [Danish Energy Agency, gas-engine technical lifetime](https://ens.dk/media/6377/download#page=82)
- Use the Swiss bulk-iron market for freight and sorting of separated
  equipment and structural steel and cast iron at those same dates. This
  includes the non-board cabinet and electrical steel. Apply only the
  market's freight rates to generator copper, cable copper and tank
  aluminium. The linked foundation steel treatment and board preparation
  stand on their own. The weights follow the linked CHP suppliers.
  Dismantling work, further nonferrous processing and route-specific
  sorting losses remain open.
  [Swiss FOEN metal collection and sorting](https://www.bafu.admin.ch/en/metals)
- The cabinet and other electrical equipment per 160 kWe bundle contain
  42.0 kg of circuit boards using the source's 14% mass share. Route the
  boards to ecoinvent's shredding and separation process and subtract
  their 29.85 kg of polymer from the 138 kg of mixed plastic treatment.
  Keep the other 108.15 kg in mixed plastic treatment at retirement.
  Record 12.0 kg of cable copper and 327.06 kg of non-board ferrous scrap
  as separate handoffs at cut-off. The 1 MWe reference uses
  2.61 equivalents of each electrical subsystem. Board and cable
  composition follow the source's electronics proxies. The treatment
  inventory covers board preparation through the cut-off handoff.
  [Heck (2007), Tables 4.18–4.21](https://de.scribd.com/document/1070777287/2007-Combined-Heat-Power-Generation-Heck) ·
  [Swiss FOEN waste classifications for circuit boards and cables](https://www.bafu.admin.ch/de/klassierung-von-abfaellen-aus-elektrischen-und-elektronischen-geraeten)
- For the selected heat pumps, fuel plants, hydropower machinery,
  stationary fuel cells and LFP equipment, send the explicitly inventoried
  bulk steel, aluminium and copper to scrap cut-off. The treated
  refrigerants, oil, circuit boards and battery-cell residues follow their
  own routes. The quantities are material available for sorting with zero
  recovery credit. Stage-specific handling and actual sorting yields are
  unquantified for many assets.
  [Swiss metal waste guidance](https://www.bafu.admin.ch/en/metals)
- The 160 kW reference includes five 19.1 L catalyst equivalents at
  20,000 operating hours each. The source separates the 46 kg housing
  from the 20 kg metallic substrate before coating. At 4,000 operating
  hours per year the five spent cores reach retirement at ages 5, 10, 15,
  20 and 25, with the schedule's one-year offset applied to each date.
  Both ecoinvent 3.12 construction market producers include fabrication
  wastewater and packaging disposal. The construction recipe bundles all
  five converter purchases. At each event, record a 46 kg stainless-steel
  housing as scrap and include Swiss freight and sorting for it. Send the
  separate 23.8573 kg coated core to specialist treatment.
  Count gross process inputs and emissions using the RER automobile catalyst
  inventory normalized per kilogram of scrap feed. The ceramic slag proxy
  may overstate metallic-core residues. This scenario assumes a new housing
  with each converter as reflected in the five linked purchases. The modeled
  handoff and processing carry zero recovery credit.
  The selected 1 MWe reference explicitly models a plant without a catalyst.
  [Heck (2007), §4.3.4 and Tables 4.9 and 4.49](https://de.scribd.com/document/1070777287/2007-Combined-Heat-Power-Generation-Heck) ·
  [Metal-substrate coating separation process](https://patents.google.com/patent/WO2005098058A1/en) ·
  [BASF treatment of metallic catalyst supports](https://basf-catalystsmetals.com/en/precious-metals/recycling/chemical-catalysts-recycling/) ·
  [ecoinvent automobile catalyst treatment](https://ecoquery.ecoinvent.org/3.12/cutoff/dataset/6884)
- The CHP maintenance module represents a lifetime estimate of parts,
  insulation and packaging as 3,000 kg of reinforcing steel per 160 kWe
  equivalent. It combines scheduled overhauls and routine service. The
  source gives example service intervals and replacement masses for some
  parts, leaving the full waste composition and disposal timing unresolved.
  [Heck (2007), §4.5 and Table 4.32](https://de.scribd.com/document/1070777287/2007-Combined-Heat-Power-Generation-Heck)
- The Swiss 5.5 MWe deep geothermal reference has a 30-year surface life,
  a first well triplet that retires at age 20, and six 5-year downhole pump
  sets. Move the whole 223,132 kg linked pump-and-pipe disposal out of
  construction and divide it among ages 5, 10, 15, 20, 25 and 30. Close
  15,000 m of deep wells at age 20 and another 15,000 m at age 30 using
  the ecoinvent closure proxy for cement and aggregate. The source
  records 2,000 m of exploration drilling separately, with no closure
  timing. Retain casing cement, cuttings, drilling wastewater and
  stimulation at construction. See the closure fuel proxy below. Site
  restoration remains unquantified.
- For the same geothermal reference, transfer the ORC and hall disposal
  from construction. The foundation input is about 13.87 m³ per
  ORC reference unit. Cancel the original 13.87 kg treatment and model
  about 33.28 t per ORC unit using the Swiss 30 MPa concrete density of
  2,400 kg/m³. Schedule the last benzene charge using the source's Swiss
  hazardous solvent incineration proxy. The hall covers its own concrete.
  The hall combines demolition energy with construction and maintenance
  energy, leaving that split unquantified.
  [TA-SWISS, Tables 15, 16, 21 and 22](https://zenodo.org/records/3873645) ·
  [Original ecoinvent hall inventories](https://belglas.com/wp-content/uploads/2019/01/07_buildingproducts.pdf#page=601)
- The biomass CHP and stand-alone furnace recipes move the documented
  furnace oil treatment to retirement. The 1 and 5 MW wood-chip
  furnaces also have 700 and 1,115 kg of linked cast-iron scrap per
  furnace, separate from their waste-steel treatment. The furnace oil
  masses are 7 and 32 kg, respectively. The 300 kW wood-chip, 300 kW
  pellet, and 25 kW pellet references use 3.5, 3.0 and 0.7 kg.
  [Bauer, ecoinvent report 6-IX, §7.4](https://de.scribd.com/document/1070781841/2007-Wood-Energy-Bauer)
- The 200 kWe and 1 MWe wood CHP bundles, including the 1 MWe base
  plant used for CCS, each attach one electrostatic precipitator as
  specified in the construction crosswalk. Transfer the underlying
  regional disposal exchanges for 1,682 kg of equipment per collector,
  including 1,500 kg of steel. The larger district CHP uses the same
  collector proxy as the industrial CHP. Capture, transport and storage
  equipment and the bundled disposal-energy share remain open.
- The 3 kWe Stirling reference has 315 kg ferrous metal, 2.4 kg
  aluminium and 4.5 kg copper at the machine. Its 0.75-unit sanitary
  equipment adds 63.75 kg steel, 9 kg aluminium and 0.375 kg copper.
  Record these amounts at the scrap cut-off handoff at plant retirement.
  The sanitary module also contributes 1.125 kg PVC to the linked Swiss
  final-disposal chain and 0.75 kg of stone wool to the Swiss landfill proxy.
  The factory hall and wastewater stay in the construction inventory.
  The operating maintenance source specifies annual replacements of
  0.525 kg wet burner ceramic and about 3.5 kg metal. Those annual events
  remain outside the first-fit recipe.
  [Primas, ecoinvent report 20, Tables 6.8–6.10](https://www.scribd.com/document/1070781192/2007-LCI-New-CHP-Systems-Primas) ·
  [Swiss FOEN disposal table for mineral insulation](https://www.bafu.admin.ch/dam/de/sd-web/62GCupyeGKi7/entsorgungstabelle-bauabfaelle.pdf#page=5)
- The overnight-charging bus and the two battery-electric lorries
  each use one pack over the baseline vehicle life. The bus and coach
  proxy uses the five-chemistry capacity supply. Its 399 kWh pack
  supplies 2,570.93 kg of used-battery treatment. The 3.5 and 26 t
  lorries use the equivalent 862.15 and 2,613.61 kg NMC622 pack supply
  and direct treatment. Transfer each used-battery exchange out of
  construction and schedule it alongside the separately linked Swiss
  body treatment. The global used-battery market retains its linked
  treatment mix. Use the body lifetime of 14, 12 or 8 years and the
  standard one-year offset.
  [CLIC bus](https://clic.psi.ch/datasets/passenger-bus-battery-electric-overnight-charging-13m-single-deck-urban-bus/) ·
  [CLIC 3.5 t lorry](https://clic.psi.ch/datasets/lorry-production-battery-electric-35-metric-ton/) ·
  [CLIC 26 t lorry](https://clic.psi.ch/datasets/lorry-production-battery-electric-26-metric-ton/)
- The three electric vehicle recipes also record the motor steel,
  aluminium and copper and the gearbox ferrous mass at scrap cut-off.
  The Swiss body treatment excludes bulk metals. The motor bills of
  materials distinguish the finished magnets from the other metals.
  The battery-electric, fuel-cell and mapped diesel-hybrid buses and
  lorries use 0.066 kWh of Swiss medium-voltage electricity per kg of
  traction motor remaining after magnet removal, as a shredding and sorting
  proxy. The linked body treatments handle residues. Record the 0.03735849 kg
  of NdFeB feed per kg of installed CLIC motor as a physical handoff with
  blank Brightway code and scoring demand. Apply 1.08936 kWh/kg of gross
  magnet feed for extraction from a separated rotor and infrared
  demagnetization. Add 0.32398 kWh/kg for cleaning and polishing electricity
  and 0.09901 kg/kg of purchased silicon carbide from the ecoinvent cut-off
  market. Scale the published low-loss, no-milling preparation scenario to
  gross installed magnet mass. Use the MORE pilot ratio of 3 L of deionised
  rinse water per kg of SiC and send the same volume to Swiss municipal
  wastewater treatment. Record the spent abrasive as a physical handoff
  with zero scoring demand. Apply Swiss municipal incinerator operating
  and infrastructure burdens to the dry abrasive mass with zero energy
  credit. Abrasive-specific emissions, ash, wet mass and transport, ethanol
  per kg of magnet, and the polishing rinse remain open. Apply this
  passenger-vehicle route to the heavy-vehicle magnet feed as a screening
  proxy. Future Swiss treatment shares, vehicle and rotor removal,
  downstream magnet processing and other electrical equipment remain open.
  [CLIC motor inventory](https://clic.psi.ch/datasets/traction-powertrain-production-permanent-magnet-motor/) ·
  [Motor treatment study, Section 2.2](https://doi.org/10.3390/wevj17050249) ·
  [Schulze et al., Table S2](https://doi.org/10.1007/s40831-018-0198-9) ·
  [MORE pilot process](https://www.oeko.de/fileadmin/oekodoc/MORE-LCA-Endbericht.pdf#page=44) ·
  [MORE rinse-water rate](https://www.oeko.de/fileadmin/oekodoc/MORE-LCA-Endbericht.pdf#page=119)
- The eight mild-hybrid car inventories schedule the first-fit electrical
  additions at the 17-year vehicle retirement. The 48 V cars use the
  ecoinvent electric passenger-car powertrain dismantling proxy for the
  8.5 kg machine, 1.5 kg inverter and 2.5 kg converter. Their battery and
  added cabling have separate routes. The two 12 V cars use their installed
  8 kg net claw-pole motor ledger for steel, aluminium and copper scrap
  and the powertrain dismantling inventory for facility use. The inverter
  and the Mini diesel's 0.5 kg booster converter use the electric
  powertrain treatment proxy. The Mini diesel also has 0.52 kg of
  supercapacitor cells. Use Swiss hazardous-waste freight, treat the
  electrolyte with Swiss spent-solvent incineration, treat the
  electrolyte-contact solids as industrial hazardous waste and record
  aluminium at scrap cut-off. Use the incremental cable copper and PVC
  quantities from each ledger. Retain fabrication rejects in construction.
  These are first-fit treatment proxies with zero recycling credit.
  Component replacements, cable separation and e-Booster salt-specific
  treatment and emissions remain unquantified.
  [Vehicle dismantling model, Fig. 4](https://doi.org/10.1007/s11367-014-0792-4) ·
  [Supercapacitor material proxy, Table 3](https://doi.org/10.3389/fenrg.2023.1266670) ·
  [Maxwell safety data sheet, §13](https://maxwell.com/wp-content/uploads/2021/08/Maxwell_UC_Safety_Data_Sheet_Rev6_.pdf#page=8)
- The fuel-cell urban bus and coach each use two 176 kg dry hydrogen
  vessels. The light and heavy fuel-cell lorries use one and two 178 kg
  vessels, respectively. Transfer the vessel treatment through the
  exact construction paths. The controls, mounts and manufacturing
  rejects are separate. The directly linked buffer battery quantities
  are about 1,442.47 kg for the bus, 1,424.66 kg for the coach, 312.80 kg
  for the light lorry and 570.48 kg for the heavy lorry. Use vehicle
  retirement for the linked buffer and vessel quantities. The bus
  buffer quantities are manufactured-capacity equivalents and have no
  separate replacement dates. The lorry baseline uses zero buffer
  replacements. The battery process is a generic treatment proxy.
  Vessel fabrication retains 176 or 178 kWh per manufactured vessel.
  The linked disposal processes have no direct electricity exchange.
- The thirteen mapped direct bus and lorry designs use the installed
  CLIC metal quantities in the frame, suspension, transmission, retarder,
  wheels and gearbox. The diesel and CNG designs also include engine,
  exhaust steel and dry tank metals. Net the CLIC glider-lightweighting
  steel and aluminium exchanges into the frame. The amounts represent scrap at
  cut-off with no assumed recovery yield or avoided production. The
  Swiss body processes treat residues separately. Use 0.066 kWh/kg
  of frame mass from the ecoinvent passenger-car glider shredder as a
  proxy for the documented heavy-vehicle metal pretreatment and sorting
  step. Apply that coefficient to the net CLIC frame mass and use Swiss
  medium-voltage electricity. Other component disassembly remains open.
  [CLIC heavy lorry inventory](https://clic.psi.ch/datasets/lorry-production-compressed-gas-26-metric-ton/) ·
  [Scania heavy-vehicle treatment, Figure 4](https://www.scania.com/content/dam/group/sustainability/progress-and-documentation/Scania-Life-Cycle-Assessment-of-long-haulage-trucks-new.pdf#page=16)
- The four CNG cars and two CNG lorries use the same dry 200 bar tank
  inventory. For the cars, cancel the full linked plastic-waste treatment
  whose quantity matches the dry tank mass. Record the 87.5% steel as a
  physical cut-off handoff. For the 12.5% glass–epoxy fraction, use the
  EuCIA European freight and shredding assumptions, Swiss electricity
  and fossil CO₂ from the oxidation of the epoxy resin. Use the molecular
  formula of bisphenol A diglycidyl ether as the resin proxy, as for the
  wind composite. Schedule the first tank at vehicle retirement. The
  cylinder limit in Swiss guidance is 20 years. The model leaves gas
  removal, steel–composite separation, local transport distances and
  other kiln emissions open. Include zero fuel or clinker-material credit.
  [CLIC 200 bar tank](https://clic.psi.ch/datasets/fuel-tank-assembly-compressed-natural-gas-200-bar/versions/1.0.1/) ·
  [Swiss cylinder guidance, p. 5](https://www.astra.admin.ch/dam/astra/de/dokumente/fahrzeuge/merkblaetter/mb_strassenfahrzeugemitgasinstallationenanforderungenundpruefung.pdf.download.pdf/mb_strassenfahrzeugemitgasinstallationenanforderungenundpruefung.pdf#page=5) ·
  [EuCIA/SGS INTRON, Tables 1–4](https://www.assocompositi.it/wp-content/uploads/2024/11/EuCIA-final-report-on-LCA-co-processing.pdf#page=11)
- Both direct diesel and both CNG lorry designs imply a 16 kg separately
  purchased lead-acid pack with a five-year service life. Schedule whole
  packs at ages 5, 10 and 12 for 3.5 t lorries and ages 5 and 8 for 26 t
  lorries. Apply the standard one-year offset at each date. The final pack
  retires with the lorry and carries its full physical mass. The construction
  inventory still represents prorated lifetime pack service. The schedule
  records the cut-off handoff with zero recovery credit.
  [carculator_truck starter-battery life](https://carculator-truck.readthedocs.io/en/latest/temporal_lca.html)
- Schedule the historical European lead-acid treatment proxy on every
  mapped lorry or passenger-car lead-acid battery handoff, including the
  previously dated lorry replacements. Normalize the ecoinvent remelting
  process by its spent-battery input. Add energy, reagents, slag disposal and
  the reported lead, antimony and sulfur dioxide emissions. The selected
  source is a single historical Belgian plant. The separate 2004 Campine
  inventory corroborates the normalized sulfur dioxide, lead and antimony
  releases and the slag rate. Its fuel and CO₂ information does not support
  a separate fossil CO₂ term alongside the ecoinvent heat proxy. Add a
  25.8 km Swiss road collection proxy after battery removal and 580.3 km
  of export road freight per tonne of spent batteries. The provisional
  January–October 2026 customs data recorded all exports under 8549.1100
  as road freight, with 69.15% by mass to Germany, 20.69% to France and
  10.16% to Austria. Distances run from a Kaiseraugst consolidation proxy
  to documented treatment locations. The German route uses the mean of
  Braubach and Freiberg. Choosing either German endpoint gives a weighted
  export distance of 476–684 km. The data do not identify the receiving
  facilities, onward movements, direct greenhouse gas emissions or water
  use. Record scrap mass separately and assign zero recycling credit.
  [ecoinvent treatment process](https://ecoquery.ecoinvent.org/3.12/cutoff/dataset/9161/documentation) ·
  [Campine inventory, Table 2.32](https://www.alpiba.org/dwn/int_erm_reino_unido_2006.pdf#page=82) ·
  [FOEN battery collection and treatment](https://www.bafu.admin.ch/en/batteries) ·
  [Swiss customs data by tariff and mode](https://opendata.swiss/de/dataset/waren-aussenhandel-nach-tarifnummer-verkehrstrager) ·
  [Freight input and route provenance](../../results/stem_construction_metals/end_of_life/sources/swiss_lead_battery_freight_2026.json)
- The full-size diesel urban bus and coach and the Maxi and Mega diesel
  hybrids use a screening proxy of two 57.5 kg lead-acid batteries per
  24 V starter set. Schedule 115 kg after service ages five and ten and
  another 115 kg at 14-year vehicle retirement, applying the one-year
  convention to all three dates. The five-year service life is borrowed
  from the heavy-duty truck model. Apply the separate remelting and freight
  burdens to each pair. The linked CLIC build recipes do not identify a
  whole starter battery as a purchase. Starter manufacturing therefore
  remains a gap. Smaller bus and coach designs and electric and fuel-cell
  auxiliary batteries need their own quantities.
  [Volvo 24 V configuration](https://www.volvobuses.com/gb/news/2016/apr/news-151809.html) ·
  [Bosch starter battery mass](https://www.boschaftermarket.com/xrm/media/images/country_specific/de/news_downloads/10_21_batterie_aktion/09_24_03_25_aktion_batterie/ba_programm_uebersicht_99436.pdf#page=8) ·
  [Heavy-duty starter service life](https://carculator-truck.readthedocs.io/en/latest/temporal_lca.html)
- For the 13 m conventional diesel urban bus and coach, transfer 824 kg
  of used mineral oil from the linked Swiss maintenance module to thirteen
  annual service events. The 25.2 kg of residual oil in the used-bus
  treatment follows final dismantling. Retain the linked oil purchases,
  workshop wastewater and other maintenance exchanges in the existing
  inventory. The full-size hybrid first-build workbooks exclude the
  maintenance module, so the oil transfer applies to the two conventional
  diesel designs.
  [Spielmann et al., §5.11.2 and Tables 5-81, 5-85 and 5-86](https://www.scribd.com/document/630839442/lca-transportation-pdf)
- The conventional diesel and CNG lorries buy lubricating oil through
  their Swiss maintenance inventories. Those inventories have no waste-oil
  treatment. Apply the European Commission screening value of 52%
  collectable engine oil to those purchases, then subtract the final oil
  drain already treated in the Swiss body inventory. The resulting 83.21 kg
  per 3.5 t lorry is distributed across 11 annual service events. The
  376.57 kg per 26 t lorry is distributed across seven events. Each event
  uses the Swiss waste mineral oil treatment market. Engine oil share,
  actual collection and workshop service intervals remain unverified.
  [EC waste-oil guidance, Figure 1](https://apambiente.pt/sites/default/files/_Residuos/FluxosEspecificosResiduos/OU/waste_oils_guidance_2024.pdf#page=6) ·
  [CLIC 3.5 t lorry](https://clic.psi.ch/datasets/lorry-production-diesel-35-metric-ton/) ·
  [CLIC 26 t lorry](https://clic.psi.ch/datasets/lorry-production-diesel-26-metric-ton/)
- The nine diesel-hybrid bus, coach and lorry recipes use the same
  chassis and powertrain rules with each approved first-build ledger.
  The scaled Mini and Midi coaches retain their scaled frames and
  the separately sourced drivetrain and traction pack. Swiss residue
  treatment, traction pack treatment and the added frame and motor
  electricity use the vehicle retirement date. The hybrid lorries
  also contain one first-fit lead-acid starter pack per build.
  Schedule 24.350 kg for the light lorry and 76.496 kg for the heavy
  lorry at installation year plus five years of service plus one.
  The starter pack is a physical cut-off handoff. Later starter packs
  and battery replacement volumes and timing remain open. The hybrid
  bus and coach first-build ledgers supply no separate starter pack.
  [CLIC lead-acid component](https://clic.psi.ch/datasets/lead-acid-battery-for-lorry/) ·
  [carculator_truck starter-pack life](https://github.com/Laboratory-for-Energy-Systems-Analysis/carculator_truck/blob/44991b63766d65a19e1ae9144b6e89873bc2874a/carculator_truck/inventory.py#L241-L258)
- For 15 diesel, CNG and diesel-hybrid bus and lorry designs, one kilogram
  of installed CLIC exhaust contains 0.03 kg ceramic carrier, 0.00015 kg
  platinum and 0.96985 kg steel. Schedule the combined carrier and platinum
  at vehicle retirement with treatment inputs and emissions per kg of feed
  from the ecoinvent RER automobile catalyst process. Feed-normalized inputs
  and emissions agree across the three metal-product records. The historical
  process and inert-slag disposal are proxies. Keep the steel in its existing
  scrap handoff. The catalyst handoff is a physical record, and the treatment
  carries zero recovered-metal output or avoided-production credit. Converter
  removal, collection, replacements and metal-specific slag emissions remain
  open. The passenger-car designs lack a separately quantified carrier mass.
  [ecoinvent 3.12 catalyst treatment](https://ecoquery.ecoinvent.org/3.12/cutoff/dataset/6884)
- The 16 battery-electric, fuel-cell and diesel-hybrid bus, coach and
  lorry designs schedule the separately fitted inverter and power
  distribution unit at vehicle retirement. The bus unit uses 11.149562 kg
  of direct metal, nylon and board inputs per device in the linked
  inventory. The lorries use a 4 kg distribution-unit proxy. The seven
  battery-electric and fuel-cell designs also retire four CLIC 24 V
  auxiliary converters, totaling 18 kg. The Swiss used industrial
  electronics market models collection and manual dismantling per kg,
  with generic cable, board and plastics fractions and zero recovery
  credit. The Swiss bus and lorry residue inventories cover paint,
  glazing, oil, mixed plastics and, for lorries, zinc residues. They give
  no separate electronics flow or breakdown of the mixed plastics. The
  work to remove equipment from the vehicle, legacy electrical-system
  aggregate, device-specific residues and earlier component replacements
  remain open. Check fitted amounts and dates with
  `verify_heavy_vehicle_electronics.py`.
  [CLIC bus distribution unit](https://clic.psi.ch/datasets/power-distribution-unit-production-bus-high-voltage/versions/1.0.0/) ·
  [CLIC 400 V converter](https://clic.psi.ch/datasets/converter-production-heavy-duty-vehicle-auxiliary-dc-400-v-to-24-v/) ·
  [CLIC 800 V converter](https://clic.psi.ch/datasets/converter-production-heavy-duty-vehicle-auxiliary-dc-800-v-to-24-v/) ·
  [CLIC legacy electrical-system inventory](https://clic.psi.ch/datasets/power-electronics-for-lorry/)
- The 22 direct and hybrid bus, coach and lorry designs schedule
  each tyre set over the vehicle lifetime. Use the two nonmetal tyre inputs in the CLIC
  tyre-and-wheel assembly and retain 85% after assumed road wear.
  The wear fraction comes from a heavy-vehicle study and is a proxy
  for light lorries. Round the EU first-service mileage of 40,000 km
  for C2 and 150,000 km for C3 against the CLIC annual distance. This
  gives two years for lorries and three for buses and coaches. Use the same
  interval, mass and installation-year design for subsequent sets as a proxy.
  At vehicle retirement, treat the final set with wear prorated to its time
  in service. For example, a 14-year bus has four three-year sets with 85%
  of their mass remaining and a final two-year set with 90% remaining.
  Apply the standard one-year offset to each treatment event. The tyre mass goes to the ecoinvent
  Swiss kiln waste reference. That reference is empty, so the separate
  elementary flows supply the gross fossil and biogenic CO₂ and N₂O
  from the Swiss national inventory. Add road collection from garages,
  freight from the grinder to the kiln and grinding electricity, tap
  water, steel and oil. Use the French collection distance of 75.58 km
  and the published 50 km processor-to-kiln distance as Swiss freight
  proxies. Normalize grinding inputs and the collection leg to the study's
  966 kg of ground tyres per tonne collected. Use the worn CLIC nonmetal
  tyre mass as the delivered fuel proxy. Wheel steel stays in its own
  physical handoff. Fuel, clinker ingredients and recovered steel earn
  zero credit. Existing tyre purchases and road wear stay in their source
  inventories. Actual Swiss routing, grinder water fate, non-GHG kiln
  emissions and retreading remain open. Run `verify_road_tyre_preparation.py`
  to reconcile all ten service and emission lines per set with the worn
  mass and treatment dates. The linked
  ecoinvent 3.12 body-treatment inventories omit the stand-alone tyre
  freight entry in the historical ecoinvent 2 bus model.
  [CLIC tyres and wheels](https://clic.psi.ch/datasets/tires-and-wheels-for-lorry/) ·
  [Tyre wear study](https://doi.org/10.1016/j.scitotenv.2024.171391) ·
  [EU tyre lifetimes, Table 5-17](https://ecodesign-tyres.eu/sites/ecodesigntyres/files/downloads/espr_sr8_report_task1-4_2025_v1_clean.pdf#page=131) ·
  [Swiss kiln emission factors, Table 3-65](https://www.bafu.admin.ch/dam/en/sd-web/rMTT3CcvG0fJ/Switzerland%27s%20National%20Inventory%20Document%202026%20%28GHG%20inventory%201990-2024%29.pdf#page=134) ·
  [Swiss tyre processor](https://www.haefeli-bruegger.ch/reifen/) ·
  [Spielmann et al., bus disposal, Table 5-86](https://www.scribd.com/document/630839442/lca-transportation-pdf) ·
  [Aliapur collection data, Table 7](https://www.etrma.org/wp-content/uploads/2019/09/aliapur_lca-reference-document-june-2010.pdf#page=22) ·
  [Maga et al., grinding and kiln freight](https://www.tyrepress.com/wp-content/uploads/2023/11/pyrolysis.pdf#page=5)
- Motor, gearbox and the bulk metals in the fuel-cell auxiliary
  equipment at retirement are physical scrap handoffs. The buses use
  the generic per-kW fuel-cell system to scale the auxiliary metal
  amounts. Each lorry's dedicated road auxiliary inventory represents
  one installed set. The separate stack manufacturing branch provides
  0.52697 kg of steel and 0.01979 kg of copper per kWe. For buses, use the
  system's 20,000 / 3,800 stack equivalents over the assumed 14 chassis
  years. The steel and copper handoffs occur at installation plus 4, 7,
  9, 12 and 15 years. The dates approximate when the allocated stack mass
  would retire under even use over the vehicle life. Each lorry has one
  direct stack purchase, whose metal handoff occurs at vehicle retirement.
  These are physical scrap handoffs. At the same dates, apply the measured
  BEST4Hy D5.1 Table 2 electricity for disassembling the membrane-electrode
  assembly and the energy and reagent inputs for its catalyst treatment
  through the platinum salt stage. Scale disassembly from installed
  membrane-electrode, carbon cloth and gasket masses. Scale catalyst
  treatment from installed platinum, carbon black and PFSA membrane mass.
  Use the stack design assigned to the installation cohort. Across the four
  scenarios the platinum input falls from 0.388 g/kWe in the
  2025 design to 0.103 g/kWe in the 2050 design.
  Use German electricity and ecoinvent acid quantities on an active-mass
  basis. Use 36% solution for both HCl charges as a proxy. The precipitation
  concentration printed in Figure 7 is implausible for aqueous HCl.
  Use 63% for nitric acid and account for the water in both acid solutions.
  The treatment is a laboratory-scale proxy. Disposal of the acidic filtrate,
  solids and separated stack polymers remains open. Exclude catalyst
  manufacturing and credits for the recovered platinum.
  [CLIC fuel-cell bus](https://clic.psi.ch/datasets/passenger-bus-fuel-cell-electric-13m-single-deck-urban-bus/) ·
  [CLIC fuel-cell coach](https://clic.psi.ch/datasets/passenger-bus-fuel-cell-electric-13m-single-deck-coach-bus/) ·
  [CLIC 3.5 t fuel-cell lorry](https://clic.psi.ch/datasets/lorry-production-fuel-cell-electric-35-metric-ton/) ·
  [CLIC 26 t fuel-cell lorry](https://clic.psi.ch/datasets/lorry-production-fuel-cell-electric-26-metric-ton/) ·
  [CLIC system assembly](https://clic.psi.ch/datasets/fuel-cell-system-assembly-1-kwe-proton-exchange-membrane-pem/versions/1.0.1/) ·
  [CLIC stack manufacturing](https://clic.psi.ch/datasets/fuel-cell-stack-production-1-kwe-proton-exchange-membrane-pem/versions/1.0.1/) ·
  [BEST4Hy D5.1, Table 2](https://best4hy-project.eu/wp-content/uploads/2023/09/BEST4Hy_D5.1-Environmental-profile-of-EoL-tech.pdf#page=17) ·
  [BEST4Hy laboratory process report](https://doi.org/10.5281/zenodo.7712871)
- For stationary hydrogen CHP, apply the BEST4Hy treatment and bulk-metal
  scrap handoffs to the initial and replacement stacks. Use one stack per
  services first-build unit and replacement, with the CLIC design in use
  when it is fitted. For district and industrial plants, use
  the finished stack-component masses in their construction ledgers. The
  membrane production rows carry the finished membrane quantity separately
  from precursor multipliers. The catalyst support and platinum rows carry
  the same total Pt/C mass. Count the finished membrane and total catalyst
  once each. The process also uses the finished carbon paper and seal masses
  for the membrane-electrode disassembly electricity. Keep fabrication waste
  in construction. Use the Swiss mineral-wool collection and inert landfill
  chain for the district and industrial stacks' glass-wool seals. Industrial
  graphite-resin plates use Swiss hazardous-waste incinerator operating
  burdens, facility use and auxiliary heat as a proxy. Model the direct CO₂
  with the plate composition and the reference incinerator carbon transfer.
  A 2,983.68 kg plate set contains 80% graphite and 20% phenolic resin, giving
  3.476 kg of direct fossil CO₂ per kg under the assumed transfer. Site-specific
  auxiliary heat, plate ash, other waste-specific emissions, collection and
  refurbishment remain open. No heat or electricity credit is included.
  The BEST4Hy report lists the catalyst residues by mass. Their composition
  and end treatment remain open. The added events
  are treatment only. The electricity supply inventory already allocates
  CLIC stack manufacturing per kWh and needs reconciliation if used with a
  separate manufacturing assessment of these cohorts.
  [Fuel-cell graphite incineration precedent, Table 4](https://doi.org/10.1002/ese3.441) ·
  [ecoinvent incinerator inventory structure](https://www.doka.ch/13_II_WasteIncineration.pdf#page=17)
- Date each stationary stack at the end of the year in which it reaches
  40,000 equivalent full-load hours, or when the 20-year plant retires.
  If there is further use after a threshold, fit another stack. Assign the
  remaining use in the crossing year to that replacement so the model
  preserves total operating hours. The proxy divides annual STEM electricity by
  installed capacity for the same technology and scenario, starting in the
  year after installation. Interpolate generation and capacity separately
  between STEM years. Use the 2050 utilization for later operating years.
  The retirement event is recorded the following year. Read the fit year,
  assigned design database, operating hours and reason for each retirement in
  `stationary_stack_events.csv`. The cohort table summarizes the first stack
  and the count over the plant life. Retirement ages are measured from plant
  installation. Two stacks can retire together if one reaches its threshold
  and its replacement is used in the plant's final operating year.
  [LBNL CHP assumptions, Table 2.1](https://www.energy.gov/sites/prod/files/2016/12/f34/fcto_tco_model_low_temp_pem_fc.pdf#page=15) ·
  [DEMCOPEM prospective stack target](https://demcopem-2mw.eu/wp-content/uploads/2018/11/DEMCOPEM-P2-Periodic-Report-Publishable-summary.pdf#page=4)
- The manure digester, Swiss
  wood gasifier and pellet factory look up the treatment providers and
  quantities in the scenario database's source inventory and confirm the
  demand vector already excludes them. The digester sends 1,300 kg of
  separately inventoried stainless steel to Swiss collection and sorting
  and 250 kg of copper to Swiss collection. Its 10,800 kg of rebar is
  already part of the reinforced-concrete treatment. The source lists
  80 m³ of laminated timber at construction and 6,600 kg of waste wood
  at retirement, without a conversion that reconciles the two. Keep the
  linked 6,600 kg and review the timber quantity against a plant-specific
  bill of materials before adjusting it. The wood gasifier
  sends 18,000 kg of process steel to Swiss collection and sorting and
  720 kg of aluminium plus 1,800 kg of copper to Swiss collection. Its
  54,000 kg of reinforcement has its own linked treatment. The separated
  metals carry zero scoring credit. The pellet factory's documented
  2.5 machinery equivalents are assigned as full sets in installation
  year plus 21 and plus 41 and a prorated half set in year plus 51. The
  573 kg of lifetime cast-iron scrap follows the same split as a physical
  handoff. The 297,096 kg mixed steel treatment reconciles to 127,578 kg
  of chromium steel, 159,559 kg of low-alloyed machinery steel and
  9,959 kg of fixed site reinforcement. Treat 114,854.8 kg at each
  machinery replacement and 67,386.4 kg at final retirement. The
  linked 12,000 m³ lifetime silo volume represents two
  6,000 m³ sets. The glass, polyester composite and ferrous fittings
  retire in installation year plus 26 and plus 51. The scoped civil
  concrete retires with the factory. Any separate silo foundation
  replacement and building cladding still need review.
  [Ecoinvent bioenergy report, Table 12.22](https://esu-services.ch/fileadmin/download/jungbluth-2007-17_Bioenergy.pdf#page=225)
- Oil peaking and oil CHP use the approved 500 MW power-plant proxy. Its
  linked cement and mortar service treats the inert fraction and includes
  demolition, sorting or collection. The separate metal cut-off entries
  estimate the stock available for handoff under full removal.
  The underlying 500 MW reference contains 36,450 tonnes of ferrous
  metal, 300 tonnes of aluminium, and 750 tonnes of copper. Use Swiss
  bulk-iron freight and sorting for the 3,450 tonnes of equipment steel
  and cast iron. Use only freight for the separate reinforcing steel,
  aluminium and copper. The same scope applies to the weighted CHP
  suppliers and carries zero recovery credit. The proxy's ferrous and
  linked inert-waste intensities are high relative to the JRC ranges
  for oil plants. Apply the per-MW conversion in the crosswalk. The
  heat-recovery installation and network remain outside the CHP proxy.
  [JRC decommissioning study, §6.1.1 and Table 8](https://backend.orbit.dtu.dk/ws/files/387329770/JRC138570_01.pdf#page=70)
- Passenger-car transfers can follow component purchases through their
  linked suppliers. The recipe records the source component, the immediate
  parent of each retirement exchange and the parent quantity per vehicle.
  The split for the historical combustion engine and electric gearbox
  uses the separate manufacturing and retirement blocks in CLIC archive
  records 5899 and 5897. The corresponding factory scrap stays in the
  construction inventory. A lead-acid scrap market supplied only by an
  empty cut-off activity is recorded as a physical handoff.
- The custom hybrids reconstruct the approved supplier recipe against the
  archived or scenario-specific base vehicle before scheduling treatments
  from that reference. Treatment already removed in the first-build recipe
  has a zero construction deduction in the retirement table. For mild
  hybrids, the legacy engine scrap amounts exclude the old alternator's
  metals. Any newly installed Li-ion pack uses its first-build mass.
- If an equipment market has several regional suppliers, retirement
  exchanges follow the same construction supply weights.
- The Swiss 1,000 MW nuclear construction proxy moves 322,000 tonnes of
  conventional inert waste to retirement. Dones et al. assign 7,727 m³
  of repository volume to dismantling. Move that volume to the cohort
  retirement date, using the same low-level repository market as the
  source electricity inventory. The operating exclusion removes 7,727 m³
  over the source's 311 TWh lifetime electricity output. The remaining
  repository share, interim waste route and spent-fuel treatment belong
  to normal operation. The repository demand uses the decommissioning
  year as a timing proxy. The current Swiss KS26 estimate of 3,239 tonnes
  of packaged Gösgen dismantling waste has a different unit and waste
  basis. Run `verify_nuclear_retirement.py` to reconcile the historical
  volume and the per-kWh deduction.
  [Ecoinvent report 5, Table 7.15](https://ecolo.org/documents/documents_in_english/Life-cycle-analysis-PSI-05.pdf#page=91) ·
  [Swiss KS26, Table 23](https://stenfo.ch/upload/downloads/20260930_KS26_Stilllegung-web.pdf#page=59)
- In all four baselines, the nuclear addition recorded for the period
  ending in 2025 equals the 2.973 GW of installed nuclear capacity
  already in STEM in 2022. ENSI lists all four reactors in service in
  2025 as commissioned before 1985. Keep the 2025 annualized slice out
  of the new-build schedule and retain the per-plant retirement recipe.
  The linked operating deduction applies only if a new nuclear cohort
  enters the schedule.
  [ENSI national report, Table 1](https://ensi.admin.ch/en/wp-content/uploads/sites/5/2025/09/10th_national_report_CNS_Switzerland.pdf#page=11)
- Hydropower civil waste uses the structural lifetime. The ecoinvent
  change report shows that the chromium-steel amounts include equipment
  replacements. Run-of-river plants have two 40-year machinery sets over
  an 80-year civil lifetime. The reservoir proxy assigns the first 80-year
  set 80/150 of lifetime machinery steel and assigns the remaining 70/150
  to final retirement as an inventory equivalent. The Swiss bulk-iron
  treatment charges freight and sorting for removed machinery steel.
  The sort has no recovered-product output. The scrap handoffs carry
  zero credit.
  [Ecoinvent v2.1 change report, §2.1.4](https://www.scribd.com/document/1070783746/2010-Changes-in-Ecoinvent-v2-1-and-v2-2-Althaus) ·
  [Original hydropower inventory, Table 2.3](https://de.scribd.com/document/1070780012/2007-Hydropower-Bauer)
- For run-of-river plants, the four Wildegg-Brugg main-weir gates contain
  252 tonnes of structural steel. The reported annual-generation ratio
  of 15,484/300 gives 13,006,560 kg per ecoinvent fleet bundle, or 3.64 t/MW
  on the 3,570 MW construction basis. Add freight, sorting and a zero-credit
  scrap handoff for one gate set at civil retirement. The gate quantity
  uses a single plant as a proxy. The remaining low-alloy steel mixes
  embedded and removable parts. Gate coatings, dismantling energy and
  site-specific civil decommissioning remain open.
  [Wildegg-Brugg gate engineering account](https://www.stahlbauverband.at/stahlbau-zeitschrift/download/1507031750/stahlbau_rundschau_nr_3.pdf#page=7) ·
  [Aare facility inventory, §5.9](https://www.bvd.be.ch/content/dam/bvd/dokumente/de/awa/wasser/gew%C3%A4sserentwicklung/interkantonale-aareplanung/gekobe-2014-ikp-aare-geschiebe.pdf#page=72)
- Treat the 4 MW industrial coal-furnace proxy's 9 t of equipment steel
  and 27 t of civil reinforcement through the separate Swiss bulk-iron
  and reinforcement-steel markets. The 423 t concrete treatment uses
  the concrete material input alone. Apply Swiss road and rail collection
  to the separate handoffs of 900 kg of copper and 360 kg of aluminium.
  These quantities agree across the European and rest-of-world furnace
  producers. Refractory mass and the share of the source energy used for
  furnace removal remain open.
  [FOEN waste metals guidance](https://www.bafu.admin.ch/en/metals) ·
  [Ecoinvent waste report, §4.6](https://www.doka.ch/13_I_WasteTreatmentGeneral.pdf#page=40)
- The 73.28 MW New Bern ethanol proxy treats its separate fermentation
  tile lining, stone wool, whole wiring and industrial controls, along
  with bulk equipment steel and civil reinforcement. The stainless alloy
  handoff includes the construction ledger's separately specified nickel,
  chromium and molybdenum. The two dehydration beds give **23.107 t of dry
  sieve per full change**. Model three changes at years 6, 11 and 16 after
  installation and one full charge at plant retirement in year 21. The
  five-year interval is a service-manual proxy. Swiss zeolite disposal
  depends on waste acceptance. Spent-media contamination, site removal,
  regeneration during service and replacement-charge production are outside
  the retirement inventory.
  [New Bern feasibility study, Table 2-8](https://www.nlr.gov/docs/legosti/fy96/7942.pdf#page=73) ·
  [Thermal Kinetics field manual, adsorbent life](https://images.bid-on-equipment.com/prod-documents/8720-THERMALKINETICSDDEEthanolDistillationSystemFieldManual-0.pdf#page=41) ·
  [FOEN landfill guidance](https://www.bafu.admin.ch/en/landfills)
- For gasoline light commercial vehicle additions, use one Swiss ecoinvent
  van treatment per vehicle. Cancel one embedded global disposal service
  in construction. The Swiss provider treats 27 kg of mixed plastics,
  45 kg of glass, 12 kg of paint and 14.4 kg of zinc in shredder residue.
  Schedule bulk steel, aluminium and copper as physical handoffs. Charge
  83.688 kWh per van for shredding on the 1,268 kg of identified metal
  inputs, using ecoinvent's 0.066 kWh/kg passenger-car glider proxy.
  Apply the JRC 50 km collection proxy to the 2.5 t reference van, giving
  125 tonne-km by lorry. Use the ecoinvent manual dismantling service per
  kg and a separate 3.311 kg final lubricant drain in Swiss hazardous-waste
  incineration. The latter uses the per-engine quantity from the Stolz
  et al. Swiss van analogue.
  Use the 19-year Swiss median fleet-exit age as a calendar proxy and
  book retirement in year 20 after installation. Domestic treatment is
  an assumption for this mapping. Fleet exit includes used-vehicle exports,
  for which the final treatment destination and year are unknown. Other
  gaps include the actual collection route, other depollution streams and
  maintenance replacements.
  [Ecoinvent transport report, Tables 5-77, 5-79 and 5-114](https://www.scribd.com/document/630839442/lca-transportation-pdf) ·
  [INFRAS Swiss fleet survival, Table 2](https://www.verkehrsclub.ch/assets/files/Themen/Klima/Masterplan_DE/Kurzbericht_INFRAS_Vertiefungsarbeiten_Szenarien-fossilfreier-Verkehr_VCS_def.pdf#page=7) ·
  [TranSensus LCA shredding process](https://lca4transport.eu/wp-content/uploads/2025/08/TranSensus-LCA_D-3-3_final.pdf#page=50) ·
  [JRC end-of-life collection proxy](https://publications.jrc.ec.europa.eu/repository/bitstream/JRC129008/JRC129008_01.pdf#page=155) ·
  [Stolz et al., Table 5.1](https://www.dflca.ch/inventories/Hintergrund/Stolz_et_al_2016-LCI-Road-NonRoad-Transport-Services_v2.0.pdf#page=71)
- The pumped-storage scenario covers two removable pump-turbine and
  generator sets and two dedicated Châtelard cable sets at installation
  year plus 41 and 81. Three complete transformer sets retire at plus
  36, 71 and 81. Use the initial design and material quantities as
  proxies for the modeled replacements. The transformer schedule includes
  oil and the identified mineral fraction. The cable schedule includes
  physical metal handoffs, mechanical separation, freight and Swiss
  treatment of the separated polymer. The first generator breaker set
  retires at plus 41. Apply ABB's 99% end-of-life recycling share to the
  nominal 224.4 kg charge. Split the 2.244 kg total SF₆ loss between
  extraction and reclamation using the higher vent measurement in Seo et
  al. Use the measured cryogenic treatment inputs, including idling,
  and a published vacuum-pump proxy. The six-breaker set requires about
  3.88 kWh of Swiss low-voltage electricity and 552.5 kg of European
  liquid nitrogen. Treat the two measured trace fluorocarbons as separate
  air emissions. Reclaimed SF₆ and retired materials earn zero recovery
  credit. Gas quality, the actual treatment route, equipment manufacture,
  future breaker designs, civil closure and equipment removal work remain open. Run
  `verify_pumped_retirement.py` to reconcile the lifetime equipment sets
  with the first-build material ledger and the cohort schedule.
  [Swissgrid cable service life, pp. 8 and 14](https://www.swissgrid.ch/dam/jcr%3A417fefcd-f488-4a62-ab48-e489b6d5d805/overhead-line-underground-cabling-en.pdf#page=9) ·
  [ABB transformer declaration](https://library.e.abb.com/public/e7c381463152c60bc1256de900407090/PT%20250%20MVA.pdf#page=3) ·
  [ABB generator breaker declaration](https://library.e.abb.com/public/d659404cf0d5f88ec1256e69003e0da4/EPD%20Generator%20Circuit%20Breaker%20Type%20HECS%20-%20english.pdf#page=2) ·
  [Seo et al., Tables 7 and 9](https://koreascience.kr/article/JAKO202010548328321.pdf#page=5) ·
  [Shiojiri et al., vacuum extraction](https://skoge.folk.ntnu.no/prost/proceedings/aiche-2004/pdffiles/papers/005e.pdf) ·
  [DILO on-site reclamation option](https://www.dilo-gmbh.com/fileadmin/user_upload/8._Downloads/2._englisch/2._SF6-Gashandling/EN_SF6_Gas_Handling.pdf#page=140)
- The 100-year compressed-air storage inventory contains 100/30 gas
  turbine equivalents. Treat one turbine set at installation year plus
  31, 61 and 91. The last 10/30 of a set is the source's prorated
  treatment at plant retirement. Bouman et al. give 100,520 kg for the
  compressor and 93,020 kg for the expander. Ecoinvent represents the
  combined set with 42.07674 copies of a 4,600 kg screw-compressor process,
  or 193,553 kg. This match establishes the amount as one set by mass.
  The schedule moves its eight linked disposal flows from construction
  to plant retirement in year plus 101. A component service life and
  intermediate replacement sets remain unverified. A copy of the
  supplement is in `end_of_life/sources/bouman_2016_caes_supplement.pdf`.
  [Ecoinvent v3.9 change report, §7.7](https://support.ecoinvent.org/hubfs/Change-Report-v3.9.pdf#page=119) ·
  [Bouman et al. (2016), Table S3](https://ars.els-cdn.com/content/image/1-s2.0-S0360544215015911-mmc1.pdf#page=4)
- The historical 10 kW brine-water heat pump includes 0.69 kg of R134a
  released to air. The source assigns 0.09 kg to charging at the factory
  and 0.60 kg to disposal. The remaining 2.40 kg of the 3.00 kg charge
  goes to Swiss hazardous-waste incineration using the generic treatment
  inventory. The 30 kW proxy uses three linked 10 kW units and inherits
  their split.
  [Original refrigerant inventory, annex p. 14](https://nachhaltigwirtschaften.at/resources/hdz_pdf/berichte/endbericht_1451a_innovative_gebaeudekonzepte_anhang_01.pdf#page=14) ·
  [Swiss heating inventories, §2.3.4](https://www.bafu.admin.ch/dam/de/sd-web/nvfAUu7H1nBr/life-cycle-inventories-of-heating.pdf#page=38)
- The gas-absorption services bundle retires the pump at installation year
  plus 21 and the 40 m equivalent borehole at installation year plus 51.
  The borehole event includes 0.08 m³ of linked heat-carrier disposal and
  16 kg of cement, 8 kg of bentonite and 72 kg of water to seal the probe
  pipes in place. The disposed carrier volume is the proxy for the volume
  of grout inside the pipes. The original fill outside the pipes and
  drilling waste remain in construction. One additional pipe volume gives
  80 kg of flushing water and 0.08 m³ of water sent to the generic Swiss
  wastewater plant as a hydraulic proxy. Active grout mixing and injection
  use about 0.367 kWh at a screening flow of 20 L/min and rated power of
  5.5 kW. Actual rinsate chemistry, setup or idle loads, horizontal connections
  and head sealing need separate quantities. The ecoinvent
  construction recipe purchases ethylene glycol and links disposal for a
  40% C₃H₈O₂ heat carrier. Keep the linked waste treatment as a proxy.
  [FOEN closure guidance, §3.3 point 16](https://www.bafu.admin.ch/dam/it/sd-web/NX95ZLDCjaFb/waermenutzung_ausbodenunduntergrund.pdf#page=18) ·
  [Canton of Bern closure instructions](https://www.bvd.be.ch/content/dam/bvd/dokumente/de/awa/wasser/gew%C3%A4sserschutz/erdw%C3%A4rme/allgemeine-bedingungen-auflagen-und-hinweise-fuer-erstellung-und-betrieb-erdwaermesondenanlagen.pdf#page=5) ·
  [Swiss clay-cement mix proportions](https://www.staerk-erdwaerme.ch/faq/erdwaermesonde) ·
  [Swiss federal flushing guidance](https://pubdb.bfe.admin.ch/de/publication/download/9388#page=17) ·
  [GeoPump operating specifications](https://stock-big.com/en/rental/plastering-and-conveying-technology/grouting/)
- The deep geothermal design closes two triplets of 5,000 m wells, at
  installation year plus 21 and plus 31. Add 2,676,750 MJ of diesel burned
  in machinery per triplet to the materials-only closure inventory. The
  proxy uses 25,000 L per well from the Italian Bagnore case and a Swiss
  lower heating value of 35.69 MJ/L. The published range of 20,000–30,000 L
  per well corresponds to 2.14–3.21 TJ per triplet. The exploration well's
  closure date and site restoration quantities remain open.
  [GEOENVI, Table 18](https://www.geoenvi.eu/wp-content/uploads/2020/03/D3.2_LCA_Guidelines-for-geothermal-installations_February-2020.pdf#page=53) ·
  [Swiss Federal Office of Energy, diesel properties](https://pubdb.bfe.admin.ch/de/publication/download/12224#page=27)
- For the residential, services and industrial electric heat pumps and
  the 4 kW gas-absorption designs, use Swiss collection and sorting for
  separated equipment steel. Use the same market's freight coefficients
  for separated copper and, where present, aluminium. For the 19.1 kW
  industrial absorption model, use its published whole-unit freight and
  add only gate sorting of the 97% steel share that enters scrap handling.
  The rest of that steel follows the source's landfill assumption. Pump
  metal treatment is separate from the 50-year borehole schedule.
  [Swiss heat-pump takeback](https://www.erecycling.ch/en/ueber-sens/medien-und-publikationen/themendossiers/waermepumpen.html) ·
  [Swiss metal treatment guidance](https://www.bafu.admin.ch/en/metals)
- For the industrial electric heat pump, associate one CLIC construction
  unit with 100 kW of useful heat. This is the 2-bar steam operating point
  in Table 3. The 250 kW manufacturer nameplate applies to the underlying
  heat-pump design, and the 5-bar operating point delivers 63 kW. The
  construction recipe does not identify the separately described flash
  system as its own retirement material bill. Use the 65 kg R134a charge
  modeled by Zeilerbauer et al. as a proxy for the working fluid. The scenario
  assumes the charge is maintained through retirement and uses the Swiss
  heating inventory's 85% removal efficiency. Per pump, 55.25 kg go to
  refrigerant destruction and 9.75 kg are released during removal. The
  study assumes reuse of the working fluid and consumption of the
  lubricating oil during operation. This retirement scenario models
  refrigerant disposal without a reuse credit. The published operating
  inventory reports 0.015 g/GJ of R134a emissions in
  Table 6, equivalent to 0.648 kg for the 2-bar case over 15 years.
  Section 3.2.2 implies 9.75 kg of operating leakage from the initial
  charge and refills. This discrepancy concerns the operation inventory.
  The end-of-life calculation uses the independently specified initial
  charge and removal rates. The ecoinvent global R134a disposal inventory
  uses generic hazardous-waste incineration and includes an additional
  0.1% R134a air emission on the mass accepted at the treatment facility.
  [CLIC equipment and steam-output normalization](https://clic.psi.ch/datasets/steam-heat-production-water-water-heat-pump-industrial-100kw/) ·
  [Zeilerbauer et al. (2023), §3.2.2 and Table 6](https://www.qualenergia.it/wp-content/uploads/2024/01/1-s2.0-S2352550923001483-main.pdf#page=6) ·
  [Swiss heating inventories, §2.3.4](https://www.bafu.admin.ch/dam/de/sd-web/nvfAUu7H1nBr/life-cycle-inventories-of-heating.pdf#page=38)
- The 19.1 kW industrial gas-absorption proxy moves the linked circulation
  pump's 0.007 kg of rubber and 0.030 kg of PVC disposal from construction
  to retirement. The custom construction recipe retains factory waste and
  wastewater. Separate retirement routes cover the installed structural
  metals, insulation, identified polymers and controls. The installed
  fan proxy has its own directly inventoried polyethylene and circuit
  boards, separate from the heat-pump controls. Use 4.9 tonne-kilometres
  for whole-unit retirement freight from Table 4, which includes the
  working charge of 4 kg ammonia and 7 kg water in the modeled unit.
  [Famiglietti et al. (2021), Table 4](https://re.public.polimi.it/handle/11311/1160247)
- The household and services gas-absorption pumps each contain an initial
  1.5 kg ammonia and 5 kg water charge. Use the two freight exchanges of
  the Swiss hazardous-waste market as a collection proxy for that mass.
  At pump retirement, model the documented acid-neutralization option
  for collected ammonia–water. The stoichiometric requirement is
  2.87948 kg of pure sulfuric acid per kg of ammonia, giving 4.32 kg for
  each 4 kW unit and 11.52 kg for the industrial unit. The European acid
  market supplies the reagent on a pure-mass basis. The three recipes
  assign zero recovery credit to the neutralized ammonium sulfate stream.
  At 25 °C the initial charge water cannot dissolve all the calculated
  salt. The calculation is a reagent lower bound. Additional acid or dilution
  water, equipment utilities, refrigerant losses, chromium or other
  inhibitor treatment and final liquor management remain open.
  [Swiss treatment guidance, Annex 3.7](https://www.bafu.admin.ch/dam/de/sd-web/PslnXv61Me9P/entsorgung-von-elektrischen-und-elektronischen-altgeraeten.pdf#page=47) ·
  [Ammonia–water neutralization equipment](https://ulixinnovation.com/en/ammonia-recovery-system/) ·
  [ecoinvent sulfuric acid market](https://ecoquery.ecoinvent.org/3.12/cutoff/dataset/17844/) ·
  [Ammonium sulfate solubility](https://pubchem.ncbi.nlm.nih.gov/compound/6097028)
- The 9 and 42 kW CTC resistance boilers use the 20-year lower bound of
  their declarations. Use Swiss gate sorting for separated steel. Treat the
  combined cable and electronics fraction using the control-unit scrap proxy
  and the rubber insulation using Swiss waste incineration. The 504 kW Osby
  proxy uses the 42 kW material shares at its documented dry mass. Apply the
  historical Swiss electrical-waste collection distance of 42.75 km, split
  66% road and 34% rail, to the dry mass of each whole appliance. This
  includes the unidentified 8.6% for the 9 kW unit and 14% for the other two.
  Actual collection routes, removal and further brass treatment remain open.
  [CTC material declarations](https://ctc.no/file-download/a9a26013a5c285864d4ad53326bec18c.pdf) ·
  [Swiss electrical-waste collection study, Table 2](https://doi.org/10.1016/j.eiar.2005.04.003)
- The 17-year Høiax water-heater recipe reconciles the 31.01 kg sum of
  declared materials, including 0.68 kg of brass and 0.13 kg of separated
  insulation. Use the EPD's manual removal and 107 km road shipment as
  proxies. Use Swiss gate sorting for 20.43 kg of steel and incineration
  for 4.42 kg of residual combustible insulation. Report material handoffs
  separately and exclude module D credits. The actual Swiss collection
  distance and the downstream handling of separated brass and insulation
  remain open. Recheck the
  four electric-boiler recipes with `verify_electric_boiler_retirement.py`.
  [Høiax EPD, pages 6–7](https://www.epd-global.com/getfile.php/13185680-1741664700/EPDer/Byggevarer/NEPD-5319-4616_Hoiax-Connected-200-Water-Heater.pdf#page=6) ·
  [Swiss waste treatment guidance](https://www.bafu.admin.ch/en/waste-disposal-methods)
- The oil boiler references combine 0.4 kg of plastic in the installed
  controls with 0.5 kg of packaging film for the 10 kW boiler and 1 kg for
  the 100 kW boiler. The packaging stays in construction. This split also
  applies to their linked gas boiler proxies. For boilers and oil-furnace
  designs, account for the named ferrous metal through Swiss collection
  and sorting. Record aluminium, copper and brass as separate handoffs and
  apply the same domestic collection freight proxy to their total mass.
  FOEN guidance for heating installations supports separate metal recovery.
  The historical boiler study assumed landfill for boiler copper. The
  retirement inventory follows the Swiss collection route and assigns zero
  credit to all recovered metal. International freight, metallurgical
  processing and disassembly remain outside this inventory. The two metres
  of masonry chimney in the hydrogen boiler bundles retire in installation
  year plus 81 on the documented 80-year service life.
  [Swiss oil-heating inventory, Tables 2.2, 2.7, 2.9 and 2.10](https://www.bafu.admin.ch/dam/de/sd-web/fkKTNE8DvPbi/report_lci_oil_heating_systems.pdf#page=13) ·
  [FOEN waste routes for heating installations](https://www.bafu.admin.ch/dam/de/sd-web/62GCupyeGKi7/entsorgungstabelle-bauabfaelle.pdf#page=10)
- The three flat-plate solar heat recipes use the original inventory's
  25-year system life and 10-year intervals for the circulating pump and
  heat-transfer fluid. They move the linked disposal from construction.
  Each replacement gets 40% of the source's lifetime-equivalent pump
  and fluid quantities, in installation year plus 11 and plus 21.
  Final retirement in year plus 26 gets the remaining 20%, equivalent
  to a half set in the source's 2.5-set accounting. The source gives
  separate fluid coefficients at the system and collector levels. Their
  physical relationship remains unverified. Tank and expansion-vessel
  steel, collector metals and the installed copper pipes go to physical
  scrap handoffs without a credit. The source identifies the expansion
  vessel plastics as installed and the tank's mixed plastics as packaging.
  The source's factory wastewater, packaging and lifetime-equivalent
  purchases remain in construction. The combined-system proxy serves
  both space heating and hot water. Identifying shared hardware across
  the two STEM residential service rows requires a stock crosswalk.
  [Jungbluth (2007), Tables 5.3, 5.6, 5.9, 5.10, 5.13 and §6.1](https://de.scribd.com/document/1070781680/2007-Solar-Collector-Systems-Jungbluth)
- The PEM and solid-oxide inventories use the CLIC treatment datasets
  linked from hydrogen production. They replace the bulk-material treatment
  estimates for the balance of plant. A 20-year operating life and 8,000
  full-load hours per year gives four PEM stacks at 45,000 hours per stack
  and eight solid-oxide stacks at 20,000 hours per stack. Round fractional
  replacement ages up to whole years, then apply the schedule's plus-one
  convention. The converter retires with the plant. Each CLIC drive
  treatment kit covers two sets. Half of that kit is booked in
  installation year plus 11 and half in year plus 21. The converter's
  paperboard treatment covers installed kraft paper and transformer
  pressboard. The separate drive packaging waste is included at
  manufacture. Catalyst metals and titanium in the PEM stack and most
  ceramic and nickel-bearing material in the solid-oxide stack still
  need treatment inventories.
  [Sacchi and Bauer (2024), Table 9](https://www.psi.ch/en/media/97706/download?attachment=#page=30) ·
  [CLIC solid-oxide stack treatment](https://clic.psi.ch/datasets/treatment-of-electrolyzer-stack-1mwe-soec/versions/1.0.1/)
- When scoring operation alongside the retirement schedule, apply the
  signed `amount_to_add_per_unit_output` in
  `operating_treatment_exclusions.csv` only to output attributed to the
  corresponding new cohorts. The file identifies the production and
  treatment activities, the output unit and the signed coefficient that
  cancels the scheduled share of the original exchange. Use the individual
  row's unit, either per kilogram of hydrogen or per kilowatt hour of
  nuclear or BECCS electricity. Apply the coefficients in a separate operating inventory view
  and use the original activities for the pre-2025 stock and output
  outside the cohort schedule. Run `verify_electrolyzer_retirement.py`
  and `verify_nuclear_retirement.py` to reconcile the lifetime quantities
  and operating coefficients.
- The El Jardali et al. supplement in
  `end_of_life/sources/el_jardali_2026_soec_retirement_si.xlsx` documents the
  treatment inputs and wastes for a 70 kW stack. Its material composition
  differs from the CLIC stack. A future adaptation needs to match
  treatment quantities to the incoming material fractions and account for
  the existing CLIC scrap and inert-waste exchanges. The supplement also
  reports recovered material quantities, which can be recorded separately
  from treatment burdens.
  [El Jardali et al. (2026)](https://doi.org/10.1016/j.ijhydene.2025.152728)
- `material_input_proxy` entries size separate treatment from named installed
  materials in a directly linked construction activity or the approved
  first-build recipe. The report records the original mass or volume and
  the share assigned to each treatment. The concrete route uses 2,350 kg/m³
  for normal-strength concrete, consistent with the Swiss ecoinvent 3.12
  furnace inventories, with reinforcing steel counted separately. Metal
  treatment quantities describe incoming waste. They do not measure the
  refined material recovered.
- `retirement_recipes.csv` records the original exchange, amounts left in
  construction, amounts removed for final retirement and deferred
  replacement treatment. PV keeps the treatment of 1% rejects at
  construction and one installed set of modules at retirement. The
  source's 2% replacement quantity uses the IRENA and IEA-PVPS early-loss
  timings as a proxy. Normalize the post-installation increments
  of 0.5, 1 and 2 percentage points to the available replacement quantity
  and distribute each increment evenly over its interval at ages 1–2,
  3–10 and 11–15. The resulting events fall in installation years plus
  2 through plus 16 under the schedule's year convention. Installation
  losses are covered by the separate source allowance already in
  construction.
  [IRENA and IEA-PVPS (2016), pp. 29–30](https://iea-pvps.org/wp-content/uploads/2020/01/IRENA_IEAPVPS_End-of-Life_Solar_PV_Panels_2016.pdf#page=29)
- The linked CLIC module treatment includes about 0.25 tkm of allocated
  lorry freight per kg of modules. Use it for module collection and treatment.
  Schedule the separate mounting metal at final plant retirement. Use the
  Swiss bulk-iron market for rack steel collection and sorting, and its road
  and rail freight coefficients as a proxy for aluminium collection. The
  rack mass comes from the ground, flat-roof or slanted-roof design used in
  construction. Rack removal and further aluminium processing remain open.
  [CLIC module treatment](https://clic.psi.ch/datasets/treatment-of-used-crystalline-silicon-photovoltaic-module-recycling/versions/1.0.0/) ·
  [FOEN metal collection and sorting](https://www.bafu.admin.ch/en/metals)
- For PV inverters, the source includes two sets. The original boards and
  metal handoffs are scheduled at installation year plus 16, and the
  replacement set at installation year plus 31. Linked board treatment
  is removed from both sets in construction. The purchase of the
  replacement inverter remains in the lifetime production inventory.
  Use electronics shredding at the treatment gate on the separate steel,
  aluminium and copper entries in the inverter's individual-component
  block. The 10 kW internal transformer appears in the printed-board
  assembly block. Its individual treatment remains unverified.
  [IEA PVPS inverter inventories](https://iea-pvps.org/key-topics/t12-lci-pv-systems-2026/) ·
  [Sungrow inverter EPD, end of life](https://www.epditaly.it/wp-content/uploads/2016/12/EPD-of-Sungrow-central-power-inverter_0523.pdf#page=16)
- The utility transformer retires with the 30-year plant. Add Swiss
  gate sorting on its ferrous mass and preserve oil and other linked
  disposal. Send the separate nylon ties to mixed-plastic incineration.
  The transformer-station halls use the 50-year service life of the Swiss
  hall construction proxy. Move their eight documented waste exchanges
  from construction to installation year plus 51. Preserve the combined
  freight and the hall's mixed construction, maintenance and demolition
  electricity until the source can support a split. The inverter and utility
  electrical-installation road rows already contain a disposal share.
  [Utility electrical installation](https://clic.psi.ch/datasets/electric-installation-production-utility-scale-open-ground/versions/1.0.1/) ·
  [Utility transformer inventory](https://clic.psi.ch/datasets/transformer-production-oil-immersed-25-mw/versions/1.0.1/)

The treatment schedule stores the installation design and signed provider
demand. A fixed treatment amount for an asset sampled from the construction
ledger records the quantity calculation under `quantity_evidence`. Scrap
at the cut-off is a physical quantity and has a blank treatment demand.
A `direct_emission` row is a positive `physical_quantity` of an elementary
flow, such as an air emission or demolition-site occupation. Use
`biosphere_database` and `code` to characterize that amount and add it to
the impact of the provider demands. End-of-life scoring includes treatment
burdens and direct elementary flows and excludes avoided material
production, energy substitution and EPD module D credits.
Any reported recovery quantities belong in a separate physical ledger.

The stationary LFP timing uses a 15-year ATB system lifetime. Apply 0.2 tkm
of European road freight per kg of installed pack, using the Global Battery
Alliance 200 km battery collection default. Swiss guidance confirms separate
collection of industrial lithium-ion batteries. Site-specific freight and
transport packaging quantities remain open. Use the pack disassembly
electricity from Oliboni et al. Table S4 per 203.1 kg of
installed packs. Apply the cell discharge and hydrometallurgy inputs and
waste from Tables S5–S6 per kg of cells, tracing the cell quantity through
the actual pack suppliers. Trace the enclosure and internal module packaging
separately to avoid mixing these masses with cell residues. Include generic
chemical plant infrastructure from the underlying hydrometallurgy inventory.
The schedule includes sulfur dioxide, NMVOCs and water vapour from Table S6.
Fisher et al. Table 2.27 identifies the matching water pollutants as sewer
loads. The model uses Swiss average wastewater treatment by volume.
The pack suppliers contain 0.0255 kg each of ethylene glycol and cooling
water per kg of pack. Oliboni et al. Table S1 independently lists 10.35 kg
of coolant per 203.1 kg of packs. Drain the initial charge at disassembly.
Use the Swiss aqueous-antifreeze incineration inventory and the domestic freight
proxy from disassembly to the plant. Schedule the separately inventoried
0.0035 kg of passive components per kg of pack using the same treatment
proxy as the distinct battery management system. Record the reported
0.162 kg of graphite-rich residue per kg of cells as a zero-credit mass
handoff. The reported 0.1498 kg of waste sent to landfill is a separate
stream. Final graphite treatment, site-specific treated effluent and coolant
replacement quantities remain open. The source PDF is in `end_of_life/sources/`.
[Global Battery Alliance, §5.6.5](https://www.globalbattery.org/media/publications/gba-rulebook-v1.5-latest.pdf#page=104) ·
[FOEN battery collection](https://www.bafu.admin.ch/en/batteries) ·
[Doka, spent antifreeze inventory, §4.11.4](https://www.doka.ch/13_I_WasteTreatmentGeneral.pdf#page=49) ·
[Oliboni et al. (2026)](https://doi.org/10.3390/en19143410) ·
[Fisher et al. (2006), Table 2.27](https://www.scribd.com/document/815762240/090607-2006-Oct)

## Brightway databases

`build_brightway.py` builds all four baselines at the seven reported years.
It uses the November 2026 release's Premise checkout, CLIC snapshot, Swiss
scenario configuration and inventories. REMIND `SSP2-PkBudg1000` supplies the
prospective background to the Swiss STEM scenarios.

Run from the repository root with the Premise environment active.

```sh
PYTHONPATH="$PWD/results/stem_2026_11_24/toolchains/premise" \
  python -B dev/stem_construction_metals/build_brightway.py
```

The project is `sweet-sure-sps-construction-metals`. Database names follow the
pattern `stem-SPS1_bas0-2022-ecoinvent-3.12-cutoff`. The source inventory is
read from the existing `ecoinvent-3.12-cutoff` project. The destination has
its own copy of the matching biosphere. The script skips completed databases
when rerun. `--scenarios` and `--years` select part of the build.

The catalogue, input hashes and per-scenario logs are in
`results/stem_construction_metals/brightway/`.
