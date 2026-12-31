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

    def beverage_yield_metrics(frame):
        """Calculate comparable mass-balance proxies, without inferring additions."""
        def positive_finite(series):
            return series.where(series.gt(0) & series.lt(float("inf")))

        water = positive_finite(frame["water_g"])
        beverage = positive_finite(frame["beverage_g"])
        dose = positive_finite(frame["dose_g"])
        pair = water.notna() & beverage.notna()
        above = pair & beverage.gt(water)
        excluded = frame["notes"].str.contains(
            r"(?<!\w)#yield-exclude(?![\w-])", case=False, regex=True, na=False
        )
        status = pd.Series("Usable mass pair", index=frame.index, dtype="string")
        status.loc[~pair] = "Missing or invalid mass"
        status.loc[above] = "Output exceeds reported water"
        status.loc[excluded] = "Excluded by comment"
        usable = pair & ~above & ~excluded
        loss = (water - beverage).where(usable)
        return pd.DataFrame({
            "beverage_recovery_pct": (100 * beverage / water).where(usable),
            "apparent_loss_g": loss,
            "apparent_retention_g_per_g": loss / dose,
            "yield_status": status,
        }, index=frame.index)

    def parse_recipe(note):
        """Identify one AP recipe anywhere in a comment, without guessing."""
        if pd.isna(note):
            return None, "No recipe ID"
        text = str(note)
        candidates = re.findall(
            r"(?<![\w-])AP\s*[-‐‑–—]\s*([0-9]+)(?![\w-])",
            text, flags=re.IGNORECASE,
        )
        # AP-1, AP-01 and ap-001 refer to the same recipe. Longer IDs
        # are retained; do not treat the identifier as a number in analysis.
        ids = sorted({"AP-" + (digits.lstrip("0") or "0").zfill(3) for digits in candidates})
        if len(ids) == 1:
            return ids[0], "Recorded"
        if len(ids) > 1:
            return None, "Multiple recipe IDs"

        # Preserve the notebook's support for a different uppercase recipe prefix
        # at the beginning of a comment, but avoid other arbitrary codes
        # elsewhere in tasting notes.
        legacy = re.match(r"^([A-Z]+)-(\d+)\b", text.strip())
        if legacy and legacy.group(1).upper() != "AP":
            return legacy.group(0), "Recorded"
        return None, "No recipe ID"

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

    def geographic_components(beans):
        """Keep paired origin fields and blend percentages from either export."""
        fields = {}
        for column in beans.columns:
            match = re.fullmatch(r"(\d+)\. (.+)", str(column))
            if match:
                fields.setdefault(int(match[1]), {})[match[2]] = column
        rows = []
        for _, row in beans.iterrows():
            components = []
            for _, columns in sorted(fields.items()):
                info = {field: row.get(column) for field, column in columns.items()}
                def clean(value):
                    if pd.isna(value):
                        return None
                    text = str(value).strip()
                    return None if text.casefold() in {"", "-", "unknown", "none", "nan", "n/a", "not recorded", "0", "0.0"} else text
                # Ignore unused blank Excel component slots, but keep components
                # with other metadata or weight and no geographical information.
                if not any(clean(value) is not None for value in info.values()):
                    continue
                components.append({
                    "country": clean(info.get("Country")),
                    "region": clean(info.get("Region")),
                    "percentage": clean(info.get("Percentage")),
                })
            rows.append(components)
        return pd.Series(rows, index=beans.index, dtype="object")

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
            # Parse the recorded elevation independently of the blend flag. A blend
            # can have a single advertised elevation (or the same elevation for all
            # recorded origins). Distinguish this from a verified single-origin
            # measurement, and never invent an average across unequal origins.
            logged_elevations = []
            for info in components:
                value = info.get("Elevation")
                if not pd.isna(value) and str(value).strip().casefold() not in {
                    "", "-", "unknown", "none", "nan", "n/a", "not recorded"
                }:
                    logged_elevations.append(value)
            parsed_elevations = [elevation_metres(value) for value in logged_elevations]
            elevation = None
            if not logged_elevations:
                elevation_basis = "Not recorded"
            elif any(value is None for value in parsed_elevations):
                elevation_basis = "Unparseable or ambiguous"
            elif len(set(parsed_elevations)) > 1:
                elevation_basis = "Different origin elevations"
            else:
                elevation = parsed_elevations[0]
                if len(logged_elevations) < len(components):
                    elevation_basis = "Partial origin coverage"
                elif len(components) > 1:
                    elevation_basis = "Same plotted value across origins"
                elif is_blend:
                    elevation_basis = "Blend: single reported value"
                else:
                    elevation_basis = "Single reported origin"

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
                "elevation_basis": elevation_basis,
                "certification_status": status,
                "certification_raw": " / ".join(dict.fromkeys(cert_names)) or None,
            })
        return pd.DataFrame(rows, index=beans.index, columns=[
            "elevation_m", "elevation_basis", "certification_status", "certification_raw"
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
        b["origin_components"] = geographic_components(beans)
        b["country"] = origins(beans, "Country")
        b["region"] = origins(beans, "Region")
        b["processing"] = origins(beans, "Processing")
        b["farm"] = origins(beans, "Farm")
        b["farmer"] = origins(beans, "Farmer")
        b["variety"] = origins(beans, "Variety")
        b["elevation_raw"] = origins(beans, "Elevation")
        detail = detailed_origins(beans)
        b["elevation_m"] = pd.to_numeric(detail["elevation_m"], errors="coerce").astype(float)
        b["elevation_basis"] = detail["elevation_basis"].astype("string")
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
        recipe_tags = d["notes"].map(parse_recipe)
        d["recipe"] = recipe_tags.map(lambda tag: tag[0]).astype("string")
        d["recipe_status"] = recipe_tags.map(lambda tag: tag[1]).astype("string")
        d["archived"] = col(raw, "Archived").astype("string").str.lower().isin(["true", "1", "yes"])
        d["age_export"] = numeric(col(raw, "Bean Age"))
        d["water_ratio"] = d["water_g"] / d["dose_g"]
        d["beverage_ratio"] = d["beverage_g"] / d["dose_g"]
        d = d.join(beverage_yield_metrics(d))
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
        fields = list(dict.fromkeys(["bean", "date", "method", "grinder", "recipe", x, "rating", color]))
        plot = frame[fields].dropna(subset=[x, "rating"]).copy()
        if plot.empty:
            return empty(f"No rated brews with a recorded {label.lower()}.")
        tooltip = [
            alt.Tooltip("bean:N", title="Bean"),
            alt.Tooltip("date:T", title="Brewed", format="%d %b %Y %H:%M"),
            alt.Tooltip("method:N", title="Method"),
            alt.Tooltip("grinder:N", title="Grinder"),
            alt.Tooltip("recipe:N", title="Recipe"),
            alt.Tooltip(field=x, type="quantitative", title=label, format=".2f"),
            alt.Tooltip("rating:Q", title="Rating", format=".1f"),
        ]
        dots = (
            alt.Chart(plot)
            .mark_circle(size=85, opacity=0.65, stroke="white", strokeWidth=0.6)
            .encode(
                x=alt.X(field=x, type="quantitative", title=label, scale=alt.Scale(zero=False)),
                y=alt.Y("rating:Q", title="Rating / 10", scale=alt.Scale(domain=[0, 10])),
                color=alt.Color(field=color, type="nominal", title={"bean": "Bean", "recipe": "Recipe"}.get(color, color)),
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

    def elevation_plot(frame, include_partial=False):
        measured = frame.dropna(subset=["bean_id", "elevation_m", "rating"])
        if not include_partial:
            measured = measured.loc[measured["elevation_basis"] != "Partial origin coverage"]
        if measured.empty:
            return empty("No rated bags with a usable reported elevation under these filters.")
        data = measured.groupby("bean_id", dropna=True).agg(
            bean=("bean", "first"), elevation_m=("elevation_m", "first"),
            elevation_raw=("elevation_raw", "first"),
            elevation_basis=("elevation_basis", "first"), mean=("rating", "mean"),
            n=("rating", "count"), country=("country", "first"),
        ).reset_index(drop=True)
        chart = alt.Chart(data).mark_point(size=95, filled=True, opacity=0.75).encode(
            x=alt.X("elevation_m:Q", title="Growing elevation (m)", scale=alt.Scale(zero=False)),
            y=alt.Y("mean:Q", title="Mean bag rating / 10", scale=alt.Scale(domain=[0, 10])),
            color=alt.Color("country:N", title="Country"),
            shape=alt.Shape("elevation_basis:N", title="Elevation basis"),
            tooltip=[
                alt.Tooltip("bean:N", title="Bean"),
                alt.Tooltip("elevation_raw:N", title="Elevation as logged"),
                alt.Tooltip("elevation_basis:N", title="Elevation basis"),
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
        "Beverage recovery": ("beverage_recovery_pct", "Beverage recovery (%)"),
        "Apparent loss": ("apparent_loss_g", "Apparent loss (g)"),
        "Apparent retention": ("apparent_retention_g_per_g", "Apparent retention (g/g)"),
    }
    parameter_picker = mo.ui.dropdown(
        options=list(parameters), value="Grind setting", label="Brew parameter"
    )
    parameter_color = mo.ui.dropdown(
        options=["Coffee bean", "Recipe ID"], value="Coffee bean", label="Color by"
    )
    mo.vstack([
        mo.md("## Brew optimization\nExplore rating vs. one variable; filter to one bean, method, grinder and recipe for a meaningful comparison."),
        mo.hstack([parameter_picker, parameter_color], widths="equal"),
    ])
    return parameter_color, parameter_picker, parameters


@app.cell
def _(parameter_color, parameter_picker, parameters, scatter, selected):
    _x, _title = parameters[parameter_picker.value]
    scatter(selected, _x, _title, color="recipe" if parameter_color.value == "Recipe ID" else "bean")
    return


@app.cell
def _(pd):
    def tagged_recipes(frame):
        """Only brews with an unambiguous recipe ID enter recipe comparisons."""
        out = frame.loc[frame["recipe_status"].eq("Recorded")].copy()
        # Preserve nonnumeric grinder notations (e.g. 2.1.0 or 12 + 1).
        # Canonicalize ordinary numeric settings so 42 and 42.0 are one group.
        out["setting"] = out["grind_setting_raw"].fillna("Not recorded")
        numeric = out["grind_setting"].notna()
        out.loc[numeric, "setting"] = out.loc[numeric, "grind_setting"].map(lambda x: f"{x:g}")
        return out

    def recipe_statistics(frame, groups):
        """Per-brew descriptive statistics, including unrated brew counts."""
        def known(values):
            return values.loc[~values.isin(["Not recorded", "Unknown bean"])].nunique()

        return frame.groupby(groups, dropna=False, sort=True).agg(
            brews=("rating", "size"),
            rated=("rating", "count"),
            mean=("rating", "mean"),
            sd=("rating", "std"),
            minimum=("rating", "min"),
            maximum=("rating", "max"),
            beans=("bean", known),
            bags=("bean_id", "nunique"),
            grinders=("grinder", known),
            dose_g=("dose_g", "median"),
            water_ratio=("water_ratio", "median"),
            yield_pairs=("beverage_recovery_pct", "count"),
            recovery=("beverage_recovery_pct", "median"),
            retention=("apparent_retention_g_per_g", "median"),
            temperature_c=("temperature_c", "median"),
            brew_time_s=("brew_time_s", "median"),
        ).reset_index()

    def grind_sort(value):
        try:
            number = float(value)
            if pd.notna(number):
                return (0, number, "")
        except (TypeError, ValueError):
            pass
        return (1, 0, str(value))

    return grind_sort, recipe_statistics, tagged_recipes


@app.cell
def _(alt, grind_sort, mo):
    def recipe_heatmap(stats, horizontal, vertical, horizontal_title, vertical_title):
        data = stats.loc[stats["rated"] > 0].copy()
        if data.empty:
            return mo.md("*No rated brews with this combination.*")
        # Every cell is a mean of rated brews, not an average of recipe IDs.
        data["label"] = data.apply(lambda row: f"{row['mean']:.1f} ({int(row['rated'])})", axis=1)
        x_order = sorted(data[horizontal].unique().tolist(), key=grind_sort) if horizontal == "setting" else "ascending"
        base = alt.Chart(data).encode(
            x=alt.X(field=horizontal, type="nominal", title=horizontal_title, sort=x_order,
                    axis=alt.Axis(labelAngle=-30, labelLimit=125)),
            y=alt.Y(field=vertical, type="nominal", title=vertical_title, sort="ascending",
                    axis=alt.Axis(labelLimit=180)),
            tooltip=[
                alt.Tooltip(field=horizontal, type="nominal", title=horizontal_title),
                alt.Tooltip(field=vertical, type="nominal", title=vertical_title),
                alt.Tooltip("mean:Q", title="Mean rating / 10", format=".2f"),
                alt.Tooltip("rated:Q", title="Rated brews"),
                alt.Tooltip("brews:Q", title="Total brews"),
                alt.Tooltip("bags:Q", title="Distinct bags"),
                alt.Tooltip("sd:Q", title="Rating SD", format=".2f"),
            ],
        )
        rectangles = base.mark_rect(stroke="white", strokeWidth=1).encode(
            color=alt.Color("mean:Q", title="Mean rating / 10", scale=alt.Scale(domain=[1, 10], scheme="viridis"),
                            legend=alt.Legend(orient="bottom"))
        )
        # Keep all observations in the table if the chart has many columns;
        # don't draw illegibly small text on a phone.
        layers = [rectangles]
        if data[horizontal].nunique() <= 6:
            layers.append(base.mark_text(fontSize=11).encode(
                text="label:N",
                color=alt.condition("datum.mean < 5.5", alt.value("white"), alt.value("#172126")),
            ))
        return alt.layer(*layers).properties(width="container", height=max(85, 34*data[vertical].nunique()))

    return (recipe_heatmap,)


@app.cell
def _(mo, recipe_heatmap, recipe_statistics, selected, tagged_recipes):
    recipe_brews = tagged_recipes(selected)
    _total = len(selected)
    _tagged = len(recipe_brews)
    _ambiguous = int(selected["recipe_status"].eq("Multiple recipe IDs").sum())
    _summary = recipe_statistics(recipe_brews, ["recipe"])
    _bean_stats = recipe_statistics(
        recipe_brews.loc[~recipe_brews["bean"].isin(["Unknown bean", "Not recorded"])],
        ["recipe", "bean"]
    )
    _columns = {
        "recipe": "Recipe", "brews": "Brews", "rated": "Rated",
        "mean": "Mean rating", "sd": "Rating SD", "minimum": "Min", "maximum": "Max",
        "beans": "Distinct coffees", "bags": "Distinct bags", "grinders": "Distinct grinders",
    }
    mo.vstack([
        mo.md("## Recipe experiments"),
        mo.md(
            f"**{_tagged} of {_total}** filtered brews have a recognized recipe ID "
            f"· **{_ambiguous}** contain multiple distinct AP IDs and are excluded. "
            "Use one ID per comment, e.g. `AP-001 — grind 42, balanced`. "
            "The ID may appear anywhere in the comment."
        ),
        mo.md("### Recipe overview"),
        mo.ui.table(_summary[list(_columns)].rename(columns=_columns).round({
            "Mean rating": 2, "Rating SD": 2
        }), selection=None, page_size=10) if not _summary.empty else mo.md("*No tagged brews yet.*"),
        mo.md("### Recipe × coffee bean"),
        recipe_heatmap(_bean_stats, "recipe", "bean", "Recipe ID", "Coffee"),
        mo.md(
            "Cells show the mean of rated brews, with the rated count in parentheses. "
            "Each brew has equal weight; unrated brews count toward total brews only. "
            "Rating SD is sample standard deviation and is undefined with one rating. "
            "Recipe IDs are categorical labels, not numeric variables."
        ),
    ])
    return (recipe_brews,)


@app.cell
def _(mo, recipe_brews):
    # Grind clicks only have a meaning for a particular grinder; keep coffee
    # and preparation method fixed as well. Include archived bags if filtered in.
    _known = recipe_brews.loc[
        ~recipe_brews["bean"].isin(["Unknown bean", "Not recorded"])
        & recipe_brews["grinder"].ne("Not recorded")
        & recipe_brews["method"].ne("Not recorded")
    ]
    _groups = _known.groupby(["bean", "grinder", "method"], sort=True).size().sort_values(ascending=False)
    recipe_contexts = {}
    for (_bean, _grinder, _method), _count in _groups.items():
        _label = f"{_bean} · {_grinder} · {_method}"
        # Defensive disambiguation for unusually named coffees/equipment.
        while _label in recipe_contexts:
            _label += " "
        recipe_contexts[_label] = (_bean, _grinder, _method)
    _options = list(recipe_contexts) or ["No complete setups"]
    recipe_context_picker = mo.ui.dropdown(
        options=_options, value=_options[0], label="Coffee · grinder · preparation method"
    )
    mo.vstack([
        mo.md("### Recipe × grind setting"),
        recipe_context_picker,
        mo.md("Choose a coffee, grinder and preparation method to compare recipe-specific grind experiments."),
    ])
    return recipe_context_picker, recipe_contexts


@app.cell
def _(mo, recipe_brews, recipe_context_picker, recipe_contexts, recipe_heatmap, recipe_statistics):
    _context = recipe_contexts.get(recipe_context_picker.value)
    if _context is None:
        _plot = mo.md("*Record the bean, grinder and preparation method to compare grind settings.*")
    else:
        _bean, _grinder, _method = _context
        _focus = recipe_brews.loc[
            recipe_brews["bean"].eq(_bean) & recipe_brews["grinder"].eq(_grinder)
            & recipe_brews["method"].eq(_method) & recipe_brews["setting"].ne("Not recorded")
        ]
        _plot = recipe_heatmap(
            recipe_statistics(_focus, ["recipe", "setting"]),
            "setting", "recipe", "Grind setting (as logged)", "Recipe ID"
        )
    # Keep a flat, fully filterable view of all combinations under global
    # filters, including nonnumeric settings and unrated experiments.
    _variants = recipe_statistics(
        recipe_brews, ["recipe", "bean", "grinder", "method", "setting"]
    )
    _columns = {
        "recipe": "Recipe", "bean": "Coffee", "grinder": "Grinder",
        "method": "Method", "setting": "Grind setting", "brews": "Brews", "rated": "Rated",
        "mean": "Mean rating", "sd": "Rating SD", "bags": "Distinct bags",
        "dose_g": "Median dose (g)", "water_ratio": "Median water/coffee (g/g)",
        "yield_pairs": "Usable yield pairs", "recovery": "Median recovery (%)",
        "retention": "Median retention (g/g)",
        "temperature_c": "Median temperature (°C)", "brew_time_s": "Median brew time (s)",
    }
    mo.vstack([
        _plot,
        mo.md("### Experiment variants"),
        mo.ui.table(
            _variants[list(_columns)].rename(columns=_columns).round({
                "Mean rating": 2, "Rating SD": 2, "Median dose (g)": 1,
                "Median water/coffee (g/g)": 2, "Median temperature (°C)": 1,
                "Median recovery (%)": 1, "Median retention (g/g)": 2,
                "Median brew time (s)": 1,
            }),
            selection=None, page_size=10,
        ) if not _variants.empty else mo.md("*No recipe variants yet.*"),
        mo.md(
            "A setup groups by logged coffee name, grinder and preparation method. "
            "Different bags, temperatures, doses, water additions or other changes may "
            "still confound ratings. Medians summarize recorded values only (mass-based "
            "water ratios exclude native mL-only data). For stronger evidence, keep the "
            "same bag and other settings fixed, repeat each setting, and compare the rated counts."
        ),
    ])
    return


@app.cell
def _(pd):
    def yield_group_statistics(frame, group, metric):
        """Describe the distribution of eligible brew-level measurements."""
        values = frame[[group, metric]].dropna(subset=[group, metric])
        values = values.loc[~values[group].isin(["Not recorded", "Unknown bean"])]
        return values.groupby(group, sort=True)[metric].agg(
            mean="mean", median="median", sd="std", n="count",
            minimum="min", maximum="max",
        ).reset_index()

    def yield_overview(frame):
        """Per-brew means/medians, not ratios of totals or imputed values."""
        beverage_basis = ~frame["yield_status"].isin([
            "Output exceeds reported water", "Excluded by comment",
        ])
        fields = [
            ("Water / coffee (g/g)", frame["water_ratio"]),
            ("Beverage / coffee (g/g)", frame.loc[beverage_basis, "beverage_ratio"]),
            ("Beverage recovery (%)", frame["beverage_recovery_pct"]),
            ("Apparent loss (g)", frame["apparent_loss_g"]),
            ("Apparent retention (g/g)", frame["apparent_retention_g_per_g"]),
        ]
        return pd.DataFrame([
            {
                "Metric": label, "Brews": int(values.count()),
                "Mean": values.mean(), "Median": values.median(), "SD": values.std(),
                "Min": values.min(), "Max": values.max(),
            }
            for label, series in fields
            for values in [series.replace([float("inf"), -float("inf")], float("nan")).dropna()]
        ], columns=["Metric", "Brews", "Mean", "Median", "SD", "Min", "Max"])

    return yield_group_statistics, yield_overview


@app.cell
def _(alt, empty, pd, yield_group_statistics):
    def yield_group_chart(frame, group, metric, label):
        stats = yield_group_statistics(frame, group, metric)
        if stats.empty:
            return empty(f"No eligible measurements with a recorded {'recipe' if group == 'recipe' else 'coffee'}.")
        stats["group_label"] = stats[group].astype(str) + " (n=" + stats["n"].astype(str) + ")"
        base = alt.Chart(stats).encode(
            y=alt.Y("group_label:N", title=None, sort=alt.SortField(field="mean", order="descending")),
            tooltip=[
                alt.Tooltip(field=group, type="nominal", title="Recipe" if group == "recipe" else "Coffee"),
                alt.Tooltip("mean:Q", title="Mean", format=".2f"),
                alt.Tooltip("median:Q", title="Median", format=".2f"),
                alt.Tooltip("sd:Q", title="Sample SD", format=".2f"),
                alt.Tooltip("n:Q", title="Brews"),
                alt.Tooltip("minimum:Q", title="Minimum", format=".2f"),
                alt.Tooltip("maximum:Q", title="Maximum", format=".2f"),
            ],
        )
        scale = alt.Scale(zero=False)
        spans = base.mark_rule(color="#A2A8AC", strokeWidth=3).encode(
            x=alt.X("minimum:Q", title=label, scale=scale), x2="maximum:Q",
        )
        means = base.mark_point(filled=True, color="#B87842", size=100).encode(
            x=alt.X("mean:Q", title=label, scale=scale)
        )
        return (spans + means).properties(width="container", height=max(95, 35*len(stats)))

    def yield_measurement_plot(frame, x, y, x_label, y_label, color="recipe", temporal=False):
        fields = list(dict.fromkeys([
            x, y, color, "recipe", "bean", "grinder", "method", "date", "dose_g",
            "water_g", "beverage_g", "rating", "grind_setting_raw", "temperature_c",
        ]))
        plot = frame[fields].dropna(subset=[x, y]).copy()
        if plot.empty:
            return empty(f"No eligible brews with recorded {x_label.lower()} and {y_label.lower()}.")
        x_encoding = (
            alt.X(field=x, type="temporal", title=x_label, axis=alt.Axis(format="%d %b"))
            if temporal else alt.X(field=x, type="quantitative", title=x_label, scale=alt.Scale(zero=False))
        )
        return alt.Chart(plot).mark_circle(size=85, opacity=0.72, stroke="white", strokeWidth=0.5).encode(
            x=x_encoding,
            y=alt.Y(field=y, type="quantitative", title=y_label, scale=alt.Scale(zero=False)),
            color=alt.Color(field=color, type="nominal", title="Recipe" if color == "recipe" else "Coffee"),
            tooltip=[
                alt.Tooltip("date:T", title="Brewed", format="%d %b %Y %H:%M"),
                alt.Tooltip("bean:N", title="Coffee"),
                alt.Tooltip("recipe:N", title="Recipe"),
                alt.Tooltip("method:N", title="Method"),
                alt.Tooltip("grinder:N", title="Grinder"),
                alt.Tooltip("grind_setting_raw:N", title="Grind setting"),
                alt.Tooltip("dose_g:Q", title="Dose (g)", format=".1f"),
                alt.Tooltip("temperature_c:Q", title="Temperature (°C)", format=".1f"),
                alt.Tooltip("water_g:Q", title="Water (g)", format=".1f"),
                alt.Tooltip("beverage_g:Q", title="Beverage (g)", format=".1f"),
                alt.Tooltip(field=y, type="quantitative", title=y_label, format=".2f"),
            ],
        ).properties(width="container", height=260).interactive()

    def water_balance_plot(frame):
        # Show even flagged pairs (including beverage > water) for diagnosis.
        fields = ["water_g", "beverage_g", "yield_status", "date", "bean", "recipe", "method"]
        data = frame[fields].dropna(subset=["water_g", "beverage_g"]).copy()
        data = data.loc[
            data["water_g"].between(0, float("inf"), inclusive="neither")
            & data["beverage_g"].between(0, float("inf"), inclusive="neither")
        ]
        if data.empty:
            return empty("No brews with both water and beverage mass recorded in grams.")
        maximum = float(data[["water_g", "beverage_g"]].max().max())
        limit = max(maximum*1.05, 1)
        x = alt.X("water_g:Q", title="Water input (g)", scale=alt.Scale(domain=[0, limit]))
        y = alt.Y("beverage_g:Q", title="Beverage output (g)", scale=alt.Scale(domain=[0, limit]))
        diagonal = alt.Chart(pd.DataFrame({"water_g": [0, limit], "beverage_g": [0, limit]})).mark_line(
            color="#999999", strokeDash=[5, 4]
        ).encode(x=x, y=y)
        dots = alt.Chart(data).mark_circle(size=85, opacity=0.78, stroke="white", strokeWidth=0.6).encode(
            x=x, y=y,
            color=alt.Color("yield_status:N", title="Measurement basis", scale=alt.Scale(
                domain=["Usable mass pair", "Output exceeds reported water", "Excluded by comment"],
                range=["#799680", "#D07647", "#7268A6"],
            ), legend=alt.Legend(orient="bottom")),
            tooltip=[
                alt.Tooltip("date:T", title="Brewed", format="%d %b %Y %H:%M"),
                alt.Tooltip("bean:N", title="Coffee"),
                alt.Tooltip("recipe:N", title="Recipe"),
                alt.Tooltip("method:N", title="Method"),
                alt.Tooltip("water_g:Q", title="Water (g)", format=".1f"),
                alt.Tooltip("beverage_g:Q", title="Beverage (g)", format=".1f"),
                alt.Tooltip("yield_status:N", title="Measurement basis"),
            ],
        )
        return (diagonal + dots).properties(width="container", height=300)

    return water_balance_plot, yield_group_chart, yield_measurement_plot


@app.cell
def _(mo, selected, yield_overview):
    _summary = yield_overview(selected)
    _usable = int(selected["yield_status"].eq("Usable mass pair").sum())
    _above = int(selected["yield_status"].eq("Output exceeds reported water").sum())
    _excluded = int(selected["yield_status"].eq("Excluded by comment").sum())
    _missing = int(selected["yield_status"].eq("Missing or invalid mass").sum())
    yield_brews = selected.loc[selected["yield_status"].eq("Usable mass pair")].copy()
    _grinders = yield_brews.loc[
        yield_brews["grinder"].ne("Not recorded") & yield_brews["grind_setting"].notna(),
        "grinder",
    ].value_counts().index.tolist()
    yield_grinder_picker = mo.ui.dropdown(
        options=_grinders or ["No numeric grind data"],
        value=_grinders[0] if _grinders else "No numeric grind data",
        label="Grinder (retention plot)",
    )
    mo.vstack([
        mo.md("## Beverage yield & retention"),
        mo.md(
            f"**{_usable} of {len(selected)}** filtered brews have a usable water/beverage mass pair. "
            f"Missing/invalid mass: **{_missing}** · output exceeds reported water: **{_above}** "
            f"· excluded by comment: **{_excluded}**."
        ),
        mo.ui.table(_summary.round(2), selection=None, pagination=False),
        mo.md(
            "Per-brew statistics: recovery = 100 × beverage / water; apparent loss = water − beverage; "
            "apparent retention = (water − beverage) / dry coffee. SD is the sample standard deviation. "
            "These are mass-balance proxies, not true water retention or extraction yield. "
            "Water / coffee uses all valid input/dose measurements. Beverage / coffee excludes flagged "
            "brews, but can be computed without a recorded water mass."
        ),
        mo.md(
            "For comparable measurements, log water used for brewing and beverage mass immediately after "
            "pressing, before bypass, milk or ice. Coffee Lab cannot infer that measurement stage from "
            "the export. Add `#yield-exclude` to comments for brews with incomparable measurements; "
            "those brews remain in ratings and the raw mass plot. Native mL-only quantities are "
            "not treated as grams."
        ),
        mo.md("### Apparent retention versus grind setting"),
        yield_grinder_picker,
        mo.md("Compare within the same grinder, and use the global coffee, recipe and method filters to hold other conditions fixed."),
    ])
    return yield_brews, yield_grinder_picker


@app.cell
def _(mo, scatter, selected, water_balance_plot, yield_brews, yield_grinder_picker, yield_group_chart, yield_measurement_plot):
    _grind = yield_brews.loc[yield_brews["grinder"].eq(yield_grinder_picker.value)]
    _ratio_data = selected.loc[~selected["yield_status"].isin([
        "Output exceeds reported water", "Excluded by comment",
    ])]
    mo.vstack([
        yield_measurement_plot(
            _grind, "grind_setting", "apparent_retention_g_per_g",
            "Numeric grind setting", "Apparent retention (g/g)", color="recipe",
        ),
        mo.md("### Beverage recovery by recipe"),
        yield_group_chart(yield_brews, "recipe", "beverage_recovery_pct", "Mean beverage recovery (%)"),
        mo.md("### Apparent retention by coffee"),
        yield_group_chart(yield_brews, "bean", "apparent_retention_g_per_g", "Mean apparent retention (g/g)"),
        mo.md("Dots are group means, lines span observed min–max (not confidence intervals), and n counts recorded measurements."),
        mo.md("### Water input versus beverage output"),
        water_balance_plot(selected),
        mo.md("Dashed line: beverage = water. Points above it may reflect additions, measurement conventions or logging errors; they are excluded from recovery/retention summaries."),
        mo.md("### Beverage recovery over time"),
        yield_measurement_plot(
            yield_brews, "date", "beverage_recovery_pct", "Brew date",
            "Beverage recovery (%)", temporal=True,
        ),
        mo.md("### Beverage-to-coffee ratio versus rating"),
        scatter(_ratio_data, "beverage_ratio", "Beverage / dry coffee (g/g)", color="recipe"),
    ])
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
        "Recipe ID": ("recipe", "Recipe"),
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
def _(mo):
    include_partial_elevations = mo.ui.checkbox(
        value=False, label="Include elevations with partial origin coverage"
    )
    mo.vstack([mo.md("### Rating versus growing elevation"), include_partial_elevations])
    return (include_partial_elevations,)


@app.cell
def _(elevation_plot, include_partial_elevations, mo, selected):
    mo.vstack([
        elevation_plot(selected, include_partial=include_partial_elevations.value),
        mo.md(
            "One point per bag, showing the mean of its filtered rated brews. "
            "Ranges use their midpoint. A single reported value for a blend is "
            "included and marked separately; it is not necessarily representative of "
            "all components. Different recorded elevations or ambiguous units cannot "
            "be combined into one point. Partially documented multi-origin bags are "
            "optional. These are exploratory associations, not causal effects."
        ),
    ])
    return


@app.cell
def _(bags, mo):
    _columns = {
        "bag_name": "Bean", "roaster": "Roaster", "country": "Country",
        "region": "Region", "farm": "Farm", "farmer": "Farmer", "variety": "Variety",
        "processing": "Processing", "elevation_raw": "Elevation as logged",
        "elevation_m": "Converted elevation (m)", "elevation_basis": "Elevation basis",
        "certification_raw": "Certification as logged",
        "certification_status": "Certification status",
    }
    _catalogue = bags[list(_columns)].rename(columns=_columns).sort_values("Bean")
    mo.vstack([
        mo.md("## Bean catalogue"),
        mo.md(
            "All saved bags, including those not brewed yet. Certification is based on what "
            "you entered, not independently verified. Blank/unknown is missing, not No; "
            "blends can be mixed or partially documented. The elevation basis explains "
            "whether a value is usable, partially documented, ambiguous, or not recorded."
        ),
        mo.ui.table(_catalogue, selection=None, page_size=10),
    ])
    return


@app.cell
def _(pd, re):
    # ISO 3166-1 identifiers (iso-codes data); aliases below accept common
    # English/Portuguese spellings and country codes. No runtime lookup service.
    def geo_key(value):
        import unicodedata
        text = unicodedata.normalize("NFKD", str(value).casefold())
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
        return " ".join(re.sub(r"[^\w]+", " ", text).split())

    country_codes = {}
    country_names = {}
    for _row in """
        004|AF|AFG|Afghanistan
        008|AL|ALB|Albania
        010|AQ|ATA|Antarctica
        012|DZ|DZA|Algeria
        016|AS|ASM|American Samoa
        020|AD|AND|Andorra
        024|AO|AGO|Angola
        028|AG|ATG|Antigua and Barbuda
        031|AZ|AZE|Azerbaijan
        032|AR|ARG|Argentina
        036|AU|AUS|Australia
        040|AT|AUT|Austria
        044|BS|BHS|Bahamas
        048|BH|BHR|Bahrain
        050|BD|BGD|Bangladesh
        051|AM|ARM|Armenia
        052|BB|BRB|Barbados
        056|BE|BEL|Belgium
        060|BM|BMU|Bermuda
        064|BT|BTN|Bhutan
        068|BO|BOL|Bolivia, Plurinational State of
        070|BA|BIH|Bosnia and Herzegovina
        072|BW|BWA|Botswana
        074|BV|BVT|Bouvet Island
        076|BR|BRA|Brazil
        084|BZ|BLZ|Belize
        086|IO|IOT|British Indian Ocean Territory
        090|SB|SLB|Solomon Islands
        092|VG|VGB|Virgin Islands, British
        096|BN|BRN|Brunei Darussalam
        100|BG|BGR|Bulgaria
        104|MM|MMR|Myanmar
        108|BI|BDI|Burundi
        112|BY|BLR|Belarus
        116|KH|KHM|Cambodia
        120|CM|CMR|Cameroon
        124|CA|CAN|Canada
        132|CV|CPV|Cabo Verde
        136|KY|CYM|Cayman Islands
        140|CF|CAF|Central African Republic
        144|LK|LKA|Sri Lanka
        148|TD|TCD|Chad
        152|CL|CHL|Chile
        156|CN|CHN|China
        158|TW|TWN|Taiwan, Province of China
        162|CX|CXR|Christmas Island
        166|CC|CCK|Cocos (Keeling) Islands
        170|CO|COL|Colombia
        174|KM|COM|Comoros
        175|YT|MYT|Mayotte
        178|CG|COG|Congo
        180|CD|COD|Congo, The Democratic Republic of the
        184|CK|COK|Cook Islands
        188|CR|CRI|Costa Rica
        191|HR|HRV|Croatia
        192|CU|CUB|Cuba
        196|CY|CYP|Cyprus
        203|CZ|CZE|Czechia
        204|BJ|BEN|Benin
        208|DK|DNK|Denmark
        212|DM|DMA|Dominica
        214|DO|DOM|Dominican Republic
        218|EC|ECU|Ecuador
        222|SV|SLV|El Salvador
        226|GQ|GNQ|Equatorial Guinea
        231|ET|ETH|Ethiopia
        232|ER|ERI|Eritrea
        233|EE|EST|Estonia
        234|FO|FRO|Faroe Islands
        238|FK|FLK|Falkland Islands (Malvinas)
        239|GS|SGS|South Georgia and the South Sandwich Islands
        242|FJ|FJI|Fiji
        246|FI|FIN|Finland
        248|AX|ALA|Åland Islands
        250|FR|FRA|France
        254|GF|GUF|French Guiana
        258|PF|PYF|French Polynesia
        260|TF|ATF|French Southern Territories
        262|DJ|DJI|Djibouti
        266|GA|GAB|Gabon
        268|GE|GEO|Georgia
        270|GM|GMB|Gambia
        275|PS|PSE|Palestine, State of
        276|DE|DEU|Germany
        288|GH|GHA|Ghana
        292|GI|GIB|Gibraltar
        296|KI|KIR|Kiribati
        300|GR|GRC|Greece
        304|GL|GRL|Greenland
        308|GD|GRD|Grenada
        312|GP|GLP|Guadeloupe
        316|GU|GUM|Guam
        320|GT|GTM|Guatemala
        324|GN|GIN|Guinea
        328|GY|GUY|Guyana
        332|HT|HTI|Haiti
        334|HM|HMD|Heard Island and McDonald Islands
        336|VA|VAT|Holy See (Vatican City State)
        340|HN|HND|Honduras
        344|HK|HKG|Hong Kong
        348|HU|HUN|Hungary
        352|IS|ISL|Iceland
        356|IN|IND|India
        360|ID|IDN|Indonesia
        364|IR|IRN|Iran, Islamic Republic of
        368|IQ|IRQ|Iraq
        372|IE|IRL|Ireland
        376|IL|ISR|Israel
        380|IT|ITA|Italy
        384|CI|CIV|Côte d'Ivoire
        388|JM|JAM|Jamaica
        392|JP|JPN|Japan
        398|KZ|KAZ|Kazakhstan
        400|JO|JOR|Jordan
        404|KE|KEN|Kenya
        408|KP|PRK|Korea, Democratic People's Republic of
        410|KR|KOR|Korea, Republic of
        414|KW|KWT|Kuwait
        417|KG|KGZ|Kyrgyzstan
        418|LA|LAO|Lao People's Democratic Republic
        422|LB|LBN|Lebanon
        426|LS|LSO|Lesotho
        428|LV|LVA|Latvia
        430|LR|LBR|Liberia
        434|LY|LBY|Libya
        438|LI|LIE|Liechtenstein
        440|LT|LTU|Lithuania
        442|LU|LUX|Luxembourg
        446|MO|MAC|Macao
        450|MG|MDG|Madagascar
        454|MW|MWI|Malawi
        458|MY|MYS|Malaysia
        462|MV|MDV|Maldives
        466|ML|MLI|Mali
        470|MT|MLT|Malta
        474|MQ|MTQ|Martinique
        478|MR|MRT|Mauritania
        480|MU|MUS|Mauritius
        484|MX|MEX|Mexico
        492|MC|MCO|Monaco
        496|MN|MNG|Mongolia
        498|MD|MDA|Moldova, Republic of
        499|ME|MNE|Montenegro
        500|MS|MSR|Montserrat
        504|MA|MAR|Morocco
        508|MZ|MOZ|Mozambique
        512|OM|OMN|Oman
        516|NA|NAM|Namibia
        520|NR|NRU|Nauru
        524|NP|NPL|Nepal
        528|NL|NLD|Netherlands
        531|CW|CUW|Curaçao
        533|AW|ABW|Aruba
        534|SX|SXM|Sint Maarten (Dutch part)
        535|BQ|BES|Bonaire, Sint Eustatius and Saba
        540|NC|NCL|New Caledonia
        548|VU|VUT|Vanuatu
        554|NZ|NZL|New Zealand
        558|NI|NIC|Nicaragua
        562|NE|NER|Niger
        566|NG|NGA|Nigeria
        570|NU|NIU|Niue
        574|NF|NFK|Norfolk Island
        578|NO|NOR|Norway
        580|MP|MNP|Northern Mariana Islands
        581|UM|UMI|United States Minor Outlying Islands
        583|FM|FSM|Micronesia, Federated States of
        584|MH|MHL|Marshall Islands
        585|PW|PLW|Palau
        586|PK|PAK|Pakistan
        591|PA|PAN|Panama
        598|PG|PNG|Papua New Guinea
        600|PY|PRY|Paraguay
        604|PE|PER|Peru
        608|PH|PHL|Philippines
        612|PN|PCN|Pitcairn
        616|PL|POL|Poland
        620|PT|PRT|Portugal
        624|GW|GNB|Guinea-Bissau
        626|TL|TLS|Timor-Leste
        630|PR|PRI|Puerto Rico
        634|QA|QAT|Qatar
        638|RE|REU|Réunion
        642|RO|ROU|Romania
        643|RU|RUS|Russian Federation
        646|RW|RWA|Rwanda
        652|BL|BLM|Saint Barthélemy
        654|SH|SHN|Saint Helena, Ascension and Tristan da Cunha
        659|KN|KNA|Saint Kitts and Nevis
        660|AI|AIA|Anguilla
        662|LC|LCA|Saint Lucia
        663|MF|MAF|Saint Martin (French part)
        666|PM|SPM|Saint Pierre and Miquelon
        670|VC|VCT|Saint Vincent and the Grenadines
        674|SM|SMR|San Marino
        678|ST|STP|Sao Tome and Principe
        682|SA|SAU|Saudi Arabia
        686|SN|SEN|Senegal
        688|RS|SRB|Serbia
        690|SC|SYC|Seychelles
        694|SL|SLE|Sierra Leone
        702|SG|SGP|Singapore
        703|SK|SVK|Slovakia
        704|VN|VNM|Viet Nam
        705|SI|SVN|Slovenia
        706|SO|SOM|Somalia
        710|ZA|ZAF|South Africa
        716|ZW|ZWE|Zimbabwe
        724|ES|ESP|Spain
        728|SS|SSD|South Sudan
        729|SD|SDN|Sudan
        732|EH|ESH|Western Sahara
        740|SR|SUR|Suriname
        744|SJ|SJM|Svalbard and Jan Mayen
        748|SZ|SWZ|Eswatini
        752|SE|SWE|Sweden
        756|CH|CHE|Switzerland
        760|SY|SYR|Syrian Arab Republic
        762|TJ|TJK|Tajikistan
        764|TH|THA|Thailand
        768|TG|TGO|Togo
        772|TK|TKL|Tokelau
        776|TO|TON|Tonga
        780|TT|TTO|Trinidad and Tobago
        784|AE|ARE|United Arab Emirates
        788|TN|TUN|Tunisia
        792|TR|TUR|Türkiye
        795|TM|TKM|Turkmenistan
        796|TC|TCA|Turks and Caicos Islands
        798|TV|TUV|Tuvalu
        800|UG|UGA|Uganda
        804|UA|UKR|Ukraine
        807|MK|MKD|North Macedonia
        818|EG|EGY|Egypt
        826|GB|GBR|United Kingdom
        831|GG|GGY|Guernsey
        832|JE|JEY|Jersey
        833|IM|IMN|Isle of Man
        834|TZ|TZA|Tanzania, United Republic of
        840|US|USA|United States
        850|VI|VIR|Virgin Islands, U.S.
        854|BF|BFA|Burkina Faso
        858|UY|URY|Uruguay
        860|UZ|UZB|Uzbekistan
        862|VE|VEN|Venezuela, Bolivarian Republic of
        876|WF|WLF|Wallis and Futuna
        882|WS|WSM|Samoa
        887|YE|YEM|Yemen
        894|ZM|ZMB|Zambia
    """.strip().splitlines():
        _num, _a2, _a3, _name = _row.strip().split("|")
        country_names[_num] = _name
        for _alias in (_name, _a2, _a3, _num):
            country_codes[geo_key(_alias)] = _num
    # Common coffee origins may be entered in either language.
    for _num, _label, _aliases in [
        ("076", "Brazil", "Brasil"),
        ("170", "Colombia", "Colômbia"),
        ("231", "Ethiopia", "Etiópia"),
        ("404", "Kenya", "Quênia|Quénia"),
        ("704", "Vietnam", "Vietnã|Vietname|Viet Nam"),
        ("360", "Indonesia", "Indonésia"),
        ("356", "India", "Índia"),
        ("484", "Mexico", "México"),
        ("068", "Bolivia", "Bolívia"),
        ("218", "Ecuador", "Equador"),
        ("591", "Panama", "Panamá"),
        ("558", "Nicaragua", "Nicarágua"),
        ("320", "Guatemala", "Guatemala"),
        ("222", "El Salvador", "Salvador"),
        ("834", "Tanzania", "Tanzânia"),
        ("646", "Rwanda", "Ruanda"),
        ("108", "Burundi", "Burúndi"),
        ("887", "Yemen", "Iêmen|Iémen"),
        ("214", "Dominican Republic", "República Dominicana"),
        ("598", "Papua New Guinea", "Papua Nova Guiné"),
        ("180", "DR Congo", "Democratic Republic of the Congo|Congo-Kinshasa|República Democrática do Congo|RDC"),
        ("384", "Côte d’Ivoire", "Ivory Coast|Costa do Marfim"),
        ("626", "Timor-Leste", "East Timor|Timor Leste"),
        ("840", "United States", "USA|Estados Unidos|United States of America"),
        ("826", "United Kingdom", "UK|Reino Unido"),
    ]:
        country_names[_num] = _label
        for _alias in [_label, *_aliases.split("|")]:
            country_codes[geo_key(_alias)] = _num

    # State-level records are colored as polygons. Coffee regions use
    # representative coordinates (not farm locations or exact GI boundaries).
    br_states = {
        "AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas",
        "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal",
        "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
        "MT": "Mato Grosso", "MS": "Mato Grosso do Sul", "MG": "Minas Gerais",
        "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco",
        "PI": "Piauí", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte",
        "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
        "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins",
    }
    br_regions = {
        # Label: (longitude, latitude, aliases separated by |)
        "Apuí": (-59.89, -7.20, "Apui|Apuí Agroflorestal"),
        "Sul de Minas": (-45.43, -21.55, "Sul de Minas Gerais|South Minas|Southern Minas|Sul Mineiro"),
        "Mantiqueira de Minas": (-45.13, -22.12, "Mantiqueira|Serra da Mantiqueira|Carmo de Minas"),
        "Cerrado Mineiro": (-46.99, -18.94, "Cerrado de Minas|Triângulo Mineiro"),
        "Matas de Minas": (-42.03, -20.26, "Zona da Mata|Zona da Mata Mineira"),
        "Chapada de Minas": (-42.54, -17.52, "Chapada Mineira"),
        "Alta Mogiana": (-47.40, -20.54, "Mogiana|Região da Mogiana"),
        "Marília e Garça": (-49.14, -22.21, "Marília|Garça"),
        "Montanhas do Espírito Santo": (-41.06, -20.38, "Montanhas Capixabas|Montanhas do ES"),
        "Conilon Capixaba": (-40.12, -19.39, "Conilon do Espírito Santo|Norte do Espírito Santo|Norte do ES"),
        "Caparaó": (-41.86, -20.43, "Serra do Caparaó"),
        "Chapada Diamantina": (-41.40, -13.02, "Chapada Diamantina Bahia"),
        "Planalto da Bahia": (-40.84, -14.86, "Planalto de Vitória da Conquista|Vitória da Conquista"),
        "Cerrado da Bahia": (-45.77, -12.09, "Oeste da Bahia|Oeste Baiano"),
        "Matas de Rondônia": (-61.45, -11.68, "Robustas Amazônicos|Matas de Rondonia"),
        "Norte Pioneiro do Paraná": (-50.19, -23.16, "Norte Pioneiro|Norte do Paraná"),
        "Costa Atlântica da Bahia": (-39.30, -17.54, "Costa Atlântica|Sul da Bahia"),
        "Vale do Paraíba": (-44.58, -22.70, "Vale do Paraiba"),
    }
    region_aliases = {}
    for _uf, _name in br_states.items():
        for _alias in (_uf, _name):
            region_aliases[geo_key(_alias)] = (_name, _uf, None, None)
    for _name, (_lon, _lat, _aliases) in br_regions.items():
        for _alias in [_name, *_aliases.split("|")]:
            region_aliases[geo_key(_alias)] = (_name, None, _lon, _lat)

    def geo_parts(value, region=False):
        # Slashes, semicolons, newlines, and commas are supported. Treat
        # "Apuí, Amazonas" (or "Apuí (AM)") as a qualified place, not two.
        if not value:
            return [None]
        # Some canonical ISO names themselves contain punctuation.
        known = region_aliases if region else country_codes
        if geo_key(value) in known:
            return [value]
        parts = []
        for part in re.split(r"\s*(?:/|;|\n|\|)\s*", str(value)):
            part = part.strip()
            if region:
                qualified = re.fullmatch(r"(.+?)\s*[,(-]\s*([^,()]+)\)?", part)
                if qualified:
                    first, second = qualified.groups()
                    second_match = region_aliases.get(geo_key(second))
                    first_match = region_aliases.get(geo_key(first))
                    if first_match and first_match[1] is None and second_match and second_match[1]:
                        part = first
            # Do not split known names containing conjunctions (e.g.
            # Trinidad and Tobago or Marília e Garça).
            if geo_key(part) in known:
                parts.append(part)
                continue
            conjunctions = re.split(r"\s+(?:and|e)\s+", part, flags=re.IGNORECASE)
            if len(conjunctions) > 1 and all(geo_key(x) in known for x in conjunctions):
                parts.extend(conjunctions)
            else:
                parts.extend(x.strip() for x in part.split(",") if x.strip())
        return list(dict.fromkeys(parts)) or [None]

    def component_shares(components):
        # Complete, plausible percentages take precedence. If only some
        # are specified, divide the remaining share among unspecified
        # components. Entirely unspecified/inconsistent weights split equally.
        components = list(components) or [{"country": None, "region": None, "percentage": None}]
        shares = []
        for info in components:
            try:
                value = float(str(info.get("percentage")).strip().rstrip("%").replace(",", "."))
                shares.append(value if 0 < value <= 100 else None)
            except (ValueError, TypeError):
                shares.append(None)
        total = sum(x for x in shares if x is not None)
        missing = sum(x is None for x in shares)
        if total > 0 and total < 99.5:
            if missing:
                shares = [(100-total)/missing if x is None else x for x in shares]
            else:
                components.append({"country": None, "region": None, "percentage": None})
                shares.append(100-total)
        elif missing == 0 and 99.5 <= total <= 100.5:
            pass
        else:
            shares = [1.0]*len(components)
        denominator = sum(shares)
        return [(info, share/denominator) for info, share in zip(components, shares)]

    def origin_allocations(bags, selected):
        """One record per bag and origin, conserving the bag's mass at each level."""
        rated = selected.dropna(subset=["bean_id", "rating"]).groupby("bean_id")["rating"].agg(["mean", "count"])
        rows = []
        for bag in bags.itertuples(index=False):
            locations = {}
            def add(level, label, code, uf, lon, lat, share):
                key = (level, label, code, uf, lon, lat)
                locations[key] = locations.get(key, 0.0) + share
            for info, share in component_shares(bag.origin_components):
                countries = {}
                for raw in geo_parts(info.get("country")):
                    code = country_codes.get(geo_key(raw)) if raw else None
                    label = country_names[code] if code else (raw or "Not recorded")
                    countries[(label, code)] = None
                fraction = share / len(countries)
                for label, code in countries:
                    add("Country", label, code, None, None, None, fraction)
                    if code != "076":
                        continue
                    # If a component itself lists multiple countries, the
                    # associated regions cannot be safely paired to Brazil.
                    parts = geo_parts(info.get("region"), region=True) if len(countries) == 1 else [None]
                    regions = {}
                    for raw in parts:
                        region = region_aliases.get(geo_key(raw)) if raw else None
                        regions[region or (raw or "Not recorded", None, None, None)] = None
                    for name, uf, lon, lat in regions:
                        add("Brazil", name, None, uf, lon, lat, fraction/len(regions))
            has_rating = bag.bean_id in rated.index
            rating = rated.at[bag.bean_id, "mean"] if has_rating else None
            brews = int(rated.at[bag.bean_id, "count"]) if has_rating else 0
            for (level, label, code, uf, lon, lat), share in locations.items():
                rows.append({
                    "level": level, "location": label, "country_id": code, "uf": uf,
                    "longitude": lon, "latitude": lat, "bean_id": bag.bean_id,
                    "mass_g": bag.bag_weight_g*share if pd.notna(bag.bag_weight_g) else None,
                    "bag_equiv": share, "rating": rating, "rated_brews": brews,
                    "mapped": code is not None or uf is not None or lon is not None,
                })
        return pd.DataFrame(rows, columns=[
            "level", "location", "country_id", "uf", "longitude", "latitude", "bean_id",
            "mass_g", "bag_equiv", "rating", "rated_brews", "mapped",
        ])

    def origin_summary(allocations, level, metric):
        data = allocations.loc[allocations["level"] == level].copy()
        columns = [
            "location", "country_id", "uf", "longitude", "latitude", "mapped",
            "mass_g", "bag_equiv", "mean_rating", "rated_bags", "rated_brews", "bags", "value",
        ]
        if data.empty:
            return pd.DataFrame(columns=columns)
        stats = data.groupby(["location", "country_id", "uf", "longitude", "latitude", "mapped"], dropna=False).agg(
            mass_g=("mass_g", lambda x: x.sum(min_count=1)),
            bag_equiv=("bag_equiv", "sum"),
            mean_rating=("rating", "mean"),
            rated_bags=("rating", "count"),
            rated_brews=("rated_brews", "sum"),
            bags=("bean_id", "nunique"),
        ).reset_index()
        stats["value"] = stats[{
            "Purchased coffee (g)": "mass_g",
            "Recorded bags (allocated)": "bag_equiv",
            "Mean bag rating / 10": "mean_rating",
        }[metric]]
        return stats.sort_values("value", ascending=False, na_position="last")

    return origin_allocations, origin_summary


@app.cell
def _(alt, json, mo, pd):
    def brazil_boundaries():
        # IBGE simplified territorial meshes via henriquemalvar/br-geojson
        # (CC BY 4.0), snapshot of dist/estados.geojson, rounded to 4 decimal
        # places and reoriented for D3. Embedded so no extra runtime file/package
        # is required by marimo's standalone HTML export.
        import base64
        import zlib
        packed = (
        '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'
        '8x/56hyRqr51WtuTgpIe68nxn10T2XWSXTvZ9ZRdY9l1l12L2fWZXbPZdZxd29n1nokBaSpNmnLzmpqTpfBkqT5ZSlCWOpRkGCV5'
        'SFm60mtaU5b+lKdJZelUWdpVlp71ksOVJXplCWFZ4liWYJbloSXpaq9pbVn6W54ml2TTZUl3WXJelsSXJvslSYFp8uBrjmGSiZgm'
        'LGaJjVkCZJIomSVUpomXSYJmlsiZ5Ht+nhSapY5+IcX0NRM1S1jdys6LkN1Id15ud10WX9lZslQtKduSBIC1ts2OG4myi/54fH+J'
        'xPBJ/y4wJxWqIAoxW/GKZ7v/2neyIx2b8ZnAeuQAa/gUf4vI0j9mbmgW/aiQ/bTjPOnYboI4T1I5w4GxyGpwIZxtZoljse6dXh/b'
        'ZfUZiRnzy4kfY6gMjaXV/RVzm04X+cTVnBQWxssf1o6nMSV+WD86IBxGOztQl0T6/HEVd0ts4xKOsNYioXbbSXG8jCvO22q3uRXS'
        'wNbu0W758VGqfWsQezZmGJljrflJVtU8CarmYFQpfpItpx9qLHZt3xFHZWl2pE5Xju6JV+1yvHeFZ+PKMj13O2F6oxHWrRItMPcP'
        'OqEZvKXD3KHVPw0cMSZaPKf7cRln1eCPeSv3uAxIkdAcp/GSM7phe8W1YnJc6TG+pXYZPBqDmdO0vNJjDuZc2wdYn2eft/pgcBea'
        '6CR+jMLD30xc2S6GSGv2yX7IQ9GyVqHCf9LXV4qe//Sm1Os//fUvf/+/H3/8+cM3qEnx4RdwrRbNjrHTK+gq3H2zfa/BgbTN+jqD'
        'YWUXszUfK8iELS52ZNSHd+TlFMkOm/xQyg6v7JDLDsPs0EwP1+wQTg7r7FBPD/+M1SBhP8hIEhIuhZRzIeNmSDgcEqqHjBHilTci'
        'Y5fIWCgytoqM1SIhv0g5Ml64NDLOjS9wc2QcHhnXR8YJ8sIdknGMpFQkGWNJxmySMaAkRCmvfCoZ70rGz5LxuHyB7+WVFiZjj0lZ'
        'ZhI2mlfWmozdJmfBSdlyEladhHwnoejJmHwyxh+hxZhYcDydajNgRpF27H7Ax9pv0cANuo300zzlwLoti1VmtFNiPDCcLu+O4goX'
        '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'
        'f9meULkXZoduJ2PsAfw+fU+oeWJ+7hYEhIYYD+trbI8d5xWnl8LmX1z5w/0A3CtR8JT7KL9Qzs+1IFlKjTJnCH/s9a0VvH7/oYLX'
        'X//yx3/+4y/fo43+taLS79rT7xLVt1LW95LXr9LYtxLaXyu1fSvJ/cvS3bcS37dS4LeS4V8pLX4rQX4rVX4raf4qfX4rkf6VUuq3'
        'kuu30uyXCu7XQu+XgvC3wvGX+vKGfoUpT3+jxBxRLdtyJRwYMol4M0BUaXYxrzgy4AhKtLApeWHlutW39xqVxZdfLwqJLxYvg01s'
        '0EEnSGLeWs0GPlV3cUObdWazP5u1Xw5uD/bPspyVUQSqhU2U7lFIFlU7C10GPl/Rt2jRdzDrw2+2ve8ZFjYutvDqg6cLEkjvdr4w'
        'cJzB/wZPXmMA+0gyjcNR3VS2htnQ8dlArrdqSAn7MSrXTht6ykUP5nZt2LannXzIQp6obJskGPQttjWOJvJzNi9QtmZygOwrUydy'
        'nrNAs7654jz2Q3MFYNvN/lkRfXFAK1Yij05aGHAilj1KTmFbFuIWCHVa3+6zKiPhNtxG6jSkGuVnDSiuNle/1xfqrpgNFltyWyW6'
        'lYqL2a9XCVzBSuWvCtgL3RdOp9t68lWzxT1mV0QvLB+vp/IH68M9WpWaoqKIAVhBz4r8U9gY1yLMl6zSYHm+rjpAlg+BzauEuA9h'
        'z7wU/O/oa2Uodmsf/hkjZwdIo1E3oPpUeTg8B9E2EDHf3rF3K74iqMTACXMrlkSq/h1Ql5EmQdcH0AUGyl1Jc2L8IHjvmZFDlhP4'
        'WlkVCZkPHOzbUwnkdCwm2wyhDLcMMvvwmBZwDEtkW/WX6hevrAuwmQiS6awp25JywzvmaelLIHj80afdsOX4z6t0laBJ/i2mVfoQ'
        'a3QQYdQsBZf9Sn1Zgq/leFUniDSTNDL51lOxfGaOb7MN8l5rjBvjvyNZWMcz1EVk8A+fmyU9Wxt+w9TtUk2qOwNqEWJJqArgoOq0'
        'oaqlwYGJmQxws/17QSTK0AxJJHVMfS7sVjZBploMWb0lMg5TtuwyaDcy5WYp7q1Nl6bKRPhs/liJGE+D6ftyRuA4eLg7VrhppiYk'
        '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'
        )
        return json.loads(zlib.decompress(base64.b64decode(packed)))

    def origin_map(stats, geography, metric, max_value):
        # Use the same quantitative encoding for polygons and points.
        valid = stats.loc[stats["mapped"] & stats["value"].notna()].copy()
        domain = [0, 10] if metric == "Mean bag rating / 10" else [0, max(max_value, 1)]
        color = alt.Color("value:Q", title=metric, scale=alt.Scale(domain=domain, scheme="viridis"),
                          legend=alt.Legend(orient="bottom"))
        tooltip = [
            alt.Tooltip("location:N", title="Origin"),
            alt.Tooltip("value:Q", title=metric, format=",.2f"),
            alt.Tooltip("bags:Q", title="Distinct recorded bags"),
            alt.Tooltip("rated_bags:Q", title="Rated bags"),
            alt.Tooltip("rated_brews:Q", title="Rated brews"),
        ]
        fields = ["location", "value", "bags", "rated_bags", "rated_brews"]
        if geography == "Country":
            shapes = alt.topo_feature("https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-50m.json", "countries")
            projection = "equalEarth"
            key, lookup_key = "id", "country_id"
            # Antarctica is not useful in a coffee map.
            background = alt.Chart(shapes).transform_filter("datum.id !== '010'")
            polygons = valid[fields + ["country_id"]]
        else:
            shapes = alt.Data(values=brazil_boundaries())
            projection = "mercator"
            key, lookup_key = "properties.sigla", "uf"
            background = alt.Chart(shapes)
            polygons = valid.loc[valid["uf"].notna(), fields + ["uf"]]
        layers = [background.mark_geoshape(fill="#D8DCE0", stroke="white", strokeWidth=0.45)]
        if not polygons.empty:
            layers.append(
                background.transform_lookup(
                    lookup=key, from_=alt.LookupData(polygons, lookup_key, fields)
                ).transform_filter("isValid(datum.value)")
                .mark_geoshape(stroke="white", strokeWidth=0.7)
                .encode(color=color, tooltip=tooltip)
            )
        if geography == "Brazil":
            points = valid.loc[valid["longitude"].notna(), fields + ["longitude", "latitude"]]
            if not points.empty:
                layers.append(
                    alt.Chart(points).mark_circle(size=145, opacity=0.95, stroke="white", strokeWidth=1.3)
                    .encode(longitude="longitude:Q", latitude="latitude:Q", color=color, tooltip=tooltip)
                )
        chart = alt.layer(*layers).project(type=projection).properties(
            width="container", height=340 if geography == "Brazil" else 300
        )
        # A compact table both supports phones and makes unrecognized labels
        # visible instead of silently conflating them with zero.
        table = stats[["location", "value", "bags", "rated_bags", "mapped"]].rename(columns={
            "location": "Origin", "value": metric, "bags": "Bags",
            "rated_bags": "Rated bags", "mapped": "Recognized location",
        }).round({metric: 2})
        notes = []
        if not stats.empty:
            unknown = stats.loc[~stats["mapped"], "location"].tolist()
            if unknown:
                notes.append("Not mapped: " + ", ".join(str(x) for x in unknown) + ".")
            if valid.empty:
                notes.append("No mapped locations with a recorded value for this metric.")
        else:
            notes.append("No origins recorded for this geography.")
        return mo.vstack([
            chart,
            mo.md(" ".join(notes)) if notes else mo.md("Hover or tap a colored location for details."),
            mo.ui.table(table, selection=None, page_size=10) if not table.empty else mo.md(""),
        ])

    return (origin_map,)


@app.cell
def _(mo):
    origin_metric = mo.ui.dropdown(
        options=["Purchased coffee (g)", "Recorded bags (allocated)", "Mean bag rating / 10"],
        value="Purchased coffee (g)", label="Color maps by",
    )
    mo.vstack([
        mo.md("## Coffee origins"),
        origin_metric,
        mo.md(
            "Purchased mass and allocated bag counts use the saved bean catalogue, "
            "including unbrewed bags. Ratings use the filtered brews and average "
            "each bag first. The same bag rating is attributed to each listed origin "
            "(including blends); it is not an independently measured component rating. "
            "Mass/count shares use recorded percentages where plausible, or equal shares "
            "when unavailable. Missing bag weights are excluded from mass sums. "
            "Missing or unrecognized locations remain in the tables. Both maps use "
            "the same color scale."
        ),
    ])
    return (origin_metric,)


@app.cell
def _(bags, origin_allocations, origin_map, origin_metric, origin_summary, mo, selected):
    _allocations = origin_allocations(bags, selected)
    _world = origin_summary(_allocations, "Country", origin_metric.value)
    _brazil = origin_summary(_allocations, "Brazil", origin_metric.value)
    _max_value = max(
        (float(value) for _stats in (_world, _brazil)
         for value in _stats.loc[_stats["mapped"], "value"].dropna()),
        default=1.0,
    )
    mo.vstack([
        mo.md("### World — recorded countries of origin"),
        origin_map(_world, "Country", origin_metric.value, _max_value),
        mo.md("### Brazil — recorded growing regions"),
        origin_map(_brazil, "Brazil", origin_metric.value, _max_value),
        mo.md(
            "Brazilian states are filled when a state is recorded; coffee-growing "
            "regions are shown at approximate representative locations (not farm coordinates "
            "or official geographic-indication boundaries). Grey means no mapped value. "
            "World boundaries: Natural Earth / World Atlas. Brazil boundaries: "
            "[IBGE / br-geojson](https://github.com/henriquemalvar/br-geojson), CC BY 4.0. "
            "The world basemap is fetched from a public CDN; bag data stay in the browser."
        ),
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
        "water_ratio": "Water / coffee (g/g)",
        "beverage_ratio": "Beverage / coffee (g/g)",
        "beverage_recovery_pct": "Usable beverage recovery (%)",
        "apparent_loss_g": "Usable apparent loss (g)",
        "apparent_retention_g_per_g": "Usable apparent retention (g/g)",
        "bean_age_days": "Days since roasting",
        "days_open": "Days since opening",
        "days_since_purchase": "Days since purchase",
        "days_since_thaw": "Days since thawing",
        "co2e_kg": "Recorded bean intensity (kg CO₂e/kg)",
        "elevation_m": "Parsed growing elevation (m)",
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
        "recipe_status": "Recipe ID status",
        "grind_setting_raw": "Grind setting",
        "dose_g": "Dose (g)",
        "water_g": "Water (g)",
        "water_ratio": "Water / coffee",
        "beverage_g": "Beverage (g)",
        "beverage_ratio": "Beverage / coffee",
        "beverage_recovery_pct": "Recovery (%)",
        "apparent_loss_g": "Apparent loss (g)",
        "apparent_retention_g_per_g": "Apparent retention (g/g)",
        "yield_status": "Yield measurement basis",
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
    ).round({
        "Water / coffee": 2, "Beverage / coffee": 2, "Recovery (%)": 1,
        "Apparent loss (g)": 1, "Apparent retention (g/g)": 2,
        "Cost (R$)": 2, "Allocated g CO₂e": 1,
    })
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
