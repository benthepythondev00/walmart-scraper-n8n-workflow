import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const workflow = JSON.parse(
  fs.readFileSync(path.join(root, 'workflows', 'walmart-price-monitor.json'), 'utf8')
);
const node = workflow.nodes.find((item) => item.type === 'n8n-nodes-base.code');
assert.ok(node, 'workflow must contain the Code node');
assert.equal(node.name, 'Compare price snapshot');
const code = node.parameters.jsCode;

const realRows = JSON.parse(
  fs.readFileSync(path.join(root, 'examples', 'real-run.json'), 'utf8')
);
assert.equal(realRows.length, 5);

const settings = {
  searchTerms: 'air fryer',
  categoryUrls: '',
  productUrls: '',
  sort: 'relevance',
  minPrice: 0,
  maxPrice: 0,
  maxItemsPerSearch: 25,
  includeDetails: false,
  minDropPercent: 0,
  onlyWalmartSold: false,
  excludeSponsored: false,
  keywordFilter: '',
  excludeKeyword: '',
  snapshotDays: 30,
  slackWebhookUrl: 'https://hooks.slack.com/services/REPLACE/WITH/YOUR/WEBHOOK',
};
const watchKey = 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:';

function runCode(input, staticData, config = settings) {
  const $input = { all: () => input.map((json) => ({ json })) };
  const $getWorkflowStaticData = (scope) => {
    assert.equal(scope, 'global');
    return staticData;
  };
  const $ = (name) => {
    assert.equal(name, 'Set watch settings');
    return { first: () => ({ json: config }) };
  };
  const fn = new Function('$input', '$getWorkflowStaticData', '$', code);
  return fn($input, $getWorkflowStaticData, $);
}

function itemById(rows, itemId) {
  return rows.find((row) => row.usItemId === itemId);
}

// First run: every returned product is new, normalized and stored under the watch scope.
const state = {};
let out = runCode([realRows], state);
assert.equal(out.length, 1);
assert.equal(out[0].json.count, 5);
assert.equal(out[0].json.new_count, 5);
assert.equal(out[0].json.price_drop_count, 0);
assert.equal(out[0].json.price_up_count, 0);
assert.equal(out[0].json.back_in_stock_count, 0);
assert.equal(out[0].json.out_of_stock_count, 0);
assert.equal(out[0].json.seller_changed_count, 0);
assert.equal(out[0].json.updated_count, 0);
assert.equal(out[0].json.removed_count, 0);
assert.equal(out[0].json.subject, 'Walmart price update: 5 new products');
assert.equal(out[0].json.watch_key, watchKey);
assert.equal(out[0].json.max_items_per_search, 25);
assert.equal(out[0].json.complete, true);
assert.equal(out[0].json.slackWebhookUrl, settings.slackWebhookUrl);
assert.equal(out[0].json.changes.length, 5);
assert.deepEqual(
  out[0].json.changes.map((change) => change.item_id),
  ['21573761890', '19152905422', '14855071669', '14869163406', '21319558393']
);

const cheapest = out[0].json.changes[0];
assert.equal(cheapest.change_type, 'new');
assert.equal(cheapest.item_url, 'https://www.walmart.com/ip/3-Quart-Compact-Air-Fryer-with-4-Presets-Black/21573761890');
assert.equal(cheapest.name, '3 Quart Compact Air Fryer with 4 Presets, Black');
assert.equal(cheapest.price, 27.41);
assert.equal(cheapest.was_price, null);
assert.equal(cheapest.availability, 'IN_STOCK');
assert.equal(cheapest.stock_state, 'in_stock');
assert.equal(cheapest.in_stock, true);
assert.equal(cheapest.seller_name, 'linman1');
assert.equal(cheapest.is_sponsored, false);
assert.equal(cheapest.query, 'air fryer');
assert.equal(cheapest.total_results, 2038);
assert.equal(cheapest.source, 'walmart.com');
assert.equal(cheapest.changed_fields, '');
assert.deepEqual(cheapest.previous, {});
assert.equal(cheapest.previous_availability, '');
assert.equal(cheapest.price_change_pct, null);
assert.ok(cheapest.first_seen);
assert.equal(cheapest.first_seen, cheapest.last_seen);

const rated = out[0].json.changes.find((change) => change.item_id === '14869163406');
assert.equal(rated.average_rating, 4.5);
assert.equal(rated.review_count, 8560);
assert.equal(rated.seller_name, 'Walmart.com');
assert.equal(rated.product_type, 'Air Fryers');

assert.ok(out[0].json.digest.startsWith('Walmart price update: 5 new products\n\n1. 3 Quart Compact Air Fryer'));
assert.ok(out[0].json.digest.includes('price: $29.98 | availability: IN_STOCK | seller: Walmart.com | rating: 4.5 (8,560 reviews)'));
assert.ok(out[0].json.digest.includes('Item: https://www.walmart.com/ip/Mainstays-Air-Fryer-2-2-Quart-1150W-Arctic-Black-with-Non-Stick-Basket/14869163406'));
assert.ok(out[0].json.digest.includes('Data from Walmart.com processed '));
assert.ok(out[0].json.digest.includes('Prices, stock and sellers are a snapshot at run time and vary by Walmart location.'));
assert.ok(out[0].json.digest.includes('Powered by https://apify.com/benthepythondev/walmart-scraper'));
assert.equal(Object.keys(state.walmartPriceSeen[watchKey]).length, 5);

// Second run with the same rows reports nothing and keeps the snapshot.
out = runCode([realRows], state);
assert.deepEqual(out, []);
assert.equal(Object.keys(state.walmartPriceSeen[watchKey]).length, 5);

// A price drop is detected with its previous price and signed percentage.
const dropState = {};
runCode([realRows], dropState);
const dropRows = structuredClone(realRows);
itemById(dropRows, '14869163406').price = 24.98;
out = runCode([dropRows], dropState);
assert.equal(out.length, 1);
assert.equal(out[0].json.price_drop_count, 1);
assert.equal(out[0].json.subject, 'Walmart price update: 1 price drop');
const drop = out[0].json.changes[0];
assert.equal(drop.change_type, 'price_drop');
assert.equal(drop.changed_fields, 'price');
assert.equal(drop.previous.price, 29.98);
assert.equal(drop.price, 24.98);
assert.equal(drop.price_change_pct, -16.68);
assert.ok(out[0].json.digest.includes('price: $29.98 -> $24.98 (-16.7%)'));
assert.equal(dropState.walmartPriceSeen[watchKey]['14869163406'].price, 24.98);

// A price increase becomes price_up.
const upState = {};
runCode([realRows], upState);
const upRows = structuredClone(realRows);
itemById(upRows, '14869163406').price = 34.99;
out = runCode([upRows], upState);
assert.equal(out[0].json.price_up_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'price_up');
assert.equal(out[0].json.changes[0].previous.price, 29.98);
assert.equal(out[0].json.changes[0].price_change_pct, 16.71);
assert.ok(out[0].json.digest.includes('price: $29.98 -> $34.99 (+16.7%)'));

// A small drop is suppressed by minDropPercent but still updates the snapshot.
const filterDropState = {};
const filterDropConfig = { ...settings, minDropPercent: 20 };
const filterDropKey = 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:20|days:30|kw:|ex:';
out = runCode([realRows], filterDropState, filterDropConfig);
assert.equal(out[0].json.watch_key, filterDropKey);
out = runCode([dropRows], filterDropState, filterDropConfig);
assert.deepEqual(out, []);
assert.equal(filterDropState.walmartPriceSeen[filterDropKey]['14869163406'].price, 24.98);
const lowThreshold = { ...settings, minDropPercent: 10 };
const lowDropState = {};
runCode([realRows], lowDropState, lowThreshold);
out = runCode([dropRows], lowDropState, lowThreshold);
assert.equal(out[0].json.price_drop_count, 1);

// Stock transitions become out_of_stock and back_in_stock.
const stockState = {};
runCode([realRows], stockState);
const outRows = structuredClone(realRows);
itemById(outRows, '14869163406').availability = 'OUT_OF_STOCK';
out = runCode([outRows], stockState);
assert.equal(out[0].json.out_of_stock_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'out_of_stock');
assert.equal(out[0].json.changes[0].previous_availability, 'IN_STOCK');
assert.equal(out[0].json.changes[0].availability, 'OUT_OF_STOCK');
assert.ok(out[0].json.digest.includes('availability: IN_STOCK -> OUT_OF_STOCK'));

const restockState = {};
runCode([outRows], restockState);
out = runCode([realRows], restockState);
assert.equal(out[0].json.back_in_stock_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'back_in_stock');
assert.ok(out[0].json.digest.includes('availability: OUT_OF_STOCK -> IN_STOCK'));

// A seller change becomes seller_changed.
const sellerState = {};
runCode([realRows], sellerState);
const sellerRows = structuredClone(realRows);
itemById(sellerRows, '21573761890').sellerName = 'Walmart.com';
out = runCode([sellerRows], sellerState);
assert.equal(out[0].json.seller_changed_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'seller_changed');
assert.ok(out[0].json.digest.includes('seller: linman1 -> Walmart.com'));

// A title or rating edit becomes updated with old and new values.
const updatedState = {};
runCode([realRows], updatedState);
const editedRows = structuredClone(realRows);
itemById(editedRows, '14869163406').name = 'Mainstays Air Fryer 2.2 Quart, 1150W, Black';
out = runCode([editedRows], updatedState);
assert.equal(out[0].json.updated_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'updated');
assert.equal(out[0].json.changes[0].changed_fields, 'name');
assert.ok(out[0].json.digest.includes('name: Mainstays Air Fryer, 2.2 Quart, 1150W, Arctic Black with Non-Stick Basket -> Mainstays Air Fryer 2.2 Quart, 1150W, Black'));

const ratingState = {};
runCode([realRows], ratingState);
const ratingRows = structuredClone(realRows);
itemById(ratingRows, '14869163406').averageRating = 4.4;
out = runCode([ratingRows], ratingState);
assert.equal(out[0].json.changes[0].change_type, 'updated');
assert.equal(out[0].json.changes[0].changed_fields, 'average_rating');
assert.ok(out[0].json.digest.includes('rating: 4.5 -> 4.4'));

// A missing product on a complete result becomes removed and leaves the scope.
const listState = {};
const listConfig = { ...settings, maxItemsPerSearch: 10 };
const listKey = 'terms:air fryer|cat:|prod:|sort:relevance|limit:10|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:';
out = runCode([realRows], listState, listConfig);
assert.equal(out[0].json.count, 5);
out = runCode([realRows.slice(0, 3)], listState, listConfig);
assert.equal(out.length, 1);
assert.equal(out[0].json.removed_count, 2);
assert.equal(out[0].json.complete, true);
assert.equal(out[0].json.subject, 'Walmart price update: 2 removed');
assert.equal(out[0].json.changes[0].change_type, 'removed');
assert.ok(out[0].json.changes.every((change) => change.change_type === 'removed'));
assert.deepEqual(
  out[0].json.changes.map((change) => change.item_id).sort(),
  ['19152905422', '21319558393']
);
assert.ok(out[0].json.digest.includes('(removed)'));
assert.ok(out[0].json.digest.includes('product missing from a complete run'));
assert.equal(Object.keys(listState.walmartPriceSeen[listKey]).length, 3);

// A capped run never reports removals, even when fewer rows come back later.
const cappedState = {};
const cappedConfig = { ...settings, maxItemsPerSearch: 2 };
const cappedKey = 'terms:air fryer|cat:|prod:|sort:relevance|limit:2|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:';
out = runCode([realRows], cappedState, cappedConfig);
assert.equal(out[0].json.complete, false);
assert.equal(out[0].json.new_count, 5);
out = runCode([realRows.slice(0, 2)], cappedState, cappedConfig);
assert.deepEqual(out, []);
assert.equal(Object.keys(cappedState.walmartPriceSeen[cappedKey]).length, 5);

// A full page equal to maxItemsPerSearch is treated as capped.
const equalState = {};
const equalConfig = { ...settings, maxItemsPerSearch: 5 };
out = runCode([realRows], equalState, equalConfig);
assert.equal(out[0].json.max_items_per_search, 5);
assert.equal(out[0].json.complete, false);

// Local keyword, exclude, seller and sponsored filters.
const keywordState = {};
out = runCode([realRows], keywordState, { ...settings, keywordFilter: 'mainstays' });
assert.equal(out[0].json.new_count, 2);
assert.equal(out[0].json.watch_key, 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:mainstays|ex:');

const excludeState = {};
out = runCode([realRows], excludeState, { ...settings, excludeKeyword: 'mainstays' });
assert.equal(out[0].json.new_count, 3);
assert.equal(out[0].json.watch_key, 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:mainstays');

const walmartOnlyState = {};
out = runCode([realRows], walmartOnlyState, { ...settings, onlyWalmartSold: true });
assert.equal(out[0].json.new_count, 2);
assert.ok(out[0].json.changes.every((change) => change.seller_name === 'Walmart.com'));
assert.equal(out[0].json.watch_key, 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:true|nosponsor:false|drop:0|days:30|kw:|ex:');

const sponsoredRows = structuredClone(realRows);
itemById(sponsoredRows, '14869163406').isSponsored = true;
const sponsoredState = {};
out = runCode([sponsoredRows], sponsoredState, { ...settings, excludeSponsored: true });
assert.equal(out[0].json.new_count, 4);
assert.ok(out[0].json.changes.every((change) => change.is_sponsored === false));
assert.equal(out[0].json.watch_key, 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:true|drop:0|days:30|kw:|ex:');

// Product-link watches have no pagination cap and report removals without searches.
const productConfig = {
  ...settings,
  searchTerms: '',
  productUrls: 'https://www.walmart.com/ip/14869163406\n14855071669',
  maxItemsPerSearch: 5,
};
const productKey = 'terms:|cat:|prod:14855071669,https://www.walmart.com/ip/14869163406|sort:relevance|limit:5|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:';
const productRows = realRows.filter((row) => ['14869163406', '14855071669'].includes(row.usItemId)).map((row) => ({ ...row, searchTerm: null }));
const productState = {};
out = runCode([productRows], productState, productConfig);
assert.equal(out[0].json.watch_key, productKey);
assert.equal(out[0].json.complete, true);
assert.equal(out[0].json.new_count, 2);
out = runCode([productRows.slice(0, 1)], productState, productConfig);
assert.equal(out[0].json.removed_count, 1);
assert.equal(out[0].json.changes[0].change_type, 'removed');

// Category URLs are counted per source for capped-run protection.
const catConfig = {
  ...settings,
  searchTerms: '',
  categoryUrls: 'https://www.walmart.com/browse/home/air-fryers/4044_90548',
  maxItemsPerSearch: 2,
};
const catRows = realRows.slice(0, 2).map((row) => ({
  ...row,
  searchTerm: null,
  categoryUrl: 'https://www.walmart.com/browse/home/air-fryers/4044_90548',
}));
const catState = {};
out = runCode([catRows], catState, catConfig);
assert.equal(out[0].json.complete, false);

// Query normalization and new search scopes.
const searchState = {};
out = runCode([realRows], searchState, { ...settings, searchTerms: '  Air Fryer  ' });
assert.equal(out[0].json.watch_key, watchKey);
out = runCode([realRows], searchState, { ...settings, searchTerms: 'coffee maker' });
assert.equal(out[0].json.new_count, 5);
assert.equal(out[0].json.watch_key, 'terms:coffee maker|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:');
assert.equal(Object.keys(searchState.walmartPriceSeen).length, 2);
out = runCode([realRows], searchState, { ...settings, searchTerms: '' });
assert.deepEqual(out, []);
assert.equal(Object.keys(searchState.walmartPriceSeen).length, 2);

// Filter order and case do not change the watch key; a new filter starts a new scope.
const scopeState = {};
const filterA = { ...settings, keywordFilter: 'Mainstays, Air' };
const filterB = { ...settings, keywordFilter: 'air; mainstays' };
out = runCode([realRows], scopeState, filterA);
assert.equal(out[0].json.watch_key, 'terms:air fryer|cat:|prod:|sort:relevance|limit:25|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:air,mainstays|ex:');
out = runCode([realRows], scopeState, filterB);
assert.deepEqual(out, []);
out = runCode([realRows], scopeState, settings);
assert.equal(out[0].json.new_count, 5);
assert.equal(Object.keys(scopeState.walmartPriceSeen).length, 2);

// A no_results marker or empty response reports nothing and keeps the snapshot.
const markerState = {};
runCode([realRows], markerState);
out = runCode([[{ status: 'no_results' }]], markerState);
assert.deepEqual(out, []);
out = runCode([], markerState);
assert.deepEqual(out, []);
assert.equal(Object.keys(markerState.walmartPriceSeen[watchKey]).length, 5);

// snapshotDays prunes old snapshot entries on runs that are not complete.
const pruneState = { walmartPriceSeen: {} };
const pruneConfig = { ...settings, maxItemsPerSearch: 2, snapshotDays: 30 };
const pruneKey = 'terms:air fryer|cat:|prod:|sort:relevance|limit:2|min:0|max:0|details:false|onlywm:false|nosponsor:false|drop:0|days:30|kw:|ex:';
pruneState.walmartPriceSeen[pruneKey] = {
  '99999999999': { item_id: '99999999999', name: 'Old item', last_seen: '2020-01-01T00:00:00Z' },
};
out = runCode([realRows], pruneState, pruneConfig);
assert.equal(out[0].json.complete, false);
assert.equal(pruneState.walmartPriceSeen[pruneKey]['99999999999'], undefined);
assert.equal(Object.keys(pruneState.walmartPriceSeen[pruneKey]).length, 5);

// Defaults and validation match the HTTP node expression.
const defaultState = {};
out = runCode([realRows], defaultState, { ...settings, maxItemsPerSearch: undefined });
assert.equal(out[0].json.max_items_per_search, 25);
assert.equal(out[0].json.watch_key, watchKey);
assert.throws(() => runCode([realRows], {}, { ...settings, maxItemsPerSearch: 0 }), /maxItemsPerSearch/);
assert.throws(() => runCode([realRows], {}, { ...settings, maxItemsPerSearch: 1001 }), /maxItemsPerSearch/);
assert.throws(() => runCode([realRows], {}, { ...settings, sort: 'cheapest' }), /sort must be/);
assert.throws(() => runCode([realRows], {}, { ...settings, minPrice: 50, maxPrice: 10 }), /minPrice cannot be greater than maxPrice/);
assert.throws(() => runCode([realRows], {}, { ...settings, minDropPercent: 101 }), /minDropPercent/);
assert.throws(() => runCode([realRows], {}, { ...settings, snapshotDays: -1 }), /snapshotDays/);
assert.throws(() => runCode([realRows], {}, { ...settings, keywordFilter: 'x'.repeat(81) }), /keywordFilter/);
assert.throws(() => runCode([realRows], {}, { ...settings, keywordFilter: Array.from({ length: 21 }, (_, i) => 'kw' + i).join(',') }), /keywordFilter/);

// Two price drops and one stock-out pluralize the subject.
const pluralState = {};
runCode([realRows], pluralState);
const pluralRows = structuredClone(realRows);
itemById(pluralRows, '14869163406').price = 24.98;
itemById(pluralRows, '14855071669').price = 25.98;
itemById(pluralRows, '21573761890').availability = 'OUT_OF_STOCK';
out = runCode([pluralRows], pluralState);
assert.equal(out[0].json.price_drop_count, 2);
assert.equal(out[0].json.out_of_stock_count, 1);
assert.equal(out[0].json.subject, 'Walmart price update: 2 price drops, 1 out of stock');

console.log('workflow code harness: all checks passed');
