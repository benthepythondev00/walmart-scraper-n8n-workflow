#!/usr/bin/env python3
"""Run the Walmart Scraper Apify Actor and save new or changed product rows.

Standard library only. Used by the GitHub Action and usable as a CLI.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_ENDPOINT = (
    "https://api.apify.com/v2/acts/"
    "benthepythondev~walmart-scraper/run-sync-get-dataset-items"
)
ACTOR_URL = "https://apify.com/benthepythondev/walmart-scraper"
WALMART_ITEM_PREFIX = "https://www.walmart.com/ip/"
DEFAULT_SEARCH_TERMS = "air fryer"
DEFAULT_MAX_ITEMS_PER_SEARCH = 25
SORTS = ("relevance", "price-low", "price-high", "best-seller", "rating", "newest")
SNAPSHOT_FIELDS = (
    "item_id",
    "item_url",
    "name",
    "brand",
    "price",
    "was_price",
    "unit_price",
    "price_range",
    "average_rating",
    "review_count",
    "availability",
    "stock_state",
    "in_stock",
    "seller_name",
    "seller_id",
    "product_type",
    "image",
    "is_sponsored",
    "upc",
    "model",
    "position",
    "query",
    "total_results",
    "source",
    "scraped_at",
    "watch_key",
)
TRACKED_FIELDS = ("name", "price", "was_price", "availability", "seller_name", "average_rating")
NUMERIC_FIELDS = ("price", "was_price", "average_rating", "review_count", "position", "total_results")
FIELD_LABELS = {
    "name": "name",
    "price": "price",
    "was_price": "was price",
    "availability": "availability",
    "seller_name": "seller",
    "average_rating": "rating",
}
CHANGE_ORDER = {
    "price_drop": 0,
    "back_in_stock": 1,
    "out_of_stock": 2,
    "new": 3,
    "price_up": 4,
    "seller_changed": 5,
    "updated": 6,
    "removed": 7,
}
CHANGE_LABELS = {
    "price_drop": ("price drop", "price drops"),
    "back_in_stock": ("back in stock", "back in stock"),
    "out_of_stock": ("out of stock", "out of stock"),
    "new": ("new product", "new products"),
    "price_up": ("price increase", "price increases"),
    "seller_changed": ("seller change", "seller changes"),
    "updated": ("updated", "updated"),
    "removed": ("removed", "removed"),
}
CHANGE_DISPLAY = {
    "price_drop": "price drop",
    "back_in_stock": "back in stock",
    "out_of_stock": "out of stock",
    "new": "new",
    "price_up": "price increase",
    "seller_changed": "seller changed",
    "updated": "updated",
    "removed": "removed",
}


def clean(value: object) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def clean_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(clean(item) for item in value if clean(item))
    return clean(value)


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise SystemExit(f"{name} must be an integer, got {raw!r}") from exc


def parse_int(value: object, *, label: str, low: int, high: int, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{label} must be an integer between {low} and {high}")
    try:
        number = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an integer between {low} and {high}") from exc
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{label} must be an integer between {low} and {high}")
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return number


def parse_float(value: object, *, label: str, low: float, high: float, default: float = 0) -> int | float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number between {low:g} and {high:g}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number between {low:g} and {high:g}") from exc
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"{label} must be between {low:g} and {high:g}")
    return int(number) if number.is_integer() else number


def parse_bool(value: object, *, label: str, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = clean(value).lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    raise ValueError(f"{label} must be true or false")


def num(value: object) -> int | float | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def money(value: object) -> int | float | None:
    number = num(value)
    if number is None:
        return None
    rounded = round(float(number), 2)
    return int(rounded) if rounded.is_integer() else rounded


def int_or_none(value: object) -> int | None:
    number = num(value)
    return int(number) if isinstance(number, (int, float)) else None


def stock_state_of(availability: object) -> str:
    token = clean(availability).upper().replace(" ", "_").replace("-", "_")
    if not token:
        return "unknown"
    if (
        "OUT_OF_STOCK" in token
        or "UNAVAILABLE" in token
        or "NOT_AVAILABLE" in token
        or "SOLD_OUT" in token
    ):
        return "out_of_stock"
    if "IN_STOCK" in token or token in ("AVAILABLE", "INSTOCK"):
        return "in_stock"
    return "unknown"


def split_filter(value: object, *, label: str, limit: int = 20, item_limit: int = 80) -> list[str]:
    if isinstance(value, (list, tuple)):
        parts = [clean(item) for item in value]
    else:
        parts = [part.strip() for part in re.split(r"[,\n;]+", str(value or ""))]
    items: list[str] = []
    for part in parts:
        if not part:
            continue
        if len(part) > item_limit:
            raise ValueError(f"each {label} entry must be {item_limit} characters or fewer")
        if part.lower() not in [item.lower() for item in items]:
            items.append(part)
    if len(items) > limit:
        raise ValueError(f"{label} accepts at most {limit} entries per run")
    return items


def norm_url(value: object) -> str:
    text = clean(value).lower()
    text = re.split(r"[?#]", text, maxsplit=1)[0]
    return text.rstrip("/")


def build_input(
    *,
    search_terms: object = DEFAULT_SEARCH_TERMS,
    category_urls: object = "",
    product_urls: object = "",
    sort: object = "relevance",
    min_price: object = 0,
    max_price: object = 0,
    max_items_per_search: object = DEFAULT_MAX_ITEMS_PER_SEARCH,
    include_details: object = False,
) -> dict:
    terms = split_filter(search_terms, label="search_terms", limit=10, item_limit=100)
    categories = split_filter(category_urls, label="category_urls", limit=10, item_limit=500)
    products = split_filter(product_urls, label="product_urls", limit=50, item_limit=500)
    if not terms and not categories and not products:
        terms = [DEFAULT_SEARCH_TERMS]
    sort_value = clean(sort).lower() or "relevance"
    if sort_value not in SORTS:
        raise ValueError("sort must be " + ", ".join(SORTS))
    limit = parse_int(
        max_items_per_search,
        label="max_items_per_search",
        low=1,
        high=1000,
        default=DEFAULT_MAX_ITEMS_PER_SEARCH,
    )
    low_price = parse_int(min_price, label="min_price", low=0, high=1000000, default=0)
    high_price = parse_int(max_price, label="max_price", low=0, high=1000000, default=0)
    if low_price and high_price and low_price > high_price:
        raise ValueError("min_price cannot be greater than max_price")
    details = parse_bool(include_details, label="include_details", default=False)
    payload: dict = {}
    if terms:
        payload["searchTerms"] = terms
    if categories:
        payload["categoryUrls"] = categories
    if products:
        payload["productUrls"] = products
    payload["sort"] = sort_value
    if low_price:
        payload["minPrice"] = low_price
    if high_price:
        payload["maxPrice"] = high_price
    payload["maxItemsPerSearch"] = limit
    payload["includeDetails"] = details
    return payload


def build_settings(
    *,
    min_drop_percent: object = 0,
    only_walmart_sold: object = False,
    exclude_sponsored: object = False,
    keyword_filter: object = "",
    exclude_keyword: object = "",
    snapshot_days: object = 30,
) -> dict:
    drop = parse_float(min_drop_percent, label="min_drop_percent", low=0, high=100, default=0)
    only_walmart = parse_bool(only_walmart_sold, label="only_walmart_sold", default=False)
    no_sponsored = parse_bool(exclude_sponsored, label="exclude_sponsored", default=False)
    keywords = split_filter(keyword_filter, label="keyword_filter")
    excludes = split_filter(exclude_keyword, label="exclude_keyword")
    days = parse_int(snapshot_days, label="snapshot_days", low=0, high=3650, default=30)
    return {
        "min_drop_percent": drop,
        "only_walmart_sold": only_walmart,
        "exclude_sponsored": no_sponsored,
        "keyword_filter": ", ".join(keywords),
        "exclude_keyword": ", ".join(excludes),
        "snapshot_days": days,
    }


def key_number(value: object) -> str:
    number = num(value)
    if number is None:
        return "0"
    return str(int(number)) if float(number).is_integer() else str(number)


def watch_key(payload: dict, settings: dict) -> str:
    terms = sorted({clean(item).lower() for item in payload.get("searchTerms") or [] if clean(item)})
    categories = sorted({norm_url(item) for item in payload.get("categoryUrls") or [] if clean(item)})
    products = sorted({clean(item).lower() for item in payload.get("productUrls") or [] if clean(item)})
    keywords = sorted({
        token.lower()
        for token in split_filter(settings.get("keyword_filter", ""), label="keyword_filter")
    })
    excludes = sorted({
        token.lower()
        for token in split_filter(settings.get("exclude_keyword", ""), label="exclude_keyword")
    })
    return (
        f"terms:{','.join(terms)}"
        f"|cat:{','.join(categories)}"
        f"|prod:{','.join(products)}"
        f"|sort:{payload.get('sort', 'relevance')}"
        f"|limit:{payload.get('maxItemsPerSearch', DEFAULT_MAX_ITEMS_PER_SEARCH)}"
        f"|min:{payload.get('minPrice', 0)}"
        f"|max:{payload.get('maxPrice', 0)}"
        f"|details:{str(bool(payload.get('includeDetails'))).lower()}"
        f"|onlywm:{str(bool(settings.get('only_walmart_sold'))).lower()}"
        f"|nosponsor:{str(bool(settings.get('exclude_sponsored'))).lower()}"
        f"|drop:{key_number(settings.get('min_drop_percent', 0))}"
        f"|days:{int(settings.get('snapshot_days', 30))}"
        f"|kw:{','.join(keywords)}"
        f"|ex:{','.join(excludes)}"
    )


def extract_rows(response: object) -> list[object]:
    rows: object = response
    if isinstance(response, dict) and isinstance(response.get("data"), list):
        rows = response["data"]
    if isinstance(response, dict) and isinstance(response.get("items"), list):
        rows = response["items"]
    if isinstance(rows, dict):
        rows = [rows]
    return list(rows) if isinstance(rows, list) else []


def valid_rows(response: object) -> list[dict]:
    out: list[dict] = []
    for row in extract_rows(response):
        if not isinstance(row, dict) or row.get("status") == "no_results":
            continue
        if clean(row.get("usItemId")):
            out.append(row)
    return out


def normalize_row(row: dict, key: str, scraped_at: str = "") -> dict:
    item_id = clean(row.get("usItemId"))
    details = row.get("details") if isinstance(row.get("details"), dict) else {}
    availability = clean(row.get("availability"))
    state = stock_state_of(availability)
    in_stock = True if state == "in_stock" else (False if state == "out_of_stock" else None)
    query = clean(row.get("searchTerm")) or clean(row.get("categoryUrl"))
    return {
        "item_id": item_id,
        "item_url": clean(row.get("url")) or WALMART_ITEM_PREFIX + item_id,
        "name": clean(row.get("name")),
        "brand": clean(row.get("brand")) or clean(details.get("brand")),
        "price": money(row.get("price")),
        "was_price": money(row.get("wasPrice")),
        "unit_price": clean(row.get("unitPrice")),
        "price_range": clean(row.get("priceRange")),
        "average_rating": num(row.get("averageRating")),
        "review_count": int_or_none(row.get("numberOfReviews")),
        "availability": availability,
        "stock_state": state,
        "in_stock": in_stock,
        "seller_name": clean(row.get("sellerName")),
        "seller_id": clean(row.get("sellerId")),
        "product_type": clean(row.get("productType")),
        "image": clean(row.get("image")),
        "is_sponsored": bool(row.get("isSponsored")),
        "upc": clean(row.get("upc")) or clean(details.get("upc")),
        "model": clean(row.get("model")) or clean(details.get("model")),
        "position": int_or_none(row.get("position")),
        "query": query,
        "total_results": int_or_none(row.get("totalResults")),
        "source": "walmart.com",
        "scraped_at": clean(scraped_at) or clean(row.get("scrapedAt")),
        "watch_key": key,
    }


def parse_products(response: object, key: str, scraped_at: str = "") -> list[dict]:
    products: list[dict] = []
    seen: set[str] = set()
    for row in valid_rows(response):
        product = normalize_row(row, key, scraped_at)
        if not product["item_id"] or product["item_id"] in seen:
            continue
        seen.add(product["item_id"])
        products.append(product)
    products.sort(key=lambda row: (row["name"].lower(), row["item_id"]))
    return products


def matches_filters(product: dict, settings: dict) -> bool:
    keywords = [
        token.lower()
        for token in split_filter(settings.get("keyword_filter", ""), label="keyword_filter")
    ]
    excludes = [
        token.lower()
        for token in split_filter(settings.get("exclude_keyword", ""), label="exclude_keyword")
    ]
    haystack = " ".join(
        [
            clean(product.get("item_id")),
            clean(product.get("name")),
            clean(product.get("brand")),
            clean(product.get("seller_name")),
            clean(product.get("product_type")),
            clean(product.get("query")),
            clean(product.get("upc")),
            clean(product.get("model")),
            clean(product.get("availability")),
        ]
    ).lower()
    if keywords and not any(token in haystack for token in keywords):
        return False
    if excludes and any(token in haystack for token in excludes):
        return False
    if settings.get("only_walmart_sold"):
        if clean(product.get("seller_name")).lower() != "walmart.com":
            return False
    if settings.get("exclude_sponsored") and product.get("is_sponsored"):
        return False
    return True


def is_complete(raw_rows: list[dict], payload: dict) -> bool:
    raw_rows = [
        row for row in raw_rows
        if isinstance(row, dict) and clean(row.get("usItemId"))
    ]
    if not raw_rows:
        return False
    limit = int(payload.get("maxItemsPerSearch", DEFAULT_MAX_ITEMS_PER_SEARCH))
    terms = {clean(item).lower() for item in payload.get("searchTerms") or [] if clean(item)}
    categories = {norm_url(item) for item in payload.get("categoryUrls") or [] if clean(item)}
    if not terms and not categories:
        return True
    counts: dict[str, int] = {}
    for row in raw_rows:
        term = clean(row.get("searchTerm")).lower()
        category = norm_url(row.get("categoryUrl"))
        source_key = ""
        if term and term in terms:
            source_key = "t:" + term
        elif category and category in categories:
            source_key = "c:" + category
        if source_key:
            counts[source_key] = counts.get(source_key, 0) + 1
    expected = {"t:" + term for term in terms} | {"c:" + category for category in categories}
    return not any(counts.get(source_key, 0) >= limit for source_key in expected)


def load_state(path: object) -> dict:
    text = clean(path)
    if not text:
        return {"scopes": {}}
    state_path = pathlib.Path(text)
    if not state_path.is_file():
        return {"scopes": {}}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"scopes": {}}
    scopes = data.get("scopes") if isinstance(data, dict) else None
    return {"scopes": copy.deepcopy(scopes)} if isinstance(scopes, dict) else {"scopes": {}}


def save_state(path: object, state: dict) -> None:
    text = clean(path)
    if not text:
        return
    state_path = pathlib.Path(text)
    if state_path.parent and not state_path.parent.exists():
        state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_name(state_path.name + ".tmp")
    tmp_path.write_text(json.dumps(state, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, state_path)


def field_value(field: str, row: dict) -> str:
    if not isinstance(row, dict):
        return ""
    value = row.get(field)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    return clean(value)


def snapshot_of(row: dict, key: str = "") -> dict:
    snap: dict = {}
    for field in SNAPSHOT_FIELDS:
        if field == "watch_key":
            continue
        snap[field] = row.get(field)
    snap["watch_key"] = clean(key) or clean(row.get("watch_key"))
    snap["first_seen"] = clean(row.get("first_seen")) or clean(row.get("scraped_at"))
    snap["last_seen"] = clean(row.get("last_seen")) or clean(row.get("scraped_at"))
    return snap


def empty_row_from_snapshot(snap: dict) -> dict:
    row: dict = {}
    for field in SNAPSHOT_FIELDS:
        if field in snap:
            row[field] = snap[field]
        elif field in NUMERIC_FIELDS:
            row[field] = None
        elif field in ("is_sponsored", "in_stock"):
            row[field] = None
        else:
            row[field] = ""
    return row


def parse_iso(value: object) -> datetime | None:
    text = clean(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def sort_changes(changes: list[dict]) -> list[dict]:
    return sorted(
        changes,
        key=lambda change: (
            CHANGE_ORDER.get(change.get("change_type", ""), 9),
            clean(change.get("name")).lower(),
            clean(change.get("item_id")),
        ),
    )


def detect_changes(
    candidates: list[dict],
    state: object,
    *,
    watch: str,
    raw_count: int,
    raw_ids: set[str],
    complete: bool,
    settings: dict,
    scraped_at: str,
) -> tuple[list[dict], dict]:
    scopes = dict(state.get("scopes") or {}) if isinstance(state, dict) else {}
    previous = dict(scopes.get(watch) or {}) if isinstance(scopes.get(watch), dict) else {}
    next_scope = copy.deepcopy(previous)
    min_drop = float(settings.get("min_drop_percent", 0) or 0)
    changes: list[dict] = []
    for row in candidates:
        item_id = row["item_id"]
        scraped = clean(row.get("scraped_at")) or scraped_at
        prev = previous.get(item_id)
        if not isinstance(prev, dict):
            change = dict(row)
            change.update({
                "change_type": "new",
                "changed_fields": "",
                "previous": {},
                "previous_availability": "",
                "price_change_pct": None,
                "first_seen": scraped,
                "last_seen": scraped,
                "watch_key": watch,
            })
            changes.append(change)
            next_scope[item_id] = snapshot_of({**row, "first_seen": scraped, "last_seen": scraped}, watch)
            continue
        changed: list[str] = []
        previous_values: dict = {}
        for field in TRACKED_FIELDS:
            if field_value(field, prev) != field_value(field, row):
                changed.append(field)
                previous_values[field] = prev.get(field) if field in prev else ""
        first_seen = clean(prev.get("first_seen")) or scraped
        if not changed:
            snap = snapshot_of(prev, watch)
            snap["first_seen"] = first_seen
            snap["last_seen"] = scraped
            next_scope[item_id] = snap
            continue
        prev_price = prev.get("price")
        curr_price = row.get("price")
        numeric_price = (
            isinstance(prev_price, (int, float))
            and not isinstance(prev_price, bool)
            and isinstance(curr_price, (int, float))
            and not isinstance(curr_price, bool)
        )
        price_change_pct: float | None = None
        if numeric_price and prev_price != 0:
            price_change_pct = round((curr_price - prev_price) / prev_price * 100, 2)
        change_type = "updated"
        drop_percent: float | None = None
        if numeric_price:
            if curr_price < prev_price - 1e-9:
                change_type = "price_drop"
                drop_percent = ((prev_price - curr_price) / prev_price * 100) if prev_price > 0 else 100.0
            elif curr_price > prev_price + 1e-9:
                change_type = "price_up"
        if change_type == "updated":
            prev_stock = clean(prev.get("stock_state"))
            curr_stock = clean(row.get("stock_state"))
            if prev_stock != curr_stock:
                if prev_stock == "in_stock" and curr_stock == "out_of_stock":
                    change_type = "out_of_stock"
                elif prev_stock == "out_of_stock" and curr_stock == "in_stock":
                    change_type = "back_in_stock"
            if change_type == "updated" and field_value("seller_name", prev) != field_value("seller_name", row):
                change_type = "seller_changed"
        suppressed = (
            change_type == "price_drop"
            and drop_percent is not None
            and drop_percent < min_drop - 1e-9
        )
        snap = snapshot_of(row, watch)
        snap["first_seen"] = first_seen
        snap["last_seen"] = scraped
        next_scope[item_id] = snap
        if suppressed:
            continue
        change = dict(row)
        change.update({
            "change_type": change_type,
            "changed_fields": ", ".join(changed),
            "previous": previous_values,
            "previous_availability": clean(prev.get("availability")),
            "price_change_pct": price_change_pct,
            "first_seen": first_seen,
            "last_seen": scraped,
            "watch_key": watch,
        })
        changes.append(change)

    if raw_count > 0 and complete:
        for item_id in list(previous.keys()):
            if item_id in raw_ids:
                continue
            prev = previous[item_id]
            if not isinstance(prev, dict):
                continue
            snap = snapshot_of(prev, watch)
            change = empty_row_from_snapshot(snap)
            change.update({
                "change_type": "removed",
                "changed_fields": "",
                "previous": snap,
                "previous_availability": clean(snap.get("availability")),
                "price_change_pct": None,
                "first_seen": clean(prev.get("first_seen")),
                "last_seen": clean(prev.get("last_seen")),
                "watch_key": watch,
            })
            changes.append(change)
            next_scope.pop(item_id, None)

    days = int(settings.get("snapshot_days", 0) or 0)
    if days > 0 and scraped_at:
        cutoff = parse_iso(scraped_at)
        if cutoff:
            cutoff_seconds = cutoff.timestamp() - days * 86400
            for item_id in list(next_scope.keys()):
                snap = next_scope[item_id]
                if not isinstance(snap, dict):
                    continue
                last_seen = parse_iso(snap.get("last_seen"))
                if last_seen is not None and last_seen.timestamp() < cutoff_seconds:
                    next_scope.pop(item_id, None)

    return sort_changes(changes), {"scopes": {**scopes, watch: next_scope}}


def change_counts(changes: list[dict]) -> dict[str, int]:
    counts = {key: 0 for key in CHANGE_ORDER}
    for change in changes:
        kind = change.get("change_type")
        if kind in counts:
            counts[kind] += 1
    return counts


def count_label(kind: str, count: int) -> str:
    singular, plural = CHANGE_LABELS.get(kind, (kind, kind))
    return f"{count} {singular if count == 1 else plural}"


def format_subject(changes: list[dict]) -> str:
    if not changes:
        return "Walmart price watch: 0 changes"
    counts = change_counts(changes)
    parts = [
        count_label(label, counts[label])
        for label in (
            "price_drop", "back_in_stock", "out_of_stock", "new",
            "price_up", "seller_changed", "updated", "removed",
        )
        if counts[label]
    ]
    return f"Walmart price update: {', '.join(parts)}"


def label_of(field: str) -> str:
    return FIELD_LABELS.get(field, clean(field).replace("_", " "))


def format_money(value: object) -> str:
    number = num(value)
    return f"${float(number):.2f}" if number is not None else "(no price)"


def format_rating(row: dict) -> str:
    rating = num(row.get("average_rating"))
    reviews = num(row.get("review_count"))
    if rating is not None:
        text = f"{rating:g}"
        if reviews is not None:
            count = int(reviews)
            text += f" ({count:,} {'review' if count == 1 else 'reviews'})"
        return f"rating: {text}"
    if reviews is not None:
        return f"reviews: {int(reviews):,}"
    return ""


def format_meta(row: dict) -> str:
    parts: list[str] = []
    if row.get("price") is not None:
        parts.append(f"price: {format_money(row.get('price'))}")
    if row.get("was_price") is not None:
        parts.append(f"was price: {format_money(row.get('was_price'))}")
    availability = clean(row.get("availability")) or clean(row.get("stock_state"))
    if availability:
        parts.append(f"availability: {availability}")
    seller = clean(row.get("seller_name"))
    if seller:
        parts.append(f"seller: {seller}")
    rating = format_rating(row)
    if rating:
        parts.append(rating)
    return " | ".join(parts)


def format_price_change(change: dict, previous: dict, pct: object) -> str:
    detail = f"price: {format_money(previous.get('price'))} -> {format_money(change.get('price'))}"
    if isinstance(pct, (int, float)) and not isinstance(pct, bool):
        detail += f" ({float(pct):+.1f}%)"
    return detail


def format_digest(changes: list[dict], processed: str = "") -> str:
    if not changes:
        return "Walmart price watch: 0 changes"
    subject = format_subject(changes)
    lines: list[str] = []
    for index, change in enumerate(changes, start=1):
        kind = clean(change.get("change_type")) or "change"
        changed = [part.strip() for part in clean(change.get("changed_fields")).split(",") if part.strip()]
        previous = change.get("previous") if isinstance(change.get("previous"), dict) else {}
        prev_availability = clean(change.get("previous_availability"))
        new_availability = clean(change.get("availability"))
        details: list[str] = []
        if kind in ("price_drop", "price_up"):
            details.append(format_price_change(change, previous, change.get("price_change_pct")))
            if "was_price" in changed:
                details.append(
                    f"was price: {format_money(previous.get('was_price'))} -> {format_money(change.get('was_price'))}"
                )
            if "availability" in changed:
                details.append(f"availability: {prev_availability or '(empty)'} -> {new_availability or '(empty)'}")
        elif kind in ("back_in_stock", "out_of_stock"):
            details.append(f"availability: {prev_availability or '(empty)'} -> {new_availability or '(empty)'}")
            if "price" in changed:
                details.append(format_price_change(change, previous, change.get("price_change_pct")))
        elif kind == "seller_changed":
            details.append(
                f"seller: {field_value('seller_name', previous) or '(empty)'} -> {field_value('seller_name', change) or '(empty)'}"
            )
            if "price" in changed:
                details.append(format_price_change(change, previous, change.get("price_change_pct")))
        elif kind == "updated" and changed:
            details.append(" | ".join(
                f"{label_of(field)}: {field_value(field, previous) or '(empty)'} -> {field_value(field, change) or '(empty)'}"
                for field in changed
            ))
        elif kind == "removed":
            details.append("product missing from a complete run")
        title = clean(change.get("name")) or f"Item {clean(change.get('item_id'))}"
        block = [f"{index}. {title} ({CHANGE_DISPLAY.get(kind, kind)})"]
        if details:
            block.append(" | ".join(details))
        meta = format_meta(previous if kind == "removed" else change)
        if meta:
            block.append(meta)
        if clean(change.get("item_url")):
            block.append(f"Item: {clean(change.get('item_url'))}")
        lines.append("\n".join(block))
    if not processed:
        processed_values = sorted(
            value for value in (
                clean(change.get("last_seen")) or clean(change.get("scraped_at")) for change in changes
            ) if value
        )
        processed = processed_values[-1] if processed_values else ""
    footer = (
        f"Data from Walmart.com processed {processed or '(unknown)'}. "
        "Prices, stock and sellers are a snapshot at run time and vary by Walmart location."
    )
    return f"{subject}\n\n" + "\n\n".join(lines) + f"\n\n{footer}\nPowered by {ACTOR_URL}"


def request_products(
    endpoint: str,
    payload: dict,
    token: str,
    *,
    probe: bool = False,
    timeout: int = 300,
) -> object:
    url = f"{endpoint}?timeout={timeout}&format=json&clean=true"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "walmart-scraper-n8n-workflow/1.0",
    }
    if probe:
        headers["X-IE-Probe"] = "1"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout + 30) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"Apify Actor request failed with HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Apify Actor request failed: {exc.reason}") from exc
    try:
        return json.loads(body) if body.strip() else []
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Apify Actor returned non-JSON output: {body[:200]}") from exc


def write_github_output(path: str, outputs: dict[str, str]) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            if "\n" in value:
                handle.write(f"{key}<<WM_WATCH_EOF\n{value}\nWM_WATCH_EOF\n")
            else:
                handle.write(f"{key}={value}\n")


def write_text(path: object, text: str) -> str:
    target = clean(path)
    if not target:
        return ""
    output_path = pathlib.Path(target)
    if output_path.parent and not output_path.parent.exists():
        output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8")
    return str(output_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Walmart Scraper Actor and save changed product rows.")
    parser.add_argument("--token", default=os.environ.get("APIFY_TOKEN") or os.environ.get("WALMART_APIFY_TOKEN"))
    parser.add_argument("--search-terms", default=os.environ.get("WALMART_SEARCH_TERMS", DEFAULT_SEARCH_TERMS))
    parser.add_argument("--category-urls", default=os.environ.get("WALMART_CATEGORY_URLS", ""))
    parser.add_argument("--product-urls", default=os.environ.get("WALMART_PRODUCT_URLS", ""))
    parser.add_argument("--sort", default=os.environ.get("WALMART_SORT", "relevance"))
    parser.add_argument("--min-price", default=env_int("WALMART_MIN_PRICE", 0))
    parser.add_argument("--max-price", default=env_int("WALMART_MAX_PRICE", 0))
    parser.add_argument(
        "--max-items-per-search",
        default=env_int("WALMART_MAX_ITEMS_PER_SEARCH", DEFAULT_MAX_ITEMS_PER_SEARCH),
    )
    parser.add_argument("--include-details", default=os.environ.get("WALMART_INCLUDE_DETAILS", "false"))
    parser.add_argument("--min-drop-percent", default=os.environ.get("WALMART_MIN_DROP_PERCENT", "0"))
    parser.add_argument("--only-walmart-sold", default=os.environ.get("WALMART_ONLY_WALMART_SOLD", "false"))
    parser.add_argument("--exclude-sponsored", default=os.environ.get("WALMART_EXCLUDE_SPONSORED", "false"))
    parser.add_argument("--keyword-filter", default=os.environ.get("WALMART_KEYWORD_FILTER", ""))
    parser.add_argument("--exclude-keyword", default=os.environ.get("WALMART_EXCLUDE_KEYWORD", ""))
    parser.add_argument("--snapshot-days", default=env_int("WALMART_SNAPSHOT_DAYS", 30))
    parser.add_argument("--state-file", default=os.environ.get("WALMART_STATE_FILE", "walmart-state.json"))
    parser.add_argument("--output", default=os.environ.get("WALMART_OUTPUT_PATH", "walmart-products.json"))
    parser.add_argument("--digest-output", default=os.environ.get("WALMART_DIGEST_PATH", "walmart-digest.txt"))
    parser.add_argument("--github-output", default="")
    parser.add_argument("--endpoint", default=os.environ.get("WALMART_ENDPOINT", DEFAULT_ENDPOINT))
    parser.add_argument("--now", default=None, help="Override the scraped_at timestamp for tests (ISO 8601)")
    parser.add_argument("--probe", action="store_true", help="Add the X-IE-Probe header for live QA checks")
    parser.add_argument("--dry-run", action="store_true", help="Print the Actor input and settings without a request")
    args = parser.parse_args(argv)

    try:
        payload = build_input(
            search_terms=args.search_terms,
            category_urls=args.category_urls,
            product_urls=args.product_urls,
            sort=args.sort,
            min_price=args.min_price,
            max_price=args.max_price,
            max_items_per_search=args.max_items_per_search,
            include_details=args.include_details,
        )
        settings = build_settings(
            min_drop_percent=args.min_drop_percent,
            only_walmart_sold=args.only_walmart_sold,
            exclude_sponsored=args.exclude_sponsored,
            keyword_filter=args.keyword_filter,
            exclude_keyword=args.exclude_keyword,
            snapshot_days=args.snapshot_days,
        )
    except ValueError as exc:
        print(f"Invalid input: {exc}", file=sys.stderr)
        return 2

    key = watch_key(payload, settings)
    if args.dry_run:
        print(json.dumps(
            {
                "endpoint": args.endpoint,
                "input": payload,
                "watch_key": key,
                "settings": settings,
                "state_file": args.state_file,
            },
            indent=2,
        ))
        return 0

    if not args.token:
        print("Set APIFY_TOKEN or pass --token", file=sys.stderr)
        return 2

    scraped_at = args.now or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    try:
        response = request_products(args.endpoint, payload, args.token, probe=args.probe)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    raw = valid_rows(response)
    all_products = parse_products(response, key, scraped_at)
    candidates = [row for row in all_products if matches_filters(row, settings)]
    raw_ids = {row["item_id"] for row in all_products}
    complete = is_complete(raw, payload)
    if args.state_file:
        state = load_state(args.state_file)
        changes, next_state = detect_changes(
            candidates,
            state,
            watch=key,
            raw_count=len(raw),
            raw_ids=raw_ids,
            complete=complete,
            settings=settings,
            scraped_at=scraped_at,
        )
        save_state(args.state_file, next_state)
    else:
        changes = []
        for row in candidates:
            change = dict(row)
            change.update({
                "change_type": "new",
                "changed_fields": "",
                "previous": {},
                "previous_availability": "",
                "price_change_pct": None,
                "first_seen": scraped_at,
                "last_seen": scraped_at,
                "watch_key": key,
            })
            changes.append(change)
        changes = sort_changes(changes)

    digest = format_digest(changes, scraped_at)
    output_path = clean(args.output)
    if output_path:
        write_text(output_path, json.dumps(changes, indent=2, ensure_ascii=False) + "\n")
    digest_path = write_text(args.digest_output, digest + "\n")

    counts = change_counts(changes)
    print(digest)
    if output_path:
        print(f"\nSaved {len(changes)} changed product rows to {output_path}")
    if args.github_output:
        write_github_output(
            args.github_output,
            {
                "count": str(len(changes)),
                "new_count": str(counts["new"]),
                "price_drop_count": str(counts["price_drop"]),
                "price_up_count": str(counts["price_up"]),
                "back_in_stock_count": str(counts["back_in_stock"]),
                "out_of_stock_count": str(counts["out_of_stock"]),
                "seller_changed_count": str(counts["seller_changed"]),
                "updated_count": str(counts["updated"]),
                "removed_count": str(counts["removed"]),
                "digest": digest,
                "output_path": output_path,
                "digest_path": digest_path,
                "watch_key": key,
            },
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
