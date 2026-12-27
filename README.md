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
numeric metres or range midpoints for single reported origins only.
Blends and ambiguous units are excluded from this numerical chart.
Blank or unknown certification is not interpreted as No; named
certifications are recorded claims, not independently verified.

## Tests and browser compatibility

    uv run python -m unittest discover -s tests -v
    uv run marimo check coffee_lab.py --select MW

## Data privacy

Keep backups and Excel exports outside this public repository.
Full backups may contain settings or credentials. The importer
uses only bean, brew, grinder and preparation records. GitHub Pages
runs the dashboard in the browser; coffee data are selected locally.

No real backup is included in the tests or the published dashboard.
