#!/usr/bin/env python3
"""Offline tests for the Walmart Price Watch n8n workflow, GitHub Action runner and bundle."""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW_PATH = ROOT / "workflows" / "walmart-price-monitor.json"
ACTOR_URL = "https://apify.com/benthepythondev/walmart-scraper"
RUNNER_PATH = ROOT / "scripts" / "run_walmart_watch.py"
REAL_ROWS = json.loads((ROOT / "examples" / "real-run.json").read_text(encoding="utf-8"))
DEFAULT_WATCH_KEY = (
    "terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false"
    "|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:"
)
PROHIBITED = (
    "github.io",
    "stripe.com",
    "gumroad.com",
    "rapidapi.com",
    "api.market",
    "mcpize",
    "paypal.com",
    "lemonsqueezy",
    "apify_api_",
)


def load_runner():
    spec = importlib.util.spec_from_file_location("run_walmart_watch", RUNNER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def parse(rows, key, settings=None, scraped_at="2026-12-19T08:00:00Z"):
    runner = load_runner()
    products = runner.parse_products(rows, key, scraped_at)
    if settings is None:
        return products
    return [row for row in products if runner.matches_filters(row, settings)]


class WorkflowBundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = json.loads(WORKFLOW_PATH.read_text(encoding="utf-8"))
        cls.nodes = {node["name"]: node for node in cls.workflow["nodes"]}
        cls.runner = load_runner()

    def test_workflow_shape(self):
        self.assertEqual(
            self.workflow["name"],
            "Watch Walmart prices, stock and seller changes with Slack and Google Sheets",
        )
        self.assertFalse(self.workflow["active"])
        self.assertEqual(self.workflow["settings"]["executionOrder"], "v1")
        self.assertEqual(self.workflow["versionId"], "walmart-price-watch-v1")
        expected = {
            "Daily schedule",
            "Set watch settings",
            "Run Walmart Scraper",
            "Compare price snapshot",
            "Send Slack digest",
            "Split product rows",
            "Append to Google Sheets",
        }
        self.assertTrue(expected.issubset(self.nodes))
        self.assertEqual(
            self.workflow["connections"]["Daily schedule"]["main"][0][0]["node"],
            "Set watch settings",
        )
        self.assertEqual(
            self.workflow["connections"]["Set watch settings"]["main"][0][0]["node"],
            "Run Walmart Scraper",
        )
        self.assertEqual(
            self.workflow["connections"]["Run Walmart Scraper"]["main"][0][0]["node"],
            "Compare price snapshot",
        )
        targets = [
            row["node"]
            for row in self.workflow["connections"]["Compare price snapshot"]["main"][0]
        ]
        self.assertEqual(targets, ["Send Slack digest", "Split product rows"])
        self.assertEqual(
            self.workflow["connections"]["Split product rows"]["main"][0][0]["node"],
            "Append to Google Sheets",
        )

    def test_notes_and_no_embedded_credentials(self):
        notes = [node for node in self.workflow["nodes"] if node["type"] == "n8n-nodes-base.stickyNote"]
        self.assertGreaterEqual(len(notes), 5)
        all_text = json.dumps(self.workflow)
        self.assertIn(ACTOR_URL, all_text)
        self.assertNotIn('"credentials"', all_text)
        self.assertNotIn("apify_api_", all_text)
        self.assertIn("Authorization: Bearer YOUR_APIFY_TOKEN", all_text)
        self.assertIn("walmartPriceSeen", all_text)
        self.assertIn("price_drop", all_text)
        self.assertIn("back_in_stock", all_text)
        self.assertIn("maxItemsPerSearch", all_text)
        self.assertIn("Walmart.com", all_text)
        for node in self.workflow["nodes"]:
            self.assertIn("position", node)
            self.assertIn("typeVersion", node)

    def test_set_node_matches_defaults(self):
        assignments = {
            row["name"]: row
            for row in self.nodes["Set watch settings"]["parameters"]["assignments"]["assignments"]
        }
        expected = {
            "searchTerms": ("string", "air fryer"),
            "categoryUrls": ("string", ""),
            "productUrls": ("string", ""),
            "sort": ("string", "relevance"),
            "minPrice": ("number", 0),
            "maxPrice": ("number", 0),
            "maxItemsPerSearch": ("number", 25),
            "includeDetails": ("boolean", False),
            "minDropPercent": ("number", 0),
            "onlyWalmartSold": ("boolean", False),
            "excludeSponsored": ("boolean", False),
            "keywordFilter": ("string", ""),
            "excludeKeyword": ("string", ""),
            "snapshotDays": ("number", 30),
        }
        for name, (value_type, value) in expected.items():
            self.assertIn(name, assignments)
            self.assertEqual(assignments[name]["type"], value_type)
            self.assertEqual(assignments[name]["value"], value)
        self.assertIn("REPLACE/WITH/YOUR/WEBHOOK", assignments["slackWebhookUrl"]["value"])

    def test_http_node_maps_inputs_to_actor(self):
        params = self.nodes["Run Walmart Scraper"]["parameters"]
        self.assertEqual(
            params["url"],
            "https://api.apify.com/v2/acts/benthepythondev~walmart-scraper/run-sync-get-dataset-items",
        )
        self.assertEqual(params["method"], "POST")
        self.assertEqual(params["authentication"], "genericCredentialType")
        self.assertEqual(params["genericAuthType"], "httpHeaderAuth")
        body = params["body"]
        self.assertTrue(body.startswith("={{ JSON.stringify((function (s) {"))
        self.assertIn("$json", body)
        self.assertIn("searchTerms", body)
        self.assertIn("maxItemsPerSearch", body)
        self.assertIn("includeDetails", body)
        self.assertIn("'air fryer'", body)

    def test_http_body_expression(self):
        body = self.nodes["Run Walmart Scraper"]["parameters"]["body"]
        expression = body[3:-2]
        cases = [
            (
                {"searchTerms": "air fryer"},
                {
                    "searchTerms": ["air fryer"],
                    "sort": "relevance",
                    "maxItemsPerSearch": 25,
                    "includeDetails": False,
                },
            ),
            (
                {
                    "searchTerms": "  Air Fryer \n coffee maker, air fryer ",
                    "sort": "price-low",
                    "maxItemsPerSearch": 5,
                    "includeDetails": True,
                },
                {
                    "searchTerms": ["Air Fryer", "coffee maker"],
                    "sort": "price-low",
                    "maxItemsPerSearch": 5,
                    "includeDetails": True,
                },
            ),
            (
                {
                    "searchTerms": "",
                    "categoryUrls": "https://www.walmart.com/browse/home/air-fryers/4044_90548",
                    "productUrls": "14869163406\nhttps://www.walmart.com/ip/14855071669",
                    "minPrice": 10,
                    "maxPrice": 200,
                    "sort": "price-high",
                    "maxItemsPerSearch": 1000,
                    "includeDetails": "false",
                },
                {
                    "categoryUrls": ["https://www.walmart.com/browse/home/air-fryers/4044_90548"],
                    "productUrls": ["14869163406", "https://www.walmart.com/ip/14855071669"],
                    "sort": "price-high",
                    "minPrice": 10,
                    "maxPrice": 200,
                    "maxItemsPerSearch": 1000,
                    "includeDetails": False,
                },
            ),
            (
                {"searchTerms": "", "categoryUrls": "", "productUrls": ""},
                {
                    "searchTerms": ["air fryer"],
                    "sort": "relevance",
                    "maxItemsPerSearch": 25,
                    "includeDetails": False,
                },
            ),
            (
                {"searchTerms": "air fryer", "maxItemsPerSearch": 10, "minPrice": 0, "maxPrice": 0},
                {
                    "searchTerms": ["air fryer"],
                    "sort": "relevance",
                    "maxItemsPerSearch": 10,
                    "includeDetails": False,
                },
            ),
        ]
        script = (
            "const expr = process.argv[1];"
            "const cases = JSON.parse(process.argv[2]);"
            "const fn = new Function('$json', 'return (' + expr + ')');"
            "console.log(JSON.stringify(cases.map((c) => JSON.parse(fn(c[0])))));"
        )
        proc = subprocess.run(
            ["node", "-e", script, expression, json.dumps(cases)],
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(json.loads(proc.stdout), [case[1] for case in cases])

        invalid_cases = [
            {"searchTerms": "air fryer", "sort": "cheapest"},
            {"searchTerms": "air fryer", "maxItemsPerSearch": 0},
            {"searchTerms": "air fryer", "maxItemsPerSearch": 1001},
            {"searchTerms": "air fryer", "minPrice": 50, "maxPrice": 10},
            {"searchTerms": "air fryer", "includeDetails": "maybe"},
            {"searchTerms": ",".join(f"kw {i}" for i in range(11))},
        ]
        script = (
            "const expr = process.argv[1];"
            "const cases = JSON.parse(process.argv[2]);"
            "const fn = new Function('$json', 'return (' + expr + ')');"
            "console.log(JSON.stringify(cases.map((c) => { try { fn(c); return false; } catch (e) { return true; } })));"
        )
        proc = subprocess.run(
            ["node", "-e", script, expression, json.dumps(invalid_cases)],
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertEqual(json.loads(proc.stdout), [True] * len(invalid_cases))

        parity = [
            (
                {"searchTerms": "air fryer", "maxItemsPerSearch": 25},
                {"search_terms": "air fryer", "max_items_per_search": 25},
            ),
            (
                {
                    "searchTerms": "Air Fryer, coffee maker",
                    "categoryUrls": "https://www.walmart.com/browse/home/air-fryers/4044",
                    "productUrls": "14869163406",
                    "sort": "price-low",
                    "minPrice": 10,
                    "maxPrice": 200,
                    "maxItemsPerSearch": 50,
                    "includeDetails": True,
                },
                {
                    "search_terms": "Air Fryer, coffee maker",
                    "category_urls": "https://www.walmart.com/browse/home/air-fryers/4044",
                    "product_urls": "14869163406",
                    "sort": "price-low",
                    "min_price": 10,
                    "max_price": 200,
                    "max_items_per_search": 50,
                    "include_details": True,
                },
            ),
        ]
        script = (
            "const expr = process.argv[1];"
            "const cases = JSON.parse(process.argv[2]);"
            "const fn = new Function('$json', 'return (' + expr + ')');"
            "console.log(JSON.stringify(cases.map((c) => JSON.parse(fn(c)))));"
        )
        proc = subprocess.run(
            ["node", "-e", script, expression, json.dumps([case[0] for case in parity])],
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        js_payloads = json.loads(proc.stdout)
        for js_payload, kwargs in zip(js_payloads, [case[1] for case in parity]):
            self.assertEqual(js_payload, self.runner.build_input(**kwargs))

    def test_code_node_harness(self):
        proc = subprocess.run(
            ["node", str(ROOT / "tests" / "workflow_code_harness.mjs")],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("all checks passed", proc.stdout)

    def test_runner_build_input(self):
        self.assertEqual(
            self.runner.build_input(),
            {
                "searchTerms": ["air fryer"],
                "sort": "relevance",
                "maxItemsPerSearch": 25,
                "includeDetails": False,
            },
        )
        self.assertEqual(
            self.runner.build_input(search_terms="air fryer", sort="price-low", max_items_per_search=5),
            {
                "searchTerms": ["air fryer"],
                "sort": "price-low",
                "maxItemsPerSearch": 5,
                "includeDetails": False,
            },
        )
        self.assertEqual(
            self.runner.build_input(search_terms="", category_urls="https://www.walmart.com/browse/home/air-fryers/4044", product_urls="14869163406, 14855071669"),
            {
                "categoryUrls": ["https://www.walmart.com/browse/home/air-fryers/4044"],
                "productUrls": ["14869163406", "14855071669"],
                "sort": "relevance",
                "maxItemsPerSearch": 25,
                "includeDetails": False,
            },
        )
        self.assertEqual(
            self.runner.build_input(search_terms="Coffee Maker, air fryer, coffee maker", min_price=10, max_price=200, include_details="true"),
            {
                "searchTerms": ["Coffee Maker", "air fryer"],
                "sort": "relevance",
                "minPrice": 10,
                "maxPrice": 200,
                "maxItemsPerSearch": 25,
                "includeDetails": True,
            },
        )
        self.assertEqual(
            self.runner.build_input(search_terms="  ", max_items_per_search="1000"),
            {
                "searchTerms": ["air fryer"],
                "sort": "relevance",
                "maxItemsPerSearch": 1000,
                "includeDetails": False,
            },
        )
        for kwargs in (
            {"max_items_per_search": 0},
            {"max_items_per_search": 1001},
            {"max_items_per_search": -1},
            {"max_items_per_search": True},
            {"max_items_per_search": "abc"},
            {"sort": "cheapest"},
            {"min_price": -1},
            {"min_price": 50, "max_price": 10},
            {"include_details": "maybe"},
            {"search_terms": ",".join(f"kw {i}" for i in range(11))},
            {"search_terms": "x" * 101},
        ):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                self.runner.build_input(**kwargs)

    def test_runner_settings_and_watch_key(self):
        settings = self.runner.build_settings()
        self.assertEqual(settings, {
            "min_drop_percent": 0,
            "only_walmart_sold": False,
            "exclude_sponsored": False,
            "keyword_filter": "",
            "exclude_keyword": "",
            "snapshot_days": 30,
        })
        payload = self.runner.build_input()
        key = self.runner.watch_key(payload, settings)
        self.assertEqual(key, DEFAULT_WATCH_KEY)
        filters = self.runner.build_settings(
            min_drop_percent="12.5",
            only_walmart_sold="true",
            exclude_sponsored=1,
            keyword_filter="Mainstays, air, mainstays",
            exclude_keyword="refurbished; used",
            snapshot_days=14,
        )
        self.assertEqual(filters, {
            "min_drop_percent": 12.5,
            "only_walmart_sold": True,
            "exclude_sponsored": True,
            "keyword_filter": "Mainstays, air",
            "exclude_keyword": "refurbished, used",
            "snapshot_days": 14,
        })
        self.assertEqual(
            self.runner.watch_key(payload, filters),
            "terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false"
            "|onlywm:true|nosponsor:true|drop:12.5|days:14|kw:air,mainstays|ex:refurbished,used",
        )
        reordered = self.runner.build_settings(
            min_drop_percent=12.5,
            only_walmart_sold=True,
            exclude_sponsored=True,
            keyword_filter="air; MAINStays",
            exclude_keyword="used\nrefurbished",
            snapshot_days=14,
        )
        self.assertEqual(self.runner.watch_key(payload, reordered), self.runner.watch_key(payload, filters))
        self.assertNotEqual(
            self.runner.watch_key(self.runner.build_input(max_items_per_search=50), settings),
            key,
        )
        self.assertNotEqual(
            self.runner.watch_key(
                self.runner.build_input(search_terms="", category_urls="https://www.walmart.com/browse/home/air-fryers/4044"),
                settings,
            ),
            key,
        )
        for kwargs in (
            {"min_drop_percent": -1},
            {"min_drop_percent": 101},
            {"min_drop_percent": "abc"},
            {"min_drop_percent": True},
            {"keyword_filter": "x" * 81},
            {"keyword_filter": ",".join(f"kw{i}" for i in range(21))},
            {"only_walmart_sold": "maybe"},
            {"exclude_sponsored": "maybe"},
            {"snapshot_days": -1},
            {"snapshot_days": 3651},
            {"snapshot_days": True},
        ):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                self.runner.build_settings(**kwargs)

    def test_runner_parse_and_change_detection(self):
        payload = self.runner.build_input()
        settings = self.runner.build_settings()
        key = self.runner.watch_key(payload, settings)
        products = self.runner.parse_products(REAL_ROWS, key, "2026-12-19T08:00:00Z")
        self.assertEqual(len(products), 5)
        self.assertEqual(
            [row["item_id"] for row in products],
            ["21573761890", "19152905422", "14855071669", "14869163406", "21319558393"],
        )
        first = products[0]
        self.assertEqual(first["item_url"], "https://www.walmart.com/ip/3-Quart-Compact-Air-Fryer-with-4-Presets-Black/21573761890")
        self.assertEqual(first["price"], 27.41)
        self.assertIsNone(first["was_price"])
        self.assertEqual(first["availability"], "IN_STOCK")
        self.assertEqual(first["stock_state"], "in_stock")
        self.assertTrue(first["in_stock"])
        self.assertEqual(first["seller_name"], "linman1")
        self.assertEqual(first["query"], "air fryer")
        self.assertEqual(first["total_results"], 2038)
        self.assertEqual(first["source"], "walmart.com")
        rated = next(row for row in products if row["item_id"] == "14869163406")
        self.assertEqual(rated["average_rating"], 4.5)
        self.assertEqual(rated["review_count"], 8560)
        self.assertEqual(rated["seller_name"], "Walmart.com")

        state = {"scopes": {}}
        changes, state = self.runner.detect_changes(
            products, state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in products}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:00:00Z",
        )
        self.assertEqual(len(changes), 5)
        self.assertEqual(self.runner.change_counts(changes)["new"], 5)
        self.assertEqual(changes[0]["item_id"], "21573761890")
        self.assertEqual(changes[0]["change_type"], "new")
        self.assertEqual(changes[0]["previous_availability"], "")
        digest = self.runner.format_digest(changes, "2026-12-19T08:00:00Z")
        self.assertIn("Walmart price update: 5 new products", digest)
        self.assertIn("price: $29.98 | availability: IN_STOCK | seller: Walmart.com | rating: 4.5 (8,560 reviews)", digest)
        self.assertIn("Item: https://www.walmart.com/ip/3-Quart-Compact-Air-Fryer-with-4-Presets-Black/21573761890", digest)
        self.assertIn("Data from Walmart.com processed 2026-12-19T08:00:00Z.", digest)
        self.assertIn("Prices, stock and sellers are a snapshot at run time and vary by Walmart location.", digest)
        self.assertIn(f"Powered by {ACTOR_URL}", digest)

        changes, state = self.runner.detect_changes(
            products, state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in products}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes, [])

        def seed():
            return self.runner.detect_changes(
                products, {"scopes": {}}, watch=key, raw_count=5,
                raw_ids={row["item_id"] for row in products}, complete=True,
                settings=settings, scraped_at="2026-12-19T08:00:00Z",
            )[1]

        def variant(item_id, **updates):
            raw = json.loads(json.dumps(REAL_ROWS))
            for row in raw:
                if row["usItemId"] == item_id:
                    row.update(updates)
            return self.runner.parse_products(raw, key, "2026-12-19T08:05:00Z")

        # Price drop and suppression threshold.
        next_state = seed()
        dropped = variant("14869163406", price=24.98)
        changes, next_state = self.runner.detect_changes(
            dropped, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in dropped}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["change_type"], "price_drop")
        self.assertEqual(changes[0]["previous"]["price"], 29.98)
        self.assertEqual(changes[0]["price"], 24.98)
        self.assertEqual(changes[0]["price_change_pct"], -16.68)
        self.assertEqual(self.runner.format_subject(changes), "Walmart price update: 1 price drop")
        self.assertIn("price: $29.98 -> $24.98 (-16.7%)", self.runner.format_digest(changes))

        drop_filter = self.runner.build_settings(min_drop_percent=20)
        drop_key = self.runner.watch_key(payload, drop_filter)
        filter_state = {"scopes": {drop_key: seed()["scopes"][key]}}
        changes, filter_state = self.runner.detect_changes(
            dropped, filter_state, watch=drop_key, raw_count=5,
            raw_ids={row["item_id"] for row in dropped}, complete=True,
            settings=drop_filter, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes, [])
        self.assertEqual(filter_state["scopes"][drop_key]["14869163406"]["price"], 24.98)

        # Price increase.
        next_state = seed()
        raised = variant("14869163406", price=34.99)
        changes, _ = self.runner.detect_changes(
            raised, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in raised}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes[0]["change_type"], "price_up")
        self.assertEqual(changes[0]["price_change_pct"], 16.71)
        self.assertIn("price: $29.98 -> $34.99 (+16.7%)", self.runner.format_digest(changes))

        # Out of stock and back in stock.
        next_state = seed()
        out_rows = variant("14869163406", availability="OUT_OF_STOCK")
        changes, next_state = self.runner.detect_changes(
            out_rows, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in out_rows}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes[0]["change_type"], "out_of_stock")
        self.assertEqual(changes[0]["previous_availability"], "IN_STOCK")
        self.assertEqual(changes[0]["availability"], "OUT_OF_STOCK")
        self.assertIn("availability: IN_STOCK -> OUT_OF_STOCK", self.runner.format_digest(changes))
        changes, _ = self.runner.detect_changes(
            products, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in products}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:10:00Z",
        )
        self.assertEqual(changes[0]["change_type"], "back_in_stock")
        self.assertIn("availability: OUT_OF_STOCK -> IN_STOCK", self.runner.format_digest(changes))

        # Seller change.
        next_state = seed()
        seller_rows = variant("21573761890", sellerName="Walmart.com")
        changes, _ = self.runner.detect_changes(
            seller_rows, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in seller_rows}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes[0]["change_type"], "seller_changed")
        self.assertIn("seller: linman1 -> Walmart.com", self.runner.format_digest(changes))

        # Name and rating edits become updated.
        next_state = seed()
        edited = variant("14869163406", name="Mainstays Air Fryer 2.2 Quart, 1150W, Black")
        changes, _ = self.runner.detect_changes(
            edited, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in edited}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes[0]["change_type"], "updated")
        self.assertEqual(changes[0]["changed_fields"], "name")
        self.assertIn("name: Mainstays Air Fryer, 2.2 Quart, 1150W, Arctic Black with Non-Stick Basket -> Mainstays Air Fryer 2.2 Quart, 1150W, Black", self.runner.format_digest(changes))

        next_state = seed()
        rated_rows = variant("14869163406", averageRating=4.4)
        changes, _ = self.runner.detect_changes(
            rated_rows, next_state, watch=key, raw_count=5,
            raw_ids={row["item_id"] for row in rated_rows}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes[0]["changed_fields"], "average_rating")
        self.assertIn("rating: 4.5 -> 4.4", self.runner.format_digest(changes))

        # Removal only on complete results, never when capped.
        list_payload = self.runner.build_input(max_items_per_search=10)
        list_key = self.runner.watch_key(list_payload, settings)
        next_state = self.runner.detect_changes(
            products, {"scopes": {}}, watch=list_key, raw_count=5,
            raw_ids={row["item_id"] for row in products}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:00:00Z",
        )[1]
        subset = [row for row in products if row["item_id"] in {"21573761890", "14869163406", "14855071669"}]
        changes, next_state = self.runner.detect_changes(
            subset, next_state, watch=list_key, raw_count=3,
            raw_ids={row["item_id"] for row in subset}, complete=True,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual([item["change_type"] for item in changes], ["removed", "removed"])
        self.assertEqual({item["item_id"] for item in changes}, {"19152905422", "21319558393"})
        self.assertIn("(removed)", self.runner.format_digest(changes))
        self.assertIn("product missing from a complete run", self.runner.format_digest(changes))
        self.assertNotIn("19152905422", next_state["scopes"][list_key])
        changes, _ = self.runner.detect_changes(
            subset, {"scopes": {list_key: next_state["scopes"][list_key]}}, watch=list_key,
            raw_count=3, raw_ids={row["item_id"] for row in subset}, complete=False,
            settings=settings, scraped_at="2026-12-19T08:05:00Z",
        )
        self.assertEqual(changes, [])

        # snapshotDays prunes entries not seen for that many days on capped runs.
        prune_settings = self.runner.build_settings(snapshot_days=30)
        prune_payload = self.runner.build_input(max_items_per_search=2)
        prune_key = self.runner.watch_key(prune_payload, prune_settings)
        prune_state = {"scopes": {prune_key: {"99999999999": {"item_id": "99999999999", "name": "Old item", "last_seen": "2020-01-01T00:00:00Z"}}}}
        changes, prune_state = self.runner.detect_changes(
            products, prune_state, watch=prune_key, raw_count=5,
            raw_ids={row["item_id"] for row in products}, complete=False,
            settings=prune_settings, scraped_at="2026-12-19T08:00:00Z",
        )
        self.assertEqual(len(changes), 5)
        self.assertNotIn("99999999999", prune_state["scopes"][prune_key])
        self.assertEqual(len(prune_state["scopes"][prune_key]), 5)

        # Local filters.
        by_keyword = self.runner.build_settings(keyword_filter="mainstays")
        self.assertEqual(
            [row["item_id"] for row in products if self.runner.matches_filters(row, by_keyword)],
            ["14855071669", "14869163406"],
        )
        by_exclude = self.runner.build_settings(exclude_keyword="mainstays")
        self.assertEqual(len([row for row in products if self.runner.matches_filters(row, by_exclude)]), 3)
        walmart_only = self.runner.build_settings(only_walmart_sold=True)
        self.assertEqual(
            [row["item_id"] for row in products if self.runner.matches_filters(row, walmart_only)],
            ["14855071669", "14869163406"],
        )
        sponsored_raw = json.loads(json.dumps(REAL_ROWS))
        for row in sponsored_raw:
            if row["usItemId"] == "14869163406":
                row["isSponsored"] = True
        sponsored = self.runner.parse_products(sponsored_raw, key, "2026-12-19T08:00:00Z")
        no_sponsored = self.runner.build_settings(exclude_sponsored=True)
        self.assertEqual(len([row for row in sponsored if self.runner.matches_filters(row, no_sponsored)]), 4)

    def test_is_complete(self):
        payload = self.runner.build_input(max_items_per_search=25)
        self.assertTrue(self.runner.is_complete(REAL_ROWS, payload))
        self.assertFalse(self.runner.is_complete(REAL_ROWS, self.runner.build_input(max_items_per_search=5)))
        self.assertFalse(self.runner.is_complete([], payload))
        self.assertFalse(self.runner.is_complete([{"status": "no_results"}], payload))
        product_payload = self.runner.build_input(search_terms="", product_urls="14869163406", max_items_per_search=5)
        product_rows = [REAL_ROWS[0]]
        self.assertTrue(self.runner.is_complete(product_rows, product_payload))
        two_terms = self.runner.build_input(search_terms="air fryer, coffee maker", max_items_per_search=5)
        self.assertFalse(self.runner.is_complete(REAL_ROWS, two_terms))
        cat_payload = self.runner.build_input(search_terms="", category_urls="https://www.walmart.com/browse/home/air-fryers/4044", max_items_per_search=5)
        cat_row = dict(REAL_ROWS[0], searchTerm=None, categoryUrl="https://www.walmart.com/browse/home/air-fryers/4044")
        self.assertTrue(self.runner.is_complete([cat_row], cat_payload))
        self.assertFalse(self.runner.is_complete([cat_row] * 5, cat_payload))

    def test_cli_dry_run(self):
        proc = subprocess.run(
            [
                sys.executable, str(RUNNER_PATH), "--dry-run",
                "--search-terms", "air fryer, coffee maker",
                "--sort", "price-low",
                "--max-items-per-search", "10",
                "--min-price", "10",
                "--max-price", "200",
                "--include-details", "true",
                "--min-drop-percent", "10",
                "--only-walmart-sold", "true",
                "--exclude-sponsored", "true",
                "--keyword-filter", "mainstays",
                "--exclude-keyword", "refurbished, used",
                "--snapshot-days", "14",
                "--state-file", "walmart-state.json",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["input"], {
            "searchTerms": ["air fryer", "coffee maker"],
            "sort": "price-low",
            "minPrice": 10,
            "maxPrice": 200,
            "maxItemsPerSearch": 10,
            "includeDetails": True,
        })
        self.assertEqual(
            payload["watch_key"],
            "terms:air fryer,coffee maker|cat:|prod:|sort:price-low|limit:10|min:10|max:200"
            "|details:true|onlywm:true|nosponsor:true|drop:10|days:14|kw:mainstays|ex:refurbished,used",
        )
        self.assertEqual(payload["state_file"], "walmart-state.json")
        self.assertEqual(payload["settings"], {
            "min_drop_percent": 10,
            "only_walmart_sold": True,
            "exclude_sponsored": True,
            "keyword_filter": "mainstays",
            "exclude_keyword": "refurbished, used",
            "snapshot_days": 14,
        })

        for args in (
            ["--max-items-per-search", "0"],
            ["--sort", "cheapest"],
            ["--min-drop-percent", "101"],
            ["--snapshot-days", "-1"],
            ["--min-price", "50", "--max-price", "10"],
        ):
            proc = subprocess.run(
                [sys.executable, str(RUNNER_PATH), "--dry-run", *args],
                cwd=ROOT, text=True, capture_output=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 2, args)
            self.assertIn("Invalid input", proc.stderr)

    def test_cli_against_mock_apify_endpoint(self):
        captured: list[dict] = []
        responses: list[tuple[int, object]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                captured.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "body": json.loads(raw) if raw else None,
                    "probe": self.headers.get("X-IE-Probe"),
                })
                status, payload = responses.pop(0) if responses else (200, [])
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{server.server_port}/run-sync"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = pathlib.Path(tmp)
                state_file = tmp_path / "state.json"
                output_file = tmp_path / "out.json"
                digest_file = tmp_path / "digest.txt"
                github_file = tmp_path / "github.txt"
                base_args = [
                    sys.executable, str(RUNNER_PATH),
                    "--token", "test-token",
                    "--endpoint", endpoint,
                    "--search-terms", "air fryer",
                    "--state-file", str(state_file),
                    "--output", str(output_file),
                    "--digest-output", str(digest_file),
                    "--github-output", str(github_file),
                    "--now", "2026-12-19T08:00:00Z",
                ]

                responses.append((200, REAL_ROWS))
                proc = subprocess.run(base_args, cwd=ROOT, text=True, capture_output=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(captured[0]["authorization"], "Bearer test-token")
                self.assertIn("timeout=300&format=json&clean=true", captured[0]["path"])
                self.assertEqual(captured[0]["body"], {
                    "searchTerms": ["air fryer"],
                    "sort": "relevance",
                    "maxItemsPerSearch": 25,
                    "includeDetails": False,
                })
                self.assertIsNone(captured[0]["probe"])
                rows = json.loads(output_file.read_text(encoding="utf-8"))
                self.assertEqual(len(rows), 5)
                self.assertEqual(rows[0]["change_type"], "new")
                self.assertIn("Walmart price update: 5 new products", digest_file.read_text(encoding="utf-8"))
                gh = github_file.read_text(encoding="utf-8")
                self.assertIn("count=5", gh)
                self.assertIn("new_count=5", gh)
                self.assertIn("price_drop_count=0", gh)
                self.assertIn("digest<<WM_WATCH_EOF", gh)
                self.assertIn(f"watch_key={DEFAULT_WATCH_KEY}", gh)
                self.assertEqual(len(json.loads(state_file.read_text(encoding="utf-8"))["scopes"]), 1)

                modified = json.loads(json.dumps(REAL_ROWS))
                for row in modified:
                    if row["usItemId"] == "14869163406":
                        row["price"] = 24.98
                modified.pop()
                responses.append((200, modified))
                proc = subprocess.run(base_args, cwd=ROOT, text=True, capture_output=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                rows = json.loads(output_file.read_text(encoding="utf-8"))
                self.assertEqual(sorted(row["change_type"] for row in rows), ["price_drop", "removed"])
                self.assertIn("1 price drop, 1 removed", proc.stdout)
                self.assertIn("price: $29.98 -> $24.98 (-16.7%)", proc.stdout)

                responses.append((200, [{"status": "no_results"}]))
                proc = subprocess.run(base_args + ["--probe"], cwd=ROOT, text=True, capture_output=True, timeout=60)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(captured[2]["probe"], "1")
                self.assertEqual(json.loads(output_file.read_text(encoding="utf-8")), [])
                self.assertIn("Walmart price watch: 0 changes", proc.stdout)

                responses.append((500, {"error": "boom"}))
                proc = subprocess.run(base_args, cwd=ROOT, text=True, capture_output=True, timeout=60)
                self.assertEqual(proc.returncode, 1)
                self.assertIn("HTTP 500", proc.stderr)
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_requires_token(self):
        env = dict(os.environ)
        env.pop("APIFY_TOKEN", None)
        env.pop("WALMART_APIFY_TOKEN", None)
        proc = subprocess.run(
            [sys.executable, str(RUNNER_PATH), "--max-items-per-search", "5"],
            cwd=ROOT, text=True, capture_output=True, timeout=60, env=env,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("APIFY_TOKEN", proc.stderr)

    def test_committed_real_run_and_snapshot(self):
        self.assertEqual(len(REAL_ROWS), 5)
        ids = {str(row["usItemId"]) for row in REAL_ROWS}
        self.assertEqual(ids, {"21573761890", "19152905422", "14855071669", "14869163406", "21319558393"})
        row = next(row for row in REAL_ROWS if row["usItemId"] == "14869163406")
        self.assertEqual(row["price"], 29.98)
        self.assertEqual(row["sellerName"], "Walmart.com")
        self.assertEqual(row["availability"], "IN_STOCK")
        input_row = json.loads((ROOT / "examples" / "input-real-run.json").read_text(encoding="utf-8"))
        self.assertEqual(input_row, {"searchTerms": ["air fryer"], "maxItemsPerSearch": 5, "sort": "price-low"})
        snapshot = json.loads((ROOT / "data" / "actor.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["actor"], "benthepythondev/walmart-scraper")
        self.assertEqual(snapshot["actor_id"], "ZxlYjdY6TEaSxkbJX")
        self.assertEqual(snapshot["store_url"], ACTOR_URL)
        self.assertEqual(snapshot["mcp_url"], "https://mcp.apify.com/?tools=benthepythondev/walmart-scraper")
        prices = {event["event"]: event["price_usd"] for event in snapshot["pricing_events"]}
        self.assertEqual(prices["apify-actor-start"], 0.00005)
        self.assertEqual(prices["apify-default-dataset-item"], 0.001)
        self.assertEqual(prices["product-details"], 0.003)

    def test_docs_and_metadata(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for needle in (
            "Walmart Price Watch",
            ACTOR_URL,
            "Import from File",
            "Authorization: Bearer",
            "GitHub Action",
            "FAQ",
            "$0.85",
            "$0.001",
            "$0.003",
            "$0.00005",
            "price_drop",
            "back_in_stock",
            "out_of_stock",
            "seller_changed",
            "removed",
            "walmartPriceSeen",
            "Data from Walmart.com",
            "Powered by",
            "Terms of Use",
        ):
            self.assertIn(needle, readme)
        for rival in (
            "memo23/walmart-scraper",
            "topapi/walmart-scraper",
            "automation-lab/walmart-scraper",
            "epctex/walmart-scraper",
            "pnda/walmart-scraper",
            "johnvc/walmart-api",
        ):
            self.assertIn(rival, readme)
        research = (ROOT / "docs" / "listing-research.md").read_text(encoding="utf-8")
        for needle in (
            "# Listing research:",
            "## Search terms",
            "## Rivals",
            "## Applied",
            "## Feature baseline",
            "## AI search (GEO/AEO)",
            "## Rank after live",
        ):
            self.assertIn(needle, research)
        for rival in (
            "memo23/walmart-scraper",
            "topapi/walmart-scraper",
            "automation-lab/walmart-scraper",
            "epctex/walmart-scraper",
            "pnda/walmart-scraper",
        ):
            self.assertIn(rival, research)
        launch = (ROOT / "docs" / "launch-plan.md").read_text(encoding="utf-8")
        for needle in ("# Launch week:", "## Day 1", "## Day 2-3", "## Day 4-7", "## Measure"):
            self.assertIn(needle, launch)
        llms = (ROOT / "llms.txt").read_text(encoding="utf-8")
        self.assertIn("Walmart Price Watch", llms)
        self.assertIn(ACTOR_URL, llms)
        action = (ROOT / "action.yml").read_text(encoding="utf-8")
        for needle in (
            "using: composite", "apify_token", "github.action_path", "state_file", "digest_path",
            "search_terms", "category_urls", "product_urls", "sort", "min_price", "max_price",
            "max_items_per_search", "include_details", "min_drop_percent", "only_walmart_sold",
            "exclude_sponsored", "keyword_filter", "exclude_keyword", "snapshot_days",
        ):
            self.assertIn(needle, action)
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text(encoding="utf-8"))

    def test_no_prohibited_links_or_credentials(self):
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".git" in path.parts or "tests" in path.parts:
                continue
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for bad in PROHIBITED:
                self.assertNotIn(bad, text.lower(), f"prohibited text {bad!r} in {path.relative_to(ROOT)}")


if __name__ == "__main__":
    unittest.main()
