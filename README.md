# Coffee Lab

An interactive coffee analytics dashboard built with
Marimo, Pandas and Altair.

Analyzes native Beanconqueror backups (`.zip` or `.json`)
and Excel exports (`.xlsx`). Native backups are recommended
because they preserve bag opening, purchase, freeze and thaw dates,
and recorded coffee CO₂e intensity. Detailed bean information enables
country, region, variety, processing, certification and elevation analysis.
The bean catalogue also retains farm and farmer.

## Local development

    uv sync
    uv run marimo edit coffee_lab.py

Select your latest export via the file picker. Select the time zone
for native-backup timestamps (default: America/Sao_Paulo).
Excel dates are used as exported.

Taste-group rankings can weight all rated brews equally or weight all
distinct bags equally (default), to avoid over-representing frequently
brewed bags. The elevation chart uses one mean rating per distinct bag,
using numeric metres or range midpoints. A blend with one reported
elevation is retained and marked separately. When documented components
have different values, no combined elevation is invented. Partial origin
coverage is optional in the plot; unparseable or ambiguous values are
excluded. The bean catalogue explains the elevation basis.
Blank or unknown certification is not interpreted as No; named
certifications are recorded claims, not independently verified.

## Recipe experiments

Add one AP recipe identifier to each Beanconqueror brew comment
(e.g. `AP-001 — grind 42, balanced` or `Recipe: AP-002`).
The importer searches the whole note, accepts AP IDs case-insensitively,
and normalizes AP-1, AP-01 and AP-001 to AP-001. Repeated mentions of the
same ID are fine; comments with multiple distinct AP IDs are marked
ambiguous and excluded from recipe comparisons. Legacy uppercase
non-AP identifiers are still accepted at the start of a note.

Use the recipe filter to limit the whole dashboard. The Recipe experiments
section includes per-recipe rated and total brew counts, mean ratings,
sample standard deviations, min/max ratings, coffee and grinder counts;
a recipe-by-coffee heatmap; a recipe-by-grind-setting heatmap with a
coffee/grinder/preparation-method selector; and a searchable table of
recipe, coffee, grinder, method and setting combinations with median
logged preparation parameters. Ratings use equal weight per rated brew.
Unrated brews count toward sample totals but not rating means. Blank
cells indicate no rated observations, not a rating of zero.

In Brew optimization, choose Recipe ID as the color field to compare
ratings with numeric grind settings, temperature, dose, time, and
other recorded brew measurements. The existing taste-group ranking
also supports recipes. Recipe IDs are categorical: their numbers do
not have a meaningful correlation coefficient. Comparisons are
descriptive; repeat settings with the same bag, grinder, method and
other fixed variables to test an effect. Nonnumeric grind notations
remain available in the recipe variants table and heatmap.

## Beverage yield and retention

The Beverage yield & retention section summarizes brew-level ratios and
mass-balance proxies (sample counts, means, medians, sample standard
deviations, ranges), then shows:

- apparent retention versus numeric grind setting, with a grinder selector;
- beverage recovery by recipe and apparent retention by coffee (mean and
  observed min–max, not confidence intervals);
- water input versus beverage output, with the equal-mass diagonal;
- beverage recovery over time and beverage-to-coffee ratio versus rating.

Calculations use dry coffee dose D, brewing water W and beverage output B,
all in grams. Brew ratio is W/D; beverage-to-coffee ratio is B/D;
beverage recovery is 100 × B/W (%); apparent loss is W−B (g);
apparent retention is (W−B)/D (g/g). The last three are not extraction
yield or direct measurements of absorbed water. They include effects
of evaporation, spillage, dissolved coffee solids and retained liquid.
Recovery and apparent loss do not require a recorded dose. Statistics
are per-brew, not ratios of summed masses; unrated brews are included.

Use the measured beverage before adding bypass water, milk or ice
and record water used for brewing. The export does not identify the
measurement stage. If a brew's measurements are not comparable, add
`#yield-exclude` to its comment. The tag excludes that brew from yield
comparisons, not normal ratings. Positive mass pairs with B > W are
also excluded from recovery and retention; the raw observations remain
visible in the water/output plot, and their measurement basis is shown
in the brew explorer. Missing/invalid mass is not treated as zero.
The beverage/coffee summary can use B and D without W, except for
explicitly flagged brews. The existing logged beverage/dose ratio is
unchanged and may represent a finished drink in the brew explorer.
Native mL-only measurements remain excluded from gram-based analysis;
Excel exports lack units and are assumed to be in grams as before.

The Brew optimization selector includes the three new yield metrics.
The recipe variants table includes eligible-pair counts and median
recovery/retention. All plots respect the dashboard's brew filters.

## Origin maps

The Coffee origins section has a world country choropleth and a Brazil
map. Recorded states are filled; named coffee-growing regions are
marked at representative coordinates, not exact growing-area boundaries.
Both maps use the same color scale, switchable between purchased grams,
allocated bag equivalents, and mean rating (one mean per rated bag).
Purchases and bag equivalents cover the whole saved catalogue, including
unbrewed bags; ratings respect the brew filters.

Each component retains its country, region, and declared percentage.
Complete plausible percentages are used; where partially supplied, the
remaining share is allocated to unspecified components (or an unknown
component). Missing or inconsistent percentages otherwise split equally.
Multiple locations within a component share its weight equally.
A blend's bag rating is attributed to each distinct named origin, not
treated as independent evidence of the individual components' quality.
Unknown or missing locations appear in the tables instead of being
silently reassigned. Missing weights are not included in mass totals.

Country codes use ISO 3166-1; common Portuguese and English aliases are
recognized. Brazilian states and selected coffee-growing regions have
local alias/coordinate mappings in the notebook; extend these mappings
when a new origin is reported. The 1:50m Natural Earth World Atlas
(https://github.com/topojson/world-atlas) basemap is downloaded by Vega
from jsDelivr. Small territories may not be visible at this resolution.
The Brazilian state boundaries are based on IBGE via
https://github.com/henriquemalvar/br-geojson (CC BY 4.0; simplified
`dist/estados.geojson`, snapshot blob d06e54a3a03519ae3fa48fe3d85da6c3558cd47d).
They are adapted to D3 ring winding, rounded to four decimal places,
and embedded in the notebook. No coffee data are sent to either source.

## Tests and browser compatibility

    uv run python -m unittest discover -s tests -v
    uv run marimo check coffee_lab.py --select MW

## Data privacy

Keep backups and Excel exports outside this public repository.
Full backups may contain settings or credentials. The importer
uses only bean, brew, grinder and preparation records. GitHub Pages
runs the dashboard in the browser; coffee data are selected locally.

No real backup is included in the tests or the published dashboard.
