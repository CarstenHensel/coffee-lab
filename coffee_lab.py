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
    import json
    import re
    import zipfile
    import pandas as pd
    import altair as alt
    import marimo as mo

    alt.data_transformers.disable_max_rows()
    return alt, io, json, mo, pd, re, zipfile


@app.cell
def _(mo):
    mo.md(
        """
        # Coffee Lab
        *Beanconqueror · AeroPress · brew analytics*

        Upload a fresh **Beanconqueror backup (.zip or .json)** or **Excel export
        (.xlsx)** to update the dashboard. Native backups are recommended because
        they include bag opening dates and additional bean metadata.

        Files are read, not modified. The backup's settings, credentials, images,
        and other unrelated data are not used. No coffee data are embedded in the notebook.
        Brew filters apply to charts; the bean catalogue includes all saved bags.
        """
    )
    return


@app.cell
def _(mo):
    upload = mo.ui.file(
        filetypes=[".zip", ".json", ".xlsx"], kind="area", label="Beanconqueror backup or Excel export"
    )
    timezone_picker = mo.ui.dropdown(
        options=["America/Sao_Paulo", "Europe/Berlin", "UTC"],
        value="America/Sao_Paulo",
        label="Time zone for native backup dates",
    )
    mo.vstack([upload, timezone_picker])
    return timezone_picker, upload


@app.cell
def _(io, json, pd, re, zipfile):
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

    def elevation_metres(value):
        """Parse a positive elevation in metres, or the midpoint of a stated range.

        Accept common thousands separators and optional m / masl notation.
        Reject unrecognized units, open-ended ranges and ambiguous free text.
        """
        if pd.isna(value):
            return None
        text = str(value).strip().lower().replace("\u00a0", " ").replace("\u202f", " ")
        parts = re.split(r"\s*(?:[-–—]|\bto\b)\s*", text)
        if not 1 <= len(parts) <= 2:
            return None
        values = []
        for part in parts:
            part = re.sub(r"\s*(?:m\.?\s*a\.?\s*s\.?\s*l\.?|metres?|meters?|metros?|m)\s*$", "", part).strip()
            if re.fullmatch(r"\d{1,3}(?:[ ,. ]\d{3})+", part):
                part = re.sub(r"[ ,.]", "", part)
            elif re.fullmatch(r"\d+(?:[.,]\d+)?", part):
                part = part.replace(",", ".")
            else:
                return None
            number = float(part)
            if not 0 < number <= 9000:
                return None
            values.append(number)
        if len(values) == 2 and values[1] < values[0]:
            return None
        return sum(values) / len(values)

    def certification(value):
        """Interpret explicitly entered status or certification name, not absence."""
        if pd.isna(value):
            return None
        text = str(value).strip().casefold()
        if text in {"", "-", "unknown", "not recorded", "not specified", "n/a", "na", "nan",
                    "not known", "desconhecido", "não informado", "nao informado", "unspecified", "not applicable", "not available", "not disclosed", "not sure", "não sei", "nao sei", "?"}:
            return None
        if text in {"no", "não", "nao", "none", "false", "0", "0.0", "uncertified", "not certified",
                    "no certification", "no certificate", "no certifications", "sem certificação", "sem certificacao"}:
            return "No"
        # Nonempty named certification is a recorded claim, not independent verification.
        return "Yes"

    def detailed_origins(beans):
        """Preserve component-level origin data and derive conservative bag summaries."""
        component_columns = {}
        for column in beans.columns:
            match = re.fullmatch(r"(\d+)\. (.+)", str(column))
            if match:
                component_columns.setdefault(int(match[1]), {})[match[2]] = column

        rows = []
        for _, row in beans.iterrows():
            components = []
            for _, fields in sorted(component_columns.items()):
                info = {field: row.get(column) for field, column in fields.items()}
                # Repeated empty Excel columns do not represent extra blend components.
                meaningful = False
                for field, value in info.items():
                    if field == "Bean certification":
                        meaningful |= certification(value) is not None
                    elif not pd.isna(value):
                        meaningful |= str(value).strip().casefold() not in {
                            "", "-", "unknown", "none", "nan", "n/a", "0", "0.0"
                        }
                if meaningful:
                    components.append(info)
            mix = row.get("Blend")
            is_blend = not pd.isna(mix) and str(mix).strip().casefold() == "blend"
            # A quantitative elevation for a blend would need actual component weights
            # and representative elevations. Retain raw text but don't invent a mean.
            elevation = None
            if len(components) == 1 and not is_blend:
                elevation = elevation_metres(components[0].get("Elevation"))

            statuses = [certification(info.get("Bean certification")) for info in components]
            recorded = [status for status in statuses if status is not None]
            if not recorded:
                status = None
            elif len(recorded) != len(statuses) or (is_blend and len(components) < 2):
                status = "Partial / unknown"
            elif len(set(recorded)) > 1:
                status = "Mixed"
            else:
                status = recorded[0]
            cert_names = [
                str(info["Bean certification"]).strip()
                for info in components if certification(info.get("Bean certification")) is not None
            ]
            rows.append({
                "elevation_m": elevation,
                "certification_status": status,
                "certification_raw": " / ".join(dict.fromkeys(cert_names)) or None,
            })
        return pd.DataFrame(rows, index=beans.index, columns=[
            "elevation_m", "certification_status", "certification_raw"
        ])

    def native_frames(contents, filename, timezone):
        """Adapt native backup records to the same fields used for Excel.

        Only BEANS, BREWS, MILL and PREPARATION are read for analysis. Never
        extract archive members to disk or use the backup's SETTINGS.
        """
        if filename.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(contents)) as archive:
                members = [
                    member for member in archive.infolist()
                    if not member.is_dir()
                    and member.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "beanconqueror.json"
                ]
                if len(members) != 1:
                    raise ValueError("Expected exactly one Beanconqueror.json in the backup ZIP.")
                if members[0].file_size > 50_000_000:
                    raise ValueError("The JSON database exceeds the 50 MB import limit.")
                contents = archive.read(members[0])
        if len(contents) > 50_000_000:
            raise ValueError("The JSON database exceeds the 50 MB import limit.")
        backup = json.loads(contents.decode("utf-8-sig"))
        if not isinstance(backup, dict):
            raise ValueError("Expected a Beanconqueror JSON database.")
        for key in ("BEANS", "BREWS"):
            if key not in backup or not isinstance(backup[key], list):
                raise ValueError(f"Expected a {key} record list in the native backup.")

        def records(key):
            values = backup.get(key, [])
            if not isinstance(values, list) or any(not isinstance(v, dict) for v in values):
                raise ValueError(f"Invalid {key} record list.")
            return values

        def identifier(record):
            config = record.get("config") or {}
            return config.get("uuid")

        def local_date(value):
            # ISO timestamps represent instants; date-only / naive values are
            # already local calendar dates in older exports.
            if not value:
                return pd.NaT
            try:
                ts = pd.Timestamp(value)
                return ts.tz_convert(timezone).tz_localize(None) if ts.tzinfo else ts
            except (ValueError, TypeError, OverflowError):
                return pd.NaT

        def brew_date(record):
            stamp = (record.get("config") or {}).get("unix_timestamp")
            try:
                if stamp is None or float(stamp) <= 0:
                    return pd.NaT
                return pd.to_datetime(float(stamp), unit="s", utc=True).tz_convert(timezone).tz_localize(None)
            except (ValueError, TypeError, OverflowError):
                return pd.NaT

        def mass(record, quantity, unit):
            # Do not silently interpret a measured volume (mL) as mass (g).
            return record.get(quantity) if str(record.get(unit, "")).lower() in {"gr", "g"} else None

        def duration(record):
            try:
                return float(record.get("brew_time") or 0) + float(record.get("brew_time_milliseconds") or 0) / 1000
            except (ValueError, TypeError):
                return None

        bean_records = records("BEANS")
        bean_by_id = {identifier(b): b for b in bean_records if identifier(b)}
        mill_by_id = {identifier(m): m.get("name") for m in records("MILL") if identifier(m)}
        method_by_id = {identifier(m): m.get("name") for m in records("PREPARATION") if identifier(m)}

        bean_rows = []
        for bean in bean_records:
            row = {
                "Bean Id": identifier(bean),
                "Name": bean.get("name"),
                "Roaster": bean.get("roaster"),
                "Roast date": local_date(bean.get("roastingDate")),
                "Degree of Roast": bean.get("roast_range"),
                "Blend": bean.get("beanMix"),
                "Weight": bean.get("weight"),
                "Cost": bean.get("cost"),
                "Open date": local_date(bean.get("openDate")),
                "Purchase date": local_date(bean.get("buyDate")),
                "Frozen date": local_date(bean.get("frozenDate")),
                "Thawed date": local_date(bean.get("unfrozenDate")),
                "Best before date": local_date(bean.get("bestDate")),
                "CO2e kg/kg": bean.get("co2e_kg"),
            }
            for i, info in enumerate(bean.get("bean_information") or [], start=1):
                if isinstance(info, dict):
                    for source, target in [
                        ("country", "Country"), ("region", "Region"), ("processing", "Processing"),
                        ("farm", "Farm"), ("farmer", "Farmer"), ("variety", "Variety"),
                        ("elevation", "Elevation"), ("certification", "Bean certification"),
                        ("percentage", "Percentage"),
                    ]:
                        row[f"{i}. {target}"] = info.get(source)
            bean_rows.append(row)
        beans = pd.DataFrame(bean_rows) if bean_rows else pd.DataFrame(columns=["Bean Id"])

        brew_rows = []
        for brew in records("BREWS"):
            bean = bean_by_id.get(brew.get("bean"), {})
            brew_rows.append({
                "Bean Id": brew.get("bean"),
                "Bean Type": bean.get("name"),
                "Preparation method": method_by_id.get(brew.get("method_of_preparation")),
                "Grinder": mill_by_id.get(brew.get("mill")),
                "Creation Date": brew_date(brew),
                "Ground Coffee (gr)": brew.get("grind_weight"),
                "Amount of water": mass(brew, "brew_quantity", "brew_quantity_type"),
                "Beverage quantity": mass(brew, "brew_beverage_quantity", "brew_beverage_quantity_type"),
                "Grind Setting": brew.get("grind_size"),
                "Brew Temperature": brew.get("brew_temperature"),
                "Time": duration(brew),
                "Rating": brew.get("rating"),
                "Notes": brew.get("note"),
                # Matches Beanconqueror Excel export: archived is the bean's finished flag.
                "Archived": bean.get("finished", False),
            })
        raw = pd.DataFrame(brew_rows) if brew_rows else pd.DataFrame(
            columns=["Bean Id", "Creation Date", "Rating"]
        )
        return raw, beans

    def load_export(contents, filename="export.xlsx", timezone="America/Sao_Paulo"):
        """Read either export format, join by immutable bean ID, and normalize units."""
        if filename.lower().endswith((".zip", ".json")):
            raw, beans = native_frames(contents, filename, timezone)
        elif filename.lower().endswith(".xlsx"):
            with pd.ExcelFile(io.BytesIO(contents), engine="openpyxl") as workbook:
                required = {"Brews", "Beans"}
                if not required.issubset(workbook.sheet_names):
                    raise ValueError("Expected sheets Brews and Beans in a Beanconqueror export.")
                raw = pd.read_excel(workbook, sheet_name="Brews")
                beans = pd.read_excel(workbook, sheet_name="Beans")
        else:
            raise ValueError("Choose a .zip, .json, or .xlsx Beanconqueror export.")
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
        # Optional for Excel; available in the native backup.
        opened = next(
            (c for c in ["Open date", "Opened date", "Opening date", "Bag open date", "Open Date"] if c in beans),
            None,
        )
        b["open_date"] = dates(col(beans, opened)) if opened else pd.NaT
        b["purchase_date"] = dates(col(beans, "Purchase date"))
        b["frozen_date"] = dates(col(beans, "Frozen date"))
        b["thawed_date"] = dates(col(beans, "Thawed date"))
        b["best_before_date"] = dates(col(beans, "Best before date"))
        b["co2e_kg"] = numeric(col(beans, "CO2e kg/kg"), positive=True)
        b["country"] = origins(beans, "Country")
        b["region"] = origins(beans, "Region")
        b["processing"] = origins(beans, "Processing")
        b["farm"] = origins(beans, "Farm")
        b["farmer"] = origins(beans, "Farmer")
        b["variety"] = origins(beans, "Variety")
        b["elevation_raw"] = origins(beans, "Elevation")
        detail = detailed_origins(beans)
        b["elevation_m"] = pd.to_numeric(detail["elevation_m"], errors="coerce").astype(float)
        b["certification_status"] = detail["certification_status"].astype("string")
        b["certification_raw"] = detail["certification_raw"].astype("string")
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
        d["bean_age_days"] = calculated_age.where(calculated_age.notna(), d["age_export"].where(d["age_export"] > 0))
        for source, target in [
            ("open_date", "days_open"),
            ("purchase_date", "days_since_purchase"),
            ("thawed_date", "days_since_thaw"),
        ]:
            event = pd.to_datetime(d[source], errors="coerce")
            age = (d["date"].dt.normalize() - event.dt.normalize()).dt.days
            d[target] = age.where(age >= 0)
        d["cost_per_brew"] = d["dose_g"] * d["bag_price"] / d["bag_weight_g"]
        d["co2e_per_brew_g"] = d["dose_g"] * d["co2e_kg"]
        return d.sort_values("date", na_position="last").reset_index(drop=True), b

    def taste_statistics(frame, group, weighting="Equal weight per bag"):
        """Summarize ratings by group, optionally giving each distinct bag equal weight."""
        data = frame.dropna(subset=[group, "rating"])
        data = data.loc[data[group] != "Not recorded"]
        if weighting == "Equal weight per bag":
            data = data.dropna(subset=["bean_id"])
        if data.empty:
            return pd.DataFrame(columns=[group, "mean", "n", "bags", "minimum", "maximum"])
        stats = data.groupby(group, dropna=True).agg(
            mean=("rating", "mean"), n=("rating", "count"),
            bags=("bean_id", "nunique"), minimum=("rating", "min"), maximum=("rating", "max")
        ).reset_index()
        if weighting == "Equal weight per bag":
            per_bag = data.groupby([group, "bean_id"], dropna=True)["rating"].mean()
            group_means = per_bag.groupby(level=0).mean()
            stats["mean"] = stats[group].map(group_means)
        return stats

    return load_export, taste_statistics


@app.cell
def _(load_export, mo, timezone_picker, upload):
    mo.stop(
        not upload.value,
        mo.md("**Start here:** select a Beanconqueror backup or Excel export above. Your charts will appear automatically."),
    )
    try:
        brews, bags = load_export(
            upload.value[0].contents, upload.value[0].name, timezone_picker.value
        )
        _error = None
    except Exception as _exc:
        _error = str(_exc)
        brews, bags = None, None
    mo.stop(_error is not None, mo.md(f"**Could not read export:** {_error}"))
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
    archived_filter = mo.ui.checkbox(value=True, label="Include brews from archived beans")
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
def _(alt, mo, pd, taste_statistics):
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

    def rating_by(frame, group, label, weighting="Equal weight per bag"):
        stats = taste_statistics(frame, group, weighting)
        if stats.empty:
            return empty(f"No rated brews with recorded {label.lower()}.")
        stats["group_label"] = (
            stats[group].astype(str) + " (" + stats["bags"].astype(str)
            + " bags, " + stats["n"].astype(str) + " brews)"
        )
        bars = alt.Chart(stats).mark_bar(color="#B87842", cornerRadiusEnd=4).encode(
            y=alt.Y("group_label:N", title=None, sort="-x"),
            x=alt.X("mean:Q", title="Mean rating / 10", scale=alt.Scale(domain=[0, 10])),
            tooltip=[
                alt.Tooltip(field=group, type="nominal", title=label),
                alt.Tooltip("mean:Q", title="Mean", format=".2f"),
                alt.Tooltip("n:Q", title="Rated brews"),
                alt.Tooltip("bags:Q", title="Distinct bean bags"),
                alt.Tooltip("minimum:Q", title="Min brew rating"),
                alt.Tooltip("maximum:Q", title="Max brew rating"),
            ],
        )
        return mo.vstack([
            bars.properties(width="container", height=max(95, len(stats)*34)),
            mo.md(f"Weighting: {weighting}. Repeated brews of one bag are not independent "
                  "samples of a country, region or certification."),
        ])

    def elevation_plot(frame):
        measured = frame.dropna(subset=["bean_id", "elevation_m", "rating"])
        if measured.empty:
            return empty("No rated single-origin bags with a usable growing elevation.")
        data = measured.groupby("bean_id", dropna=True).agg(
            bean=("bean", "first"), elevation_m=("elevation_m", "first"),
            elevation_raw=("elevation_raw", "first"), mean=("rating", "mean"),
            n=("rating", "count"), country=("country", "first"),
        ).reset_index(drop=True)
        chart = alt.Chart(data).mark_circle(size=95, opacity=0.75).encode(
            x=alt.X("elevation_m:Q", title="Growing elevation (m)", scale=alt.Scale(zero=False)),
            y=alt.Y("mean:Q", title="Mean bag rating / 10", scale=alt.Scale(domain=[0, 10])),
            color=alt.Color("country:N", title="Country"),
            tooltip=[
                alt.Tooltip("bean:N", title="Bean"),
                alt.Tooltip("elevation_raw:N", title="Elevation as logged"),
                alt.Tooltip("elevation_m:Q", title="Elevation used (m)", format=".0f"),
                alt.Tooltip("mean:Q", title="Mean rating", format=".2f"),
                alt.Tooltip("n:Q", title="Rated brews"),
            ],
        ).properties(width="container", height=290).interactive()
        note = f"{len(data)} distinct bean bags · {data['elevation_m'].nunique()} distinct elevations"
        if data["elevation_m"].nunique() < 2:
            note += " — not enough variation for comparison."
        return mo.vstack([chart, mo.md(f"*{note}*")])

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

    return distribution, elevation_plot, empty, fmt, monthly_cost, rating_by, scatter, timeline, weekly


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
        mo.md(
            "## Freshness\nCalendar days since roasting, opening, purchase and thawing. "
            "Native backups include these dates when recorded; missing dates are not inferred. "
            "Age since roasting includes frozen time and is not a measure of effective staling."
        ),
        mo.md("### Since roasting"),
        scatter(selected, "bean_age_days", "Days since roasting"),
        mo.md("### Since opening"),
        scatter(selected, "days_open", "Days since opening"),
        mo.md("### Since purchase"),
        scatter(selected, "days_since_purchase", "Days since purchase"),
        mo.md("### Since thawing"),
        scatter(selected, "days_since_thaw", "Days since thawing"),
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
        "Variety / blend": ("variety", "Variety"),
        "Certification status (as logged)": ("certification_status", "Certification status"),
    }
    taste_picker = mo.ui.dropdown(
        options=list(taste_groups), value="Coffee bean", label="Group ratings by"
    )
    taste_weight = mo.ui.dropdown(
        options=["Equal weight per bag", "Every rated brew"],
        value="Equal weight per bag",
        label="Weight ratings by",
    )
    mo.vstack([
        mo.md("## Personal taste profile"),
        mo.hstack([taste_picker, taste_weight], widths="equal"),
    ])
    return taste_groups, taste_picker, taste_weight


@app.cell
def _(rating_by, selected, taste_groups, taste_picker, taste_weight):
    _group, _label = taste_groups[taste_picker.value]
    rating_by(selected, _group, _label, taste_weight.value)
    return


@app.cell
def _(elevation_plot, mo, selected):
    mo.vstack([
        mo.md("### Rating versus growing elevation"),
        elevation_plot(selected),
        mo.md(
            "One point per bag, showing the mean of its filtered rated brews. Ranges "
            "are represented by their midpoint for a single reported origin, and the "
            "original value remains in the tooltip. Blends and ambiguous elevations are "
            "excluded from the numeric plot. Compare within origin and preparation method "
            "where possible; these are exploratory associations, not causal effects."
        ),
    ])
    return


@app.cell
def _(bags, mo):
    _columns = {
        "bag_name": "Bean", "roaster": "Roaster", "country": "Country",
        "region": "Region", "farm": "Farm", "farmer": "Farmer", "variety": "Variety",
        "processing": "Processing", "elevation_raw": "Elevation as logged",
        "elevation_m": "Elevation for plots (m)", "certification_raw": "Certification as logged",
        "certification_status": "Certification status",
    }
    _catalogue = bags[list(_columns)].rename(columns=_columns).sort_values("Bean")
    mo.vstack([
        mo.md("## Bean catalogue"),
        mo.md(
            "All saved bags, including those not brewed yet. Certification is based on what "
            "you entered, not independently verified. Blank/unknown is missing, not No; "
            "blends can be mixed or partially documented."
        ),
        mo.ui.table(_catalogue, selection=None, page_size=10),
    ])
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
def _(fmt, mo, selected):
    _known = int(selected["co2e_per_brew_g"].count())
    mo.vstack([
        mo.md("## Recorded coffee footprint"),
        mo.md(
            f"Estimated emissions allocated to recorded coffee doses: "
            f"**{fmt(selected['co2e_per_brew_g'].sum(min_count=1), 1, suffix=' g CO₂e')}** "
            f"({_known} of {len(selected)} brews with known bean intensity)."
        ),
        mo.md(
            "Uses the bean's recorded kg CO₂e/kg coffee × dry coffee dose. "
            "It reflects only the boundary of the entered bean estimate, not the whole cup. "
            "Zero/unset values are not interpreted as zero emissions."
        ),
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
        "days_since_purchase": "Days since purchase",
        "days_since_thaw": "Days since thawing",
        "co2e_kg": "Recorded bean intensity (kg CO₂e/kg)",
        "elevation_m": "Usable growing elevation (m)",
        "certification_status": "Certification status (at least partly recorded)",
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
            "when positive. A zero grind setting is retained because zero may be valid. "
            "Native quantities measured in mL or with no unit are excluded from mass-based analysis; "
            "Excel exports lack units, so quantities are assumed to be in grams."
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
        "open_date": "Opened",
        "purchase_date": "Purchased",
        "frozen_date": "Frozen",
        "thawed_date": "Thawed",
        "best_before_date": "Best before",
        "co2e_kg": "kg CO₂e/kg",
        "co2e_per_brew_g": "Allocated g CO₂e",
        "cost_per_brew": "Cost (R$)",
        "notes": "Notes",
    }
    _display = selected.sort_values("date", ascending=False)[list(_table_columns)].rename(
        columns=_table_columns
    ).round({"Water / coffee": 2, "Cost (R$)": 2, "Allocated g CO₂e": 1})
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
