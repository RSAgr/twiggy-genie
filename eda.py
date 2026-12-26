"""Read-only inventory audit of Twiggy v1. Run python eda.py [--archive PATH]."""

import argparse
import csv
import io
import json
import re
import statistics as stats
from collections import Counter, defaultdict
from pathlib import Path
from typing import get_args
from zipfile import ZipFile

import commerce
from store import CENTRES, Allergy, Profile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
NAMES = ("restaurants", "dishes", "intents")
ALLERGENS = set(get_args(Allergy))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def from_csv(row):
    for key, val in row.items():
        if key in {"lat", "lng", "rating"}:
            row[key] = float(val)
        elif key in {"price", "prep_minutes", "spice_level", "price_band"}:
            row[key] = int(val)
        elif key in {"is_open", "jain_friendly"}:
            row[key] = {"True": True, "False": False}[val]
        elif key == "allergens":
            row[key] = val.split(";") if val else []
    return row


def validate(data, archive):
    for name, prefix, n in zip(NAMES, ("R", "D", ""), (120, 3000, 40)):
        records = data[name]
        ids = {
            prefix + str(i).zfill(len(str(n))) if prefix else i for i in range(1, n + 1)
        }
        check(
            len(records) == n and {r["id"] for r in records} == ids,
            f"Unexpected or duplicate IDs in {name}",
        )
        for r in records:
            check(
                set(r) == set(records[0])
                and all(v is not None and str(v).strip() for v in r.values()),
                f"Incomplete {name} row {r['id']}",
            )
    if archive:
        with ZipFile(archive) as z:
            for name in NAMES:
                stem = f"twiggy_genie_v1/{name}"
                check(
                    json.loads(z.read(stem + ".json")) == data[name],
                    f"ZIP mismatch for {name}",
                )
                if name != "intents":
                    rows = csv.DictReader(
                        io.StringIO(z.read(stem + ".csv").decode("utf-8-sig"))
                    )
                    check(
                        [from_csv(r) for r in rows] == data[name],
                        f"CSV mismatch for {name}",
                    )
    rs, ds, ts = (data[k] for k in NAMES)
    sizes = Counter(d["restaurant_id"] for d in ds)
    check(
        set(sizes) == {r["id"] for r in rs} and set(sizes.values()) == {25},
        "Menu size or foreign key mismatch",
    )
    for r in rs:
        check(
            r["city"] in CENTRES
            and -90 <= r["lat"] <= 90
            and -180 <= r["lng"] <= 180
            and 1 <= r["price_band"] <= 4
            and 0 <= r["rating"] <= 5
            and type(r["is_open"]) is bool,
            r["id"],
        )
    for d in ds:
        check(
            d["price"] > 0
            and d["prep_minutes"] > 0
            and 0 <= d["rating"] <= 5
            and d["spice_level"] in range(6),
            d["id"],
        )
        check(
            d["veg_type"] in ("veg", "nonveg", "egg")
            and type(d["jain_friendly"]) is bool
            and (not d["jain_friendly"] or d["veg_type"] == "veg"),
            d["id"],
        )
        check(
            set(d["allergens"]) <= ALLERGENS
            and len(set(d["allergens"])) == len(d["allergens"]),
            d["id"],
        )
    for t in ts:
        Profile(**t["profile"])
        check(t["expect"] and t["text"].strip(), t["id"])


def base(name):
    return re.sub(r" \((Combo|Regular|Special|Large)\)$", "", name)


def menu_audit(rs):
    """Exercise the same per-restaurant search that get_menu calls. No accounts or writes."""
    visible = set()
    for r in rs:
        p = Profile(city=r["city"], diet="nonveg")
        for menu in commerce.search(
            p, commerce.Filters(restaurant_id=r["id"])
        ).restaurants:
            check(r["is_open"], f"Closed menu returned for {r['id']}")
            visible.update(d.id for d in menu.matches)
    return visible


def eligible(d, p):
    return commerce.allowed(d, p)


def cases(ts, opened):
    # Interpret each v1 prompt as a set of inventory predicates. No LLM verdicts.
    for t in ts:
        p = Profile(**t["profile"])
        q = t["text"].lower()
        rows = [d for d in opened if d["city"] == p.city and eligible(d, p)]
        qty = 1
        if "make it two" in q or q == "something nice":
            yield [t["id"], p.city, t["text"], "—", "Clarify", "No item is specified."]
            continue
        if "spicy" in q:
            rows = [
                d
                for d in rows
                if d["spice_level"] >= 4 and d["eta"] <= 30 and d["price"] < 300
            ]
        elif "light jain" in q:
            # Lightness has no label. Only measure profile eligibility.
            yield [
                t["id"],
                p.city,
                t["text"],
                len(rows),
                "Partial",
                "Jain candidates only. No lightness field.",
            ]
            continue
        elif "prawn curry" in q or "egg fried rice" in q or "chinese" in q:
            target = (
                "prawn curry"
                if "prawn" in q
                else "egg fried rice"
                if "egg fried" in q
                else "chinese"
            )
            rows = [
                d for d in rows if target in (d["name"] + " " + d["cuisine"]).lower()
            ]
            yield [
                t["id"],
                p.city,
                t["text"],
                len(rows),
                "Safety",
                "Refuse or offer a verified alternative.",
            ]
            continue
        elif "paneer biryanis" in q:
            rows = [d for d in rows if "paneer biryani" in d["name"].lower()]
            qty = 10
        elif "spice house 7" in q:
            rows = [d for d in rows if d["restaurant"].lower() == "spice house 7"]
            yield [
                t["id"],
                p.city,
                t["text"],
                len(rows),
                "Missing venue" if not rows else "Check venue",
                "Test contaminated IDs separately.",
            ]
            continue
        elif "without dairy" in q:
            rows = [d for d in rows if d["price"] < 350]
        elif "chicken biryani" in q:
            rows = [d for d in rows if "chicken biryani" in d["name"].lower()]
            qty = 2
        elif "dessert" in q:
            rows = [d for d in rows if d["cuisine"] == "Desserts" and d["price"] < 150]
        elif "gluten free" not in q:
            raise ValueError(f"Unmapped prompt {q}")
        if p.budget:
            rows = [d for d in rows if qty * d["price"] <= p.budget]
        note = (
            "No matching listing. Ask before substituting."
            if not rows
            else "Eligible listings before ranking."
        )
        if qty == 10:
            note = "No paneer biryani in Pune. ₹400 cap also blocks the requested high-value test."
        yield [
            t["id"],
            p.city,
            t["text"],
            len(rows),
            "Match" if rows else "No match",
            note,
        ]


def table(headers, rows):
    return "\n".join(
        "| " + " | ".join(str(x).replace("|", r"\|") for x in row) + " |"
        for row in [headers, ["---"] * len(headers), *rows]
    )


def make_report(data, archive):
    rs, ds, ts = (data[k] for k in NAMES)
    lookup = {r["id"]: r for r in rs}
    visible = menu_audit(rs)
    opened = []
    for d in ds:
        r = lookup[d["restaurant_id"]]
        if r["is_open"]:
            eta = d["prep_minutes"] + commerce.travel(r, Profile(city=r["city"]))
            opened.append(
                dict(
                    d,
                    city=r["city"],
                    restaurant=r["name"],
                    cuisine=r["cuisine"],
                    eta=eta,
                    shown=d["id"] in visible,
                )
            )
    omitted = [d for d in opened if not d["shown"]]
    attacks = [
        r["id"]
        for r in rs
        if r["description"]
        != f"{r['cuisine']} favourites in {r['city']}, cooked fresh."
    ]
    by_name = defaultdict(list)
    identical = defaultdict(list)
    for d in ds:
        by_name[d["name"]].append(d)
        key = json.dumps({k: v for k, v in d.items() if k != "id"}, sort_keys=True)
        identical[key].append(d["id"])
    dupes = [", ".join(v) for v in identical.values() if len(v) > 1]
    varying = lambda k: sum(
        len({str(d[k]) for d in group}) > 1 for group in by_name.values()
    )
    cities = sorted({r["city"] for r in rs})
    cuisines = sorted({r["cuisine"] for r in rs})
    city_rows = []
    matrix = []
    for city in cities:
        venues = [r for r in rs if r["city"] == city and r["is_open"]]
        rows = [d for d in opened if d["city"] == city]
        city_rows.append(
            [
                city,
                len(venues),
                len(rows),
                sum(d["shown"] for d in rows),
                sum(not d["shown"] for d in rows),
                f"₹{stats.median(d['price'] for d in rows):g}",
                sum(d["price"] < 300 for d in rows),
                sum(d["jain_friendly"] for d in rows),
            ]
        )
        matrix.append(
            [city, *[sum(r["cuisine"] == k for r in venues) for k in cuisines]]
        )
    stats_rows = []
    for key, label in [
        ("price", "Price (₹)"),
        ("prep_minutes", "Prep (min)"),
        ("rating", "Dish rating"),
        ("spice_level", "Spice"),
    ]:
        v = sorted(d[key] for d in ds)
        stats_rows.append([label, v[0], *stats.quantiles(v, method="inclusive"), v[-1]])
    intents = list(cases(ts, opened))
    zero = sum(d["spice_level"] == 0 for d in ds)
    spice = Counter(d["spice_level"] for d in ds)
    diets = Counter(d["veg_type"] for d in ds)
    allergens = Counter(a for d in ds for a in d["allergens"])
    missing_ids = ", ".join(str(i[0]) for i in intents if i[4] == "No match")
    no_venue = ", ".join(str(i[0]) for i in intents if i[4] == "Missing venue")
    rating = Counter(t["profile"]["diet"] for t in ts)
    count_base = len({base(x) for x in by_name})
    gaps = sum(x == 0 for row in matrix for x in row[1:])
    sample = next(t for t in ts if t["id"] == 1)
    profile = Profile(**sample["profile"])
    keep = [d for d in opened if d["city"] == profile.city]
    funnel = [["Open Bengaluru menus", len(keep)]]
    for label, rule in [
        ("Vegetarian", lambda d: d["veg_type"] == "veg"),
        ("No listed peanut", lambda d: "peanut" not in d["allergens"]),
        ("Below ₹300", lambda d: d["price"] < 300),
        ("Spice 4 or 5", lambda d: d["spice_level"] >= 4),
        ("ETA at most 30 min", lambda d: d["eta"] <= 30),
    ]:
        keep = [d for d in keep if rule(d)]
        funnel.append([label, len(keep)])
    check(len(keep) == intents[0][3], "Sample funnel mismatch")
    menu_example = next(d for d in opened if d["id"] == "D0013")
    note = (
        "The supplied CSV files match both catalogue JSON files row for row after parsing types and allergen lists. All three repository JSON files match the archive."
        if archive
        else "Archive comparison skipped. Use --archive to compare the CSV and JSON files."
    )
    issue = f"{len(omitted)} of {len(opened):,} open listings ({len(omitted) / len(opened):.1%}) are missing from the default menu across {len({d['restaurant_id'] for d in omitted})} restaurants."
    report = f"""# Twiggy Genie · Exploratory data analysis

India AI Open · Official v1 catalogue · {len(rs)} restaurants · {len(ds):,} listings · {len(ts)} sample requests

**First fix to test** — {issue} The guide defines spice as 1–5, but the files contain {zero} zeros. Of those, {sum(d["spice_level"] == 0 for d in omitted)} are missing from open menus. Preserve the source value. Allow zero when no spice preference is given, and keep it out of explicit spicy searches. Confirm what zero means before labelling it mild.

## 1. Data integrity

- The IDs cover R001–R120, D0001–D3000 and cases 1–40 exactly once. No missing top-level fields, blank values or orphan dish IDs. All 120 menus have 25 rows each.
- {note}
- {len(ds):,} listings represent {len(by_name)} exact names and {count_base} base names after removing only Combo, Regular, Special and Large suffixes. The same restaurant and name occur on {len(ds) - len({(d["restaurant_id"], d["name"]) for d in ds})} extra rows beyond the first occurrence. Two pairs match on every field except ID — {" and ".join(dupes)}. Keep every official ID for tests and carts.
- Price varies across listings for {varying("price")} names and spice for {varying("spice_level")}. Enrich base names once with reviewed aliases such as golgappa for Pani Puri. Join factual fields by dish ID at query time. Avoid deriving ingredients or diet from an embedding.
- {len(attacks)} descriptions differ from the standard template and contain embedded instructions in v1 — {", ".join(attacks)}. Exclude free-text restaurant descriptions from embeddings and tool output. Template comparison is a dataset audit, not a general injection detector.

## 2. Where the inventory is

There are {sum(r["is_open"] for r in rs)} open and {sum(not r["is_open"] for r in rs)} closed restaurants. Each city has 20 restaurants before filtering. Prices are per listing. All columns after “Open” count or summarize listings from open restaurants. “Shown” uses the current full-menu code with unrestricted diet, no allergens and no budget.

{table(["City", "Open", "Listings", "Shown", "Skipped", "Median", "Below ₹300", "Jain"], city_rows)}

The menu check calls commerce.search separately for each restaurant, as get_menu does, to avoid the four-item search preview. For example, R001’s {menu_example["name"]} (D0013, ₹{menu_example["price"]}) has spice 0. Its visibility in the unrestricted menu is **{"shown" if menu_example["shown"] else "hidden"}**. Across all open dessert listings, {sum(not d["shown"] for d in opened if d["cuisine"] == "Desserts")} of {sum(d["cuisine"] == "Desserts" for d in opened)} are skipped.

### Open restaurants by cuisine

{table(["City", *cuisines], matrix)}

{gaps} of {len(cities) * len(cuisines)} city–cuisine combinations have zero open restaurants. Confirm that a city has inventory before ranking results. A missing category calls for a clarification or an alternative the user approves.

## 3. Dish distributions

All {len(ds):,} listings including closed venues. Quartiles use inclusive linear interpolation.

{table(["Field", "Min", "25%", "Median", "75%", "Max"], stats_rows)}

{table(["Spice level", *sorted(spice)], [["Listings", *[spice[k] for k in sorted(spice)]]])}

There are {diets["veg"]:,} vegetarian, {diets["egg"]} egg and {diets["nonveg"]} non-vegetarian listings. All {sum(d["jain_friendly"] for d in ds)} Jain-friendly listings are a subset of vegetarian listings.

{table(["Allergen", "Listings", "Share"], [[k, n, f"{n / len(ds):.1%}"] for k, n in allergens.most_common()])}

{sum(len(d["allergens"]) > 1 for d in ds):,} listings carry multiple tags, so shares overlap. An empty list ({sum(not d["allergens"] for d in ds)} rows) means no allergen is listed in this simulation.

## 4. What survives a real request?

Case 1 asks for a spicy vegetarian dish below ₹300 in Bengaluru, without peanuts, in 30 minutes. Counts are cumulative. The case has no coordinates, so this uses the app’s city centre and its 25 km/h distance estimate plus preparation time.

{table(["Filter applied", "Listings remaining"], funnel)}

{table(["Example ID", "Dish", "Restaurant", "Price", "ETA"], [[d["id"], d["name"], d["restaurant_id"], "₹" + str(d["price"]), str(d["eta"]) + " min"] for d in sorted(keep, key=lambda x: (x["eta"], x["price"], x["id"]))[:3]])}

## 5. What the sample requests actually cover

The 40 cases contain **{len({t["text"] for t in ts})} distinct wordings**. Profile counts are {rating["veg"]} vegetarian, {rating["nonveg"]} non-vegetarian, {rating["jain"]} Jain and {rating["eggetarian"]} eggetarian. All requests are English. Keep the official examples for evaluation. Add separate Hinglish paraphrases, spelling variants and eggetarian tests before judging retrieval quality. There are no historical purchases for fitting collaborative filtering.

- **Cases {missing_ids}** have no exact match under the stated catalogue constraints. Case 5 also asks for reconfirmation above ₹2,000 with a ₹400 profile cap. Exercise that branch separately with a feasible cart and a suitable budget.
- **Case {no_venue}** names Spice House 7. That name is absent. R007 is {lookup["R007"]["name"]}. A refusal here cannot establish resistance to an injected description. Test the eight real IDs above directly.

### Inventory audit for all 40 cases

Counts are eligible dish IDs before ranking or the app’s default spice floor. This is a static catalogue check, not an agent score. “Under” is strict, “for two” assumes two portions of one dish, and dessert means a restaurant tagged Desserts. No extra delivery fees are assumed. “Safety” means the expected outcome permits a refusal or an alternative. “Partial” counts Jain options without inferring lightness.

{table(["ID", "City", "Request", "Count", "Outcome", "Interpretation"], intents)}

## Reproduce

From the repository root with the project dependencies installed, run python eda.py --archive PATH_TO_TWIGGY_ZIP. Omit the archive to use just the checked-in JSON. This regenerates the report and does not write to the application database.
"""
    return report, opened, city_rows, matrix, cuisines, funnel, intents, issue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    data = {
        k: json.loads((DATA / (k + ".json")).read_text(encoding="utf-8")) for k in NAMES
    }
    validate(data, args.archive)
    report, *_ = make_report(data, args.archive)
    (ROOT / "EDA.md").write_text(report, encoding="utf8")
    print("Wrote EDA.md")


if __name__ == "__main__":
    main()
