# Launch week: Walmart Price Watch with n8n, Slack and Google Sheets (github)

Date: 2026-12-19

## Day 1

- Engine job publishes `benthepythondev00/walmart-scraper-n8n-workflow`, pushes the verified bundle, creates the `v1.0.0` release for the GitHub Action, reads back the raw README, workflow JSON, runner and `action.yml`, verifies the public repository and release pages, and records the route through the job's `record_route` callback with checkout URL `https://apify.com/benthepythondev/walmart-scraper`.
- Engine job adds repository topics for `n8n`, `n8n-workflow`, `walmart`, `walmart-scraper`, `price-monitor`, `price-tracker`, `ecommerce`, `apify`, `github-actions`, `workflow-automation`, `slack` and `google-sheets`.

## Day 2-3

- Engine job reads GitHub repository traffic (views, clones), stars, forks and release downloads for `walmart-scraper-n8n-workflow`.
- Draft for Ben only: one short factual reply in an n8n community thread where someone asks for Walmart price monitoring, Walmart stock alerts or an Apify to n8n price watch, disclosing authorship and linking the repository. No unsolicited posts and no n8n template submission, since n8n template submissions are skipped per Ben 2026-10-06.
- Engine job watches Apify Actor runs for `walmart-scraper` and refreshes the real-run example and README run date after later successful runs with `X-IE-Probe: 1`.

## Day 4-7

- Engine job compares the Apify Actor run count for `walmart-scraper` with the day 1 baseline (219 total runs, 2 total users and 0 monthly users on 2026-12-19 after the live example run) to check for referral runs.
- Engine job refreshes `data/actor.json` if Apify pricing or metadata drifts.
- Engine job answers any GitHub issue with setup problems and fixes the workflow JSON or runner if a real import error is reported.
- If referral runs appear, draft a follow-up proposal to add structured source filters (brand, stock, deal, seller and rating) and a store or ZIP selector to the Actor so the workflow can target more than the default location and first `maxItemsPerSearch` rows.

## Measure

- GitHub repository views: at least 50 by day 7
- GitHub clones and release downloads: at least 10 by day 7
- New Apify runs for `walmart-scraper`: at least 1 attributable to the repository by day 7
- Workflow import or CLI failures reported: 0 unresolved by day 7
