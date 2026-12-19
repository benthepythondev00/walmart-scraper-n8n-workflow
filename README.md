# Walmart Price Watch: n8n Workflow and GitHub Action

An importable **n8n workflow** and matching **GitHub Action** that run the [Walmart Scraper](https://apify.com/benthepythondev/walmart-scraper) Apify Actor on a schedule, keep a snapshot of every product, and report price drops, price increases, restocks, stock-outs, seller changes, new products, edits and removals to Slack and Google Sheets. It is built for ecommerce and pricing teams, dropshippers, resellers, brand and category managers, deal newsletters and analysts watching walmart.com products.

The workflow calls the Actor with one Apify API token. It needs no Walmart login, no cookie, no LLM provider key and no database. If nothing changed, the Code node returns no items and the Slack and Sheets nodes are skipped. Every row keeps the original Walmart product URL, and the digest carries the Walmart.com attribution and a "Powered by" link to the Actor.

## What is in this repository

- `workflows/walmart-price-monitor.json`: importable n8n workflow with sticky notes, a Set node for every watch setting, an HTTP Request to the Actor run-sync endpoint, a Code node with snapshot change detection, a Slack digest node, a Split Out node and a Google Sheets append node.
- `action.yml` and `scripts/run_walmart_watch.py`: composite GitHub Action and standard-library Python CLI that run the same Actor, apply the same filters and snapshot logic, and write a JSON array, a plain-text digest and a JSON state file.
- `examples/real-run.json`: five raw rows returned by a live Actor run on 19 December 2026 with input `{"searchTerms": ["air fryer"], "maxItemsPerSearch": 5, "sort": "price-low"}`.
- `examples/input-real-run.json`: the input used for that live run.
- `data/actor.json`: snapshot of the public Apify Store metadata and active pay-per-event pricing, checked by `scripts/generate_snapshot.py --check`.
- `tests/`: offline tests for the workflow JSON, the Code node logic, the runner CLI, the mock Apify endpoint, the real-run fixtures, the docs and the bundle.
- `docs/listing-research.md` and `docs/launch-plan.md`: listing research and launch notes.
- `llms.txt`: short machine-readable summary for AI assistants and crawlers.

## Quick start in n8n

1. Create an n8n **HTTP Request** credential of type **Header Auth**. Set the header name to `Authorization` and the value to `Bearer YOUR_APIFY_TOKEN` (the full header looks like `Authorization: Bearer YOUR_APIFY_TOKEN`). Never paste a token into the workflow JSON.
2. In n8n, create a new workflow, choose **Import from File** and select `workflows/walmart-price-monitor.json`.
3. Open **Set watch settings** and edit the values. The defaults search `air fryer`, take 25 products, keep every change, only treat drops of any size as alerts, keep snapshot rows for 30 days and leave a Slack webhook placeholder.
4. Select your Header Auth credential on **Run Walmart Scraper**.
5. Replace the Slack webhook URL in **Set watch settings** and the Google Sheet ID on **Append to Google Sheets**. Disable either destination node if you only need one.
6. Click **Execute workflow** once to confirm rows and seed the snapshot, then activate **Daily schedule**.

The schedule runs once a day at 08:00. The first run marks every returned product as `new`; later runs report only changes.

## Watch settings

| Setting | Default | What it does |
|---|---|---|
| `searchTerms` | `air fryer` | Comma or newline separated Walmart search terms. Leave it, `categoryUrls` and `productUrls` all empty to use the default search. |
| `categoryUrls` | empty | Walmart category links (`walmart.com/browse/...` or `/cp/...`). |
| `productUrls` | empty | Walmart product links (`walmart.com/ip/...`) or item ids. Each requested product is returned with its full record. |
| `sort` | `relevance` | One of `relevance`, `price-low`, `price-high`, `best-seller`, `rating`, `newest`. |
| `minPrice` | `0` | Minimum price in USD. `0` disables the bound. |
| `maxPrice` | `0` | Maximum price in USD. `0` disables the bound. |
| `maxItemsPerSearch` | `25` | Products per search or category, 1 to 1000. Walmart shows at most 25 pages, about 1,000 products. |
| `includeDetails` | `false` | Adds model, UPC, images, description, highlights, specifications, star counts and the first ten reviews. Charged per full record. |
| `minDropPercent` | `0` | Price drops below this percent are hidden from the output while the snapshot still updates. `0` reports every drop. |
| `onlyWalmartSold` | `false` | Keeps only products sold by `Walmart.com`, dropping marketplace sellers. |
| `excludeSponsored` | `false` | Drops sponsored placements from the output and snapshot. |
| `keywordFilter` | empty | Comma or newline separated words kept when any appears in item id, name, brand, seller, type, query, UPC or model. Case-insensitive. |
| `excludeKeyword` | empty | Comma or newline separated words that drop a row when any matches the same fields. |
| `snapshotDays` | `30` | Prunes snapshot entries not seen for this many days. `0` keeps them forever. |
| `slackWebhookUrl` | placeholder | Slack incoming webhook used by **Send Slack digest**. |

The HTTP Request sends `searchTerms`, `categoryUrls`, `productUrls`, `sort`, `minPrice`, `maxPrice`, `maxItemsPerSearch` and `includeDetails` to the Actor input schema. Local filters and `minDropPercent` run in the Code node after the Actor saves rows, so they do not lower the Apify event charge.

## How change detection works

Each run normalizes the Actor rows, applies the local filters, and compares every product with the previous snapshot stored in n8n workflow static data under `walmartPriceSeen`. The GitHub Action and CLI store the same data in a JSON state file (default `walmart-state.json`).

The snapshot is keyed by the watch scope and by Walmart's `usItemId`. A watch scope is built from every input and filter setting, so changing a search, a category link, a product link, a price bound, a filter or the sort order starts a separate snapshot and does not mix with the old one.

Tracked fields are `name`, `price`, `was_price`, `availability`, `seller_name` and `average_rating`. Each changed row gets one `change_type`:

| Change type | When it fires |
|---|---|
| `price_drop` | The current price is lower than the previous price. |
| `price_up` | The current price is higher than the previous price. |
| `back_in_stock` | The product moved from an out-of-stock state to an in-stock state. |
| `out_of_stock` | The product moved from an in-stock state to an out-of-stock state. |
| `seller_changed` | The seller name changed (for example from a marketplace seller to Walmart.com). |
| `new` | The product was not in this watch scope before. |
| `updated` | The title, was price or rating changed without a higher-priority change. |
| `removed` | A previously seen product is missing from a complete search or category result. |

Rows are sorted with price drops first, then back-in-stock, stock-outs, new products, price increases, seller changes, edits and removals.

### Capped runs and empty runs

A search or category source that returns `maxItemsPerSearch` rows is treated as capped. Capped runs never report `removed` rows, because a product can fall off the end of the result set without being delisted. An empty response or the Actor's `no_results` marker produces no changes and keeps the snapshot. If no changes are found, the Code node returns no items, so Slack and Google Sheets are skipped.

`productUrls` watches have no pagination cap. A missing product link is reported as `removed` on a successful run where other rows were returned.

### Snapshot retention

Snapshot entries carry `first_seen` and `last_seen`. When `snapshotDays` is greater than zero, entries whose `last_seen` is older than the cutoff are pruned after the run. Products seen on the current run are always kept.

## Output fields

The workflow and CLI turn each Actor row into one flat record for Google Sheets, JSON and CSV:

| Field | Example |
|---|---|
| `item_id` | `14869163406` |
| `item_url` | `https://www.walmart.com/ip/Mainstays-Air-Fryer-2-2-Quart-1150W-Arctic-Black-with-Non-Stick-Basket/14869163406` |
| `name` | `Mainstays Air Fryer, 2.2 Quart, 1150W, Arctic Black with Non-Stick Basket` |
| `brand` | empty unless the Actor returns a brand or `includeDetails` is on |
| `price` | `29.98` |
| `was_price` | `null` or a number |
| `unit_price` | `$0.30/oz` or empty |
| `price_range` | range text when Walmart returns one |
| `average_rating` | `4.5` |
| `review_count` | `8560` |
| `availability` | `IN_STOCK` |
| `stock_state` | `in_stock`, `out_of_stock` or `unknown` |
| `in_stock` | `true`, `false` or `null` |
| `seller_name` | `Walmart.com` |
| `seller_id` | Walmart seller id |
| `product_type` | `Air Fryers` |
| `image` | Walmart image URL |
| `is_sponsored` | `false` |
| `upc` | present when `includeDetails` is on or product links are used |
| `model` | present when `includeDetails` is on or product links are used |
| `position` | `1` |
| `query` | `air fryer`, the category link or empty |
| `total_results` | `2038` |
| `source` | `walmart.com` |
| `scraped_at` | ISO timestamp for the run |
| `watch_key` | scope key |
| `change_type` | `new`, `price_drop`, `price_up`, `back_in_stock`, `out_of_stock`, `seller_changed`, `updated` or `removed` |
| `changed_fields` | comma separated tracked fields that changed |
| `previous` | object with the previous values of changed fields |
| `previous_availability` | availability before the change |
| `price_change_pct` | signed percentage, for example `-16.68` |
| `first_seen` | first time the item entered this watch scope |
| `last_seen` | last time the item was seen |

The full Actor record stays in the Apify dataset and is reachable from the preserved Walmart product URL.

### Digest example

An example digest for a drop from `$29.98` to `$24.98` on a product from the live example run:

```text
Walmart price update: 1 price drop

1. Mainstays Air Fryer, 2.2 Quart, 1150W, Arctic Black with Non-Stick Basket (price drop)
price: $29.98 -> $24.98 (-16.7%)
availability: IN_STOCK | seller: Walmart.com | rating: 4.5 (8,560 reviews)
Item: https://www.walmart.com/ip/Mainstays-Air-Fryer-2-2-Quart-1150W-Arctic-Black-with-Non-Stick-Basket/14869163406

Data from Walmart.com processed 2026-12-19T08:00:00Z. Prices, stock and sellers are a snapshot at run time and vary by Walmart location.
Powered by https://apify.com/benthepythondev/walmart-scraper
```

## Cost

Pricing checked on 19 December 2026 on the [Walmart Scraper Store page](https://apify.com/benthepythondev/walmart-scraper):

- The Store page lists the Actor from `$0.85` per 1,000 products, the Gold tier rate.
- On the Free plan, `apify-default-dataset-item` costs `$0.001` per saved product row, `product-details` adds `$0.003` per full product record and `apify-actor-start` costs `$0.00005` per run start. Bronze is `$0.00095` per product, Silver `$0.00090` and Gold and above `$0.00085`; full records cost `$0.00285`, `$0.00270` and `$0.00255` on those tiers.
- A 25-product search run without details costs about `$0.025` on Free (`25 x $0.001` plus the `$0.00005` start). A 100-product run costs about `$0.10`.
- A 25-product run with `includeDetails` costs about `$0.10` on Free (`25 x $0.004` plus the start). Product-link runs always return full records and pay the product-details rate.
- Local filters and `minDropPercent` run after the Actor saves rows, so a filtered row is still charged.

The Actor's live pricing is stored in `data/actor.json` and checked by `scripts/generate_snapshot.py --check`.

## Coverage and scope

- **walmart.com (US) only**, read at Walmart's default location. Prices, stock and sellers are a snapshot of the moment the run reads them and vary by Walmart store or location.
- **Depth:** Walmart shows at most 25 pages per search or category, about 1,000 products, even when it counts more. Split large watches by category or price range.
- **Reviews:** a full record holds the first ten reviews Walmart shows on the product page; `numberOfReviews` and `ratingCounts` are the full counts.
- **Inputs:** search terms, category links and product links or item ids, with sort and price bounds. The Actor accepts at most 10 search terms, 10 category links and 50 product links in this workflow's validation.
- **Not included:** Walmart.ca or other international sites, a store or ZIP selector, structured filters beyond sort and price, seller offers or seller contact details, barcode or UPC search input, and reviews past the first ten. Those gaps show up in the comparison table below and in the listing research.
- **Rows returned:** name, brand, price, was price, unit price, price range, rating, review count, availability, seller, product type, image, sponsored flag, position, query and total results. `includeDetails` adds model, UPC, currency, star counts, category path, images, description, highlights, specifications and reviews.
- **Deduplication:** the Actor keeps one row per `usItemId` per run, so a sponsored and organic duplicate does not appear twice in one run.

## GitHub Action

The same repository ships a composite GitHub Action for scheduled or CI runs without n8n:

```yaml
name: Walmart price watch

on:
  schedule:
    - cron: "0 8 * * *"
  workflow_dispatch:

jobs:
  walmart:
    runs-on: ubuntu-latest
    steps:
      - uses: benthepythondev00/walmart-scraper-n8n-workflow@v1.0.0
        with:
          apify_token: ${{ secrets.APIFY_TOKEN }}
          search_terms: "air fryer"
          max_items_per_search: "25"
          min_drop_percent: "10"
          only_walmart_sold: "true"
          exclude_sponsored: "true"
          state_file: "walmart-state.json"
          output_path: "walmart-products.json"
          digest_path: "walmart-digest.txt"
```

The Action writes the JSON array to `output_path`, the plain-text digest to `digest_path` and exposes `count`, per-change counts, `digest`, `output_path` and `digest_path` as step outputs. Use the digest in a Slack or email step.

GitHub Actions runners are temporary. To keep change detection between runs, restore and save `state_file` with `actions/cache` or `actions/upload-artifact`. The Action does not commit the state file to your repository.

Run the same runner locally with Python 3.9 or newer:

```bash
APIFY_TOKEN=your_token python3 scripts/run_walmart_watch.py \
  --search-terms "air fryer" \
  --max-items-per-search 25 \
  --min-drop-percent 10 \
  --only-walmart-sold true \
  --state-file walmart-state.json \
  --output walmart-products.json \
  --digest-output walmart-digest.txt
```

The runner exits `0` on a successful run, including zero changes, `1` on an Apify or network error and `2` on invalid input.

## How this compares with other Walmart scrapers and workflow templates

| Solution | Price | Users and rating | What it does | Missing from it |
|---|---|---|---|---|
| [memo23/walmart-scraper](https://apify.com/memo23/walmart-scraper) | from `$0.80` per 1,000 products | 520 total, 469 monthly, 0 ratings | walmart.com and walmart.ca, store or state pricing, search, category, brand, UPC and item inputs, reviews, seller offers with contact details, variants and specs | No importable n8n workflow, snapshot diff, Slack digest, Sheets append or GitHub Action |
| [topapi/walmart-scraper](https://apify.com/topapi/walmart-scraper) | from `$0.63` per 1,000 products | 441 total, 420 monthly, 0 ratings | Search, category and product inputs with product details, reviews and seller profiles | No workflow, snapshot, digest or Action |
| [automation-lab/walmart-scraper](https://apify.com/automation-lab/walmart-scraper) | from `$0.96` per 1,000 products scraped | 715 total, 223 monthly, 0 ratings | Prices, deals, stock, sellers, ratings, UPC, specs and variants; a search-page event starts on 31 December 2026 | No workflow, snapshot, digest or Action |
| [epctex/walmart-scraper](https://apify.com/epctex/walmart-scraper) | from `$2.90` per 1,000 results plus platform usage | 1,356 total, 55 monthly, 2.42/5 from 9 ratings | Full product detail data from Walmart searches, categories and product pages | No workflow, snapshot, digest or Action; lower Store rating |
| [pnda/walmart-scraper](https://apify.com/pnda/walmart-scraper) | from `$3.90` per 1,000 results | 38 total, 37 monthly, 4.0/5 from 2 ratings | Price tracker with products, prices, availability and GTIN | No workflow, snapshot, digest or Action |
| [johnvc/walmart-api](https://apify.com/johnvc/walmart-api) | from `$0.60` per 1,000 products returned | 291 total, 31 monthly, 0 ratings | Product search, details, reviews and seller offers | The existing [n8n template 18052](https://n8n.io/workflows/18052/) uses this Actor for a weekly search append to Google Sheets tabs; it has no snapshot diff, Slack digest, removal alerts or GitHub Action |
| **This repository** | `$0.001` per product row plus `$0.003` per full record on Free (`$0.85` per 1,000 from Gold) | runs on [`benthepythondev/walmart-scraper`](https://apify.com/benthepythondev/walmart-scraper) | Importable n8n workflow, composite GitHub Action, JSON state file, snapshot change detection, Slack digest, Google Sheets append, local seller and sponsored filters, capped-run protection | No store or ZIP selector, Walmart.ca, seller offers or reviews past the first ten; those stay in the Actor dataset limitation |

The n8n template search on 19 December 2026 returned five Walmart templates. Only template 18052 uses an Apify Walmart Actor, and it uses `johnvc~walmart-api`, not this Actor. The other four use ScrapeOps, Scrapio, ScraperAPI or an OpenAI chain. None is an importable workflow for `benthepythondev/walmart-scraper`, and none reports price changes from a stored snapshot.

## Walmart data and terms

The Actor reads public product data Walmart shows to any visitor. Walmart's [Terms of Use](https://corporate.walmart.com/terms-of-use) state that users agree "not to use or attempt to use any engine, software, tool, agent or other device or mechanism (including without limitation browsers, spiders, robots, avatars or intelligent agents) to navigate or search this Site other than the search engine and search agents available from Walmart on this Site and other than generally available third party web browsers." Read the current terms and check whether your use is permitted before running the Actor or using its output.

This project and the Actor are not affiliated with or endorsed by Walmart. Data is from Walmart.com, is processed and modified by this workflow, and was read at the time stamped in `scraped_at`. Walmart prices and stock change often and vary by location. Do not use the output in a way that violates Walmart's terms or applicable law.

## FAQ

**What does this workflow do?**
It runs the Walmart Scraper Apify Actor on a schedule, stores a snapshot of the returned products and sends a digest of price drops, price increases, restocks, stock-outs, seller changes, new products, edits and removals to Slack and Google Sheets.

**Who is it for?**
Ecommerce and pricing teams, dropshippers, resellers, brand and category managers, deal newsletters and analysts tracking walmart.com products.

**Is there an n8n workflow for walmart-scraper?**
Yes. `workflows/walmart-price-monitor.json` is an importable n8n workflow for `benthepythondev/walmart-scraper`. On 19 December 2026 the n8n template search returned five Walmart templates, and only template 18052 used an Apify Walmart Actor, the separate `johnvc/walmart-api` Actor, for weekly Google Sheets tabs.

**How do I get Walmart price drop or stock alerts?**
Import the workflow, add your Apify token in a Header Auth credential, set the search terms or links and the Slack webhook, run it once to seed the snapshot and activate the daily schedule. The Code node reports only changes after the first run.

**Can I run it from GitHub Actions?**
Yes. Use the composite Action in `action.yml` with an `APIFY_TOKEN` secret and persist `state_file` between runs with a cache or artifact step.

**How much does a run cost?**
On the Free plan, `$0.001` per saved product row, `$0.003` more per full product record with `includeDetails` or product links, and `$0.00005` per run start. A 25-product search run without details is about `$0.025`; with details it is about `$0.10`. The Store page listed the Actor from `$0.85` per 1,000 products on 19 December 2026.

**Does it need a Walmart account or API key?**
No Walmart account, cookie or API key. It needs one Apify API token to run the Actor.

**Can I watch specific products or categories instead of a search?**
Yes. Put category links in `categoryUrls` and product links or item ids in `productUrls`. Leave all three source fields empty to search `air fryer`.

**Can I ignore marketplace sellers or sponsored rows?**
Set `onlyWalmartSold` to `true` to keep only `Walmart.com` seller rows and `excludeSponsored` to `true` to drop sponsored placements before snapshotting. The Actor already deduplicates `usItemId` within a run, so the same item does not appear twice in one run.

**Why did a product not show up as removed?**
A run that returns `maxItemsPerSearch` rows for a search or category is treated as capped, and capped runs never report removals. Empty runs and `no_results` responses also report nothing. Removals fire only when a complete result drops a previously seen product.

**Which products can it monitor?**
Walmart.com (US) searches, category pages and product links at Walmart's default location. It does not take a store or ZIP code, does not read Walmart.ca and does not return seller offers or reviews past the first ten shown on a product page.

**Can I use it from an AI agent?**
The Actor is available through Apify MCP at `https://mcp.apify.com/?tools=benthepythondev/walmart-scraper`. This repository supplies the scheduled n8n and GitHub Actions layer around it.

## License

MIT License. See `LICENSE`.

Data from Walmart.com processed by this workflow. Powered by [Walmart Scraper](https://apify.com/benthepythondev/walmart-scraper).
