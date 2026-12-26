# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "marimo",
#     "pandas==3.0.2",
#     "openpyxl>=3.1",
#     "altair>=5.4",
# ]
# ///
import marimo

app = marimo.App(width="full")


@app.cell
def _():
    import io
    import re
    import pandas as pd
    import altair as alt
    import marimo as mo

    alt.data_transformers.disable_max_rows()
    return alt, io, mo, pd, re


@app.cell
def _(mo):
    mo.md(
        """
        # Coffee Lab
        *Beanconqueror · AeroPress · brew analytics*

        Upload a fresh **Beanconqueror Excel export (.xlsx)** each time you
        want to update the dashboard. The workbook is read, not modified.
        Filters apply to all sections. No coffee data are embedded in the notebook.
        """
    )
    return


@app.cell
def _(mo):
    upload = mo.ui.file(filetypes=[".xlsx"], kind="area", label="Beanconqueror export")
    upload
    return (upload,)


@app.cell
def _(io, pd, re):
    def col(frame, name, default=None):
        """Get a column, returning aligned missing values if not exported."""
        if name in frame.columns:
            return frame[name]
        return pd.Series(default, index=frame.index, dtype="object")

    def numeric(series, positive=False):
        # Decimal commas occasionally occur in hand-entered text fields.
        parsed = pd.to_numeric(
            series.astype("string").str.strip().str.replace(",", ".", regex=False),
            errors="coerce",
        ).astype(float)
        return parsed.where(parsed > 0) if positive else parsed

    def dates(series):
        return pd.to_datetime(series, errors="coerce", format="mixed")

    def strings(series):
        cleaned = series.astype("string").str.strip()
        return cleaned.mask(
            cleaned.str.lower().isin(["", "-", "unknown", "invalid date", "nan", "none"])
        )

    def seconds(series):
        # Beanconqueror exports numeric time in seconds. Also support HH:MM:SS.
        out = numeric(series)
        for idx, value in series.dropna().items():
            if pd.isna(out.loc[idx]) and ":" in str(value):
                try:
                    parts = [float(p) for p in str(value).split(":")]
                    if len(parts) in (2, 3):
                        out.loc[idx] = sum(p * 60**i for i, p in enumerate(parts[::-1]))
                except (ValueError, TypeError):
                    pass
        return out.where(out > 0)

    def origins(frame, suffix):
        # Preserve all components of a blend instead of silently taking origin 1.
        cols = [
            c for c in frame.columns
            if re.fullmatch(r"\d+\. " + re.escape(suffix), str(c))
        ]
        if not cols:
            return pd.Series(pd.NA, index=frame.index, dtype="string")
        return (
            frame[cols]
            .apply(lambda row: " / ".join(dict.fromkeys(strings(row).dropna())), axis=1)
            .replace("", pd.NA)
            .astype("string")
        )

    def load_export(contents):
        """Read the export, join by immutable bean ID, and normalize units."""
        with pd.ExcelFile(io.BytesIO(contents), engine="openpyxl") as workbook:
            required = {"Brews", "Beans"}
            if not required.issubset(workbook.sheet_names):
                raise ValueError("Expected sheets Brews and Beans in a Beanconqueror export.")
            raw = pd.read_excel(workbook, sheet_name="Brews")
            beans = pd.read_excel(workbook, sheet_name="Beans")
        if "Bean Id" not in raw or "Bean Id" not in beans:
            raise ValueError("The export is missing Bean Id; the brew-to-bean join cannot be made safely.")
        if "Creation Date" not in raw or "Rating" not in raw:
            raise ValueError("The Brews sheet must contain Creation Date and Rating.")

        b = pd.DataFrame(index=beans.index)
        b["bean_id"] = strings(col(beans, "Bean Id"))
        b["bag_name"] = strings(col(beans, "Name"))
        b["roaster"] = strings(col(beans, "Roaster"))
        b["roast_date"] = dates(col(beans, "Roast date"))
        b["roast_level"] = numeric(col(beans, "Degree of Roast"), positive=True)
        b["bag_weight_g"] = numeric(col(beans, "Weight"), positive=True)
        b["bag_price"] = numeric(col(beans, "Cost"), positive=True)
        # Optional in future export versions; absent in the supplied workbook.
        opened = next(
            (c for c in ["Open date", "Opened date", "Opening date", "Bag open date", "Open Date"] if c in beans),
            None,
        )
        b["open_date"] = dates(col(beans, opened)) if opened else pd.NaT
        b["country"] = origins(beans, "Country")
        b["region"] = origins(beans, "Region")
        b["processing"] = origins(beans, "Processing")
        b["price_per_100g"] = 100 * b["bag_price"] / b["bag_weight_g"]
        b = b.dropna(subset=["bean_id"]).drop_duplicates("bean_id", keep="last")

        d = pd.DataFrame(index=raw.index)
        d["bean_id"] = strings(col(raw, "Bean Id"))
        d["bean"] = strings(col(raw, "Bean Type"))
        d["method"] = strings(col(raw, "Preparation method"))
        d["grinder"] = strings(col(raw, "Grinder"))
        d["date"] = dates(col(raw, "Creation Date"))
        d["dose_g"] = numeric(col(raw, "Ground Coffee (gr)"), positive=True)
        d["water_g"] = numeric(col(raw, "Amount of water"), positive=True)
        d["beverage_g"] = numeric(col(raw, "Beverage quantity"), positive=True)
        d["grind_setting"] = numeric(col(raw, "Grind Setting"))
        d["grind_setting_raw"] = strings(col(raw, "Grind Setting"))
        d["temperature_c"] = numeric(col(raw, "Brew Temperature"), positive=True)
        d["brew_time_s"] = seconds(col(raw, "Time"))
        d["rating"] = numeric(col(raw, "Rating")).where(lambda s: s.between(1, 10))
        d["notes"] = strings(col(raw, "Notes"))
        # Optional recipe identifier from a note starting with "AP-01 — ...".
        d["recipe"] = d["notes"].str.extract(r"^([A-Za-z]+-\d+)\b", expand=False)
        d["archived"] = col(raw, "Archived").astype("string").str.lower().isin(["true", "1", "yes"])
        d["age_export"] = numeric(col(raw, "Bean Age"))
        d["water_ratio"] = d["water_g"] / d["dose_g"]
        d["beverage_ratio"] = d["beverage_g"] / d["dose_g"]
        d = d.merge(b, on="bean_id", how="left", validate="many_to_one")
        d["bean"] = d["bean"].fillna(d["bag_name"]).fillna("Unknown bean")
        for name in ["roaster", "country", "region", "processing", "method", "grinder", "recipe"]:
            d[name] = d[name].fillna("Not recorded")
        d["roast_level_label"] = d["roast_level"].map(
            lambda x: f"{x:g}" if pd.notna(x) else "Not recorded"
        )
        # Calendar days, not rounded 24-hour periods.
        calculated_age = (d["date"].dt.normalize() - d["roast_date"].dt.normalize()).dt.days
        calculated_age = calculated_age.where(calculated_age >= 0)
        d["bean_age_days"] = calculated_age.combine_first(d["age_export"].where(d["age_export"] > 0))
        opened_date = pd.to_datetime(d["open_date"], errors="coerce")
        d["days_open"] = (d["date"].dt.normalize() - opened_date.dt.normalize()).dt.days
        d["days_open"] = d["days_open"].where(d["days_open"] >= 0)
        d["cost_per_brew"] = d["dose_g"] * d["bag_price"] / d["bag_weight_g"]
        return d.sort_values("date", na_position="last").reset_index(drop=True), b

    return (load_export,)


@app.cell
def _(load_export, mo, upload):
    mo.stop(
        not upload.value,
        mo.md("**Start here:** select an Excel export above. Your charts will appear automatically."),
    )
    try:
        brews, bags = load_export(upload.value[0].contents)
        _error = None
    except Exception as _exc:
        _error = str(_exc)
        brews, bags = None, None
    mo.stop(_error is not None, mo.md(f"**Could not read workbook:** {_error}"))
    mo.md(
        f"Loaded **{len(brews)} brews** and **{len(bags)} bean records** "
        f"from `{upload.value[0].name}`."
    )
    return bags, brews


@app.cell
def _(brews, mo):
    bean_filter = mo.ui.multiselect(
        options=sorted(brews["bean"].unique().tolist()), label="Coffee beans"
    )
    method_filter = mo.ui.multiselect(
        options=sorted(brews["method"].unique().tolist()), label="Preparation methods"
    )
    grinder_filter = mo.ui.multiselect(
        options=sorted(brews["grinder"].unique().tolist()), label="Grinders"
    )
    recipe_filter = mo.ui.multiselect(
        options=sorted(brews["recipe"].unique().tolist()), label="Recipes"
    )
    period_filter = mo.ui.dropdown(
        options=["All dates", "Last 7 days of data", "Last 30 days of data", "Last 90 days of data"],
        value="All dates",
        label="Period",
    )
    archived_filter = mo.ui.checkbox(value=False, label="Include archived brews")
    mo.vstack([
        mo.md("## Filters\nLeave a multi-select empty to include all values."),
        mo.hstack([bean_filter, method_filter, grinder_filter], widths="equal", gap=1),
        mo.hstack([recipe_filter, period_filter, archived_filter], widths="equal", gap=1),
    ])
    return archived_filter, bean_filter, grinder_filter, method_filter, period_filter, recipe_filter


@app.cell
def _(archived_filter, bean_filter, brews, grinder_filter, method_filter, pd, period_filter, recipe_filter):
    selected = brews.copy()
    if not archived_filter.value:
        selected = selected.loc[~selected["archived"]]
    for _column, _widget in [
        ("bean", bean_filter),
        ("method", method_filter),
        ("grinder", grinder_filter),
        ("recipe", recipe_filter),
    ]:
        if _widget.value:
            selected = selected.loc[selected[_column].isin(_widget.value)]
    _days = {
        "Last 7 days of data": 7, "Last 30 days of data": 30, "Last 90 days of data": 90
    }.get(period_filter.value)
    if _days is not None:
        _end = brews["date"].max().normalize() if brews["date"].notna().any() else pd.NaT
        selected = selected.loc[selected["date"].dt.normalize() >= _end - pd.Timedelta(days=_days - 1)]
    return (selected,)


@app.cell
def _(alt, mo, pd):
    def fmt(value, digits=1, prefix="", suffix=""):
        return "—" if pd.isna(value) else f"{prefix}{value:,.{digits}f}{suffix}"

    def empty(message):
        return mo.md(f"*{message}*")

    def scatter(frame, x, label, color="bean"):
        fields = list(dict.fromkeys(["bean", "date", "method", "grinder", x, "rating", color]))
        plot = frame[fields].dropna(subset=[x, "rating"]).copy()
        if plot.empty:
            return empty(f"No rated brews with a recorded {label.lower()}.")
        tooltip = [
            alt.Tooltip("bean:N", title="Bean"),
            alt.Tooltip("date:T", title="Brewed", format="%d %b %Y %H:%M"),
            alt.Tooltip("method:N", title="Method"),
            alt.Tooltip("grinder:N", title="Grinder"),
            alt.Tooltip(field=x, type="quantitative", title=label, format=".2f"),
            alt.Tooltip("rating:Q", title="Rating", format=".1f"),
        ]
        dots = (
            alt.Chart(plot)
            .mark_circle(size=85, opacity=0.65, stroke="white", strokeWidth=0.6)
            .encode(
                x=alt.X(field=x, type="quantitative", title=label, scale=alt.Scale(zero=False)),
                y=alt.Y("rating:Q", title="Rating / 10", scale=alt.Scale(domain=[0, 10])),
                color=alt.Color(field=color, type="nominal", title="Bean" if color == "bean" else color),
                tooltip=tooltip,
            )
            .properties(width="container", height=290)
            .interactive()
        )
        # Don't fit a trend to sparse/heterogeneous data.
        note = f"{len(plot)} rated brews · {plot[x].nunique()} distinct values"
        if plot[x].nunique() < 2:
            note += " — not enough variation to infer an optimum."
        return mo.vstack([dots, mo.md(f"*{note}*")])

    def rating_by(frame, group, label):
        data = frame.loc[frame[group] != "Not recorded"].dropna(subset=[group, "rating"])
        if data.empty:
            return empty(f"No rated brews with recorded {label.lower()}.")
        stats = data.groupby(group, dropna=True)["rating"].agg(
            mean="mean", n="count", minimum="min", maximum="max"
        ).reset_index()
        stats["group_label"] = stats[group].astype(str) + " (n=" + stats["n"].astype(str) + ")"
        bars = alt.Chart(stats).mark_bar(color="#B87842", cornerRadiusEnd=4).encode(
            y=alt.Y("group_label:N", title=None, sort="-x"),
            x=alt.X("mean:Q", title="Mean rating / 10", scale=alt.Scale(domain=[0, 10])),
            tooltip=[
                alt.Tooltip(field=group, type="nominal", title=label),
                alt.Tooltip("mean:Q", title="Mean", format=".2f"),
                alt.Tooltip("n:Q", title="Rated brews"),
                alt.Tooltip("minimum:Q", title="Min"),
                alt.Tooltip("maximum:Q", title="Max"),
            ],
        )
        return mo.vstack([
            bars.properties(width="container", height=max(95, len(stats)*34)),
            mo.md("Hover for sample counts and ranges; a high average based on one brew is not strong evidence."),
        ])

    def weekly(frame):
        x = frame.dropna(subset=["date"]).copy()
        if x.empty:
            return empty("No valid brew dates.")
        x["week"] = x["date"].dt.to_period("W-SUN").dt.start_time
        groups = x.groupby("week").agg(
            brew_count=("date", "size"),
            coffee_g=("dose_g", lambda values: values.sum(min_count=1)),
        ).reset_index()
        bars = alt.Chart(groups).mark_bar(color="#799680", size=22).encode(
            x=alt.X("week:T", title="Week starting", axis=alt.Axis(format="%d %b %Y", labelAngle=-30)),
            y=alt.Y("coffee_g:Q", title="Ground coffee (g)"),
            tooltip=[
                alt.Tooltip("week:T", title="Week", format="%d %b %Y"),
                alt.Tooltip("brew_count:Q", title="Brews"),
                alt.Tooltip("coffee_g:Q", title="Coffee (g)", format=".1f"),
            ],
        ).properties(width="container", height=230)
        return bars

    def timeline(frame):
        plot = frame[["date", "rating", "bean"]].dropna(subset=["date", "rating"])
        if plot.empty:
            return empty("No rated brews with a valid date.")
        return alt.Chart(plot).mark_circle(size=85, opacity=0.75).encode(
            x=alt.X("date:T", title="Brew date"),
            y=alt.Y("rating:Q", title="Rating / 10", scale=alt.Scale(domain=[0, 10])),
            color=alt.Color("bean:N", title="Bean"),
            tooltip=[
                alt.Tooltip("date:T", format="%d %b %Y %H:%M", title="Brewed"),
                alt.Tooltip("bean:N", title="Bean"),
                alt.Tooltip("rating:Q", title="Rating"),
            ],
        ).properties(width="container", height=240).interactive()

    def distribution(frame):
        data = frame[["rating"]].dropna(subset=["rating"])
        if data.empty:
            return empty("No ratings recorded.")
        return alt.Chart(data).mark_bar(color="#B87842").encode(
            x=alt.X("rating:O", title="Rating", sort="ascending"),
            y=alt.Y("count()", title="Number of rated brews"),
            tooltip=[alt.Tooltip("count()", title="Brews")],
        ).properties(width="container", height=230)

    def monthly_cost(frame):
        data = frame.dropna(subset=["date", "cost_per_brew"]).copy()
        if data.empty:
            return empty("No cost data: record both bag weight and purchase price.")
        data["month"] = data["date"].dt.to_period("M").dt.start_time
        stats = data.groupby("month")["cost_per_brew"].agg(estimated_cost="sum", n="count").reset_index()
        return alt.Chart(stats).mark_bar(color="#799680", size=25).encode(
            x=alt.X("month:T", title="Month", axis=alt.Axis(format="%b %Y")),
            y=alt.Y("estimated_cost:Q", title="Estimated bean usage cost (R$)"),
            tooltip=[
                alt.Tooltip("month:T", title="Month", format="%b %Y"),
                alt.Tooltip("estimated_cost:Q", title="Cost (R$)", format=".2f"),
                alt.Tooltip("n:Q", title="Brews with known cost"),
            ],
        ).properties(width="container", height=230)

    return distribution, empty, fmt, monthly_cost, rating_by, scatter, timeline, weekly


@app.cell
def _(fmt, mo, selected):
    _n = len(selected)
    _rated = selected["rating"].count()
    _known_cost = selected["cost_per_brew"].count()
    mo.vstack([
        mo.md("## Overview"),
        mo.hstack([
            mo.md(f"### {_n}\nBrews"),
            mo.md(f"### {fmt(selected['rating'].mean())}\nMean rating · {_rated} rated"),
            mo.md(f"### {fmt(selected['dose_g'].sum(min_count=1), suffix=' g')}\nCoffee used"),
            mo.md(f"### {fmt(selected['cost_per_brew'].mean(), 2, 'R$ ')}\nMean bean cost · {_known_cost} known"),
        ], widths="equal"),
        mo.md(f"**{_n}** matching brews. Missing measurements and unrated brews are ignored in averages."),
    ])
    return


@app.cell
def _(distribution, mo, selected, timeline, weekly):
    mo.vstack([
        mo.md("### Ratings over time"),
        timeline(selected),
        mo.md("### Weekly coffee consumption"),
        weekly(selected),
        mo.md("### Rating distribution"),
        distribution(selected),
    ])
    return


@app.cell
def _(mo):
    parameters = {
        "Grind setting": ("grind_setting", "Grind setting (as logged)"),
        "Water-to-coffee ratio": ("water_ratio", "Water / dry coffee (g/g)"),
        "Water temperature": ("temperature_c", "Temperature (°C)"),
        "Logged brew time": ("brew_time_s", "Logged brew time (s)"),
        "Coffee dose": ("dose_g", "Dry coffee (g)"),
        "Water amount": ("water_g", "Water (g)"),
        "Beverage-to-coffee ratio": ("beverage_ratio", "Beverage / dry coffee (g/g)"),
    }
    parameter_picker = mo.ui.dropdown(
        options=list(parameters), value="Grind setting", label="Brew parameter"
    )
    mo.vstack([
        mo.md("## Brew optimization\nExplore rating vs. one variable; filter to one bean, method, grinder and recipe for a meaningful comparison."),
        parameter_picker,
    ])
    return parameter_picker, parameters


@app.cell
def _(parameter_picker, parameters, scatter, selected):
    _x, _title = parameters[parameter_picker.value]
    scatter(selected, _x, _title)
    return


@app.cell
def _(mo, scatter, selected):
    mo.vstack([
        mo.md("## Freshness\nCalendar days since roasting or opening. Opening dates are not present in all export versions."),
        mo.md("### Since roasting"),
        scatter(selected, "bean_age_days", "Days since roasting"),
        mo.md("### Since opening"),
        scatter(selected, "days_open", "Days since opening"),
    ])
    return


@app.cell
def _(mo):
    taste_groups = {
        "Coffee bean": ("bean", "Coffee bean"),
        "Roaster": ("roaster", "Roaster"),
        "Roast level (app's numeric scale)": ("roast_level_label", "Roast level"),
        "Country / blend": ("country", "Country"),
        "Region / blend": ("region", "Region"),
        "Processing / blend": ("processing", "Processing method"),
    }
    taste_picker = mo.ui.dropdown(
        options=list(taste_groups), value="Coffee bean", label="Group ratings by"
    )
    mo.vstack([
        mo.md("## Personal taste profile"),
        taste_picker,
    ])
    return taste_groups, taste_picker


@app.cell
def _(rating_by, selected, taste_groups, taste_picker):
    _group, _label = taste_groups[taste_picker.value]
    rating_by(selected, _group, _label)
    return


@app.cell
def _(fmt, mo, monthly_cost, scatter, selected):
    _known = int(selected["cost_per_brew"].count())
    mo.vstack([
        mo.md("## Economics"),
        mo.md(
            f"Estimated coffee bean usage cost for recorded brews: "
            f"**{fmt(selected['cost_per_brew'].sum(min_count=1), 2, 'R$ ')}** "
            f"({_known} of {len(selected)} brews have cost data)."
        ),
        monthly_cost(selected),
        mo.md("### Price versus rating"),
        scatter(selected, "price_per_100g", "Bag price per 100 g (R$)"),
        mo.md("Assumes export prices are in BRL. Usage cost is dose × bag price / bag weight; "
              "it excludes water, filters, shipping (unless included in bag cost) and equipment. "
              "It is not the same as money spent purchasing bags."),
    ])
    return


@app.cell
def _(fmt, mo, pd, selected):
    _fields = {
        "rating": "Rating",
        "grind_setting": "Numeric grind setting",
        "dose_g": "Coffee dose (g)",
        "water_g": "Water (g)",
        "temperature_c": "Temperature (°C)",
        "brew_time_s": "Logged brew time (s)",
        "beverage_g": "Beverage (g)",
        "bean_age_days": "Days since roasting",
        "days_open": "Days since opening",
        "price_per_100g": "Price per 100 g",
        "cost_per_brew": "Estimated bean cost",
    }
    _rows = [
        {
            "Field": label,
            "Recorded": int(selected[field].notna().sum()),
            "Missing": int(selected[field].isna().sum()),
            "Coverage": fmt(100 * selected[field].notna().mean(), 0, suffix="%") if len(selected) else "—",
        }
        for field, label in _fields.items()
    ]
    mo.vstack([
        mo.md("## Data quality"),
        mo.ui.table(pd.DataFrame(_rows), selection=None, pagination=False),
        mo.md(
            "Zero temperature, water, dose, beverage yield and brew time are treated as unrecorded. "
            "Ratings outside 1–10 (including zero) are treated as unrecorded. "
            "A roast date is preferred for freshness; the exported Bean Age is used as a fallback "
            "when positive. A zero grind setting is retained because zero may be valid."
        ),
    ])
    return


@app.cell
def _(mo, selected):
    _table_columns = {
        "date": "Brew date",
        "bean": "Bean",
        "method": "Method",
        "grinder": "Grinder",
        "recipe": "Recipe",
        "grind_setting_raw": "Grind setting",
        "dose_g": "Dose (g)",
        "water_g": "Water (g)",
        "water_ratio": "Water / coffee",
        "temperature_c": "Temp (°C)",
        "brew_time_s": "Time (s)",
        "rating": "Rating",
        "bean_age_days": "Roast age (d)",
        "days_open": "Open age (d)",
        "cost_per_brew": "Cost (R$)",
        "notes": "Notes",
    }
    _display = selected.sort_values("date", ascending=False)[list(_table_columns)].rename(
        columns=_table_columns
    ).round({"Water / coffee": 2, "Cost (R$)": 2})
    mo.vstack([
        mo.md("## Brew explorer"),
        mo.ui.table(_display, selection=None, page_size=10),
        mo.md("**Experiment tip:** change one preparation variable at a time and repeat the "
              "same setting several times. Rating differences are not automatically causal, "
              "and averages with very small samples are uncertain."),
    ])
    return


if __name__ == "__main__":
    app.run()
