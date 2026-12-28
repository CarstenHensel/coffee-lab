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
