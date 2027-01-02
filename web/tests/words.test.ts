import assert from "node:assert/strict";
import { test } from "node:test";

import { directions, distance, labels, lastVouched, price, sources, vouchers } from "../src/words.ts";

const TODAY = new Date(2027, 0, 2, 23, 30); // late in the evening, on the visitor's own clock

test("a distance is in metres when close and in kilometres when far", () => {
  assert.equal(distance(0), "0 m");
  assert.equal(distance(143.7), "140 m");
  assert.equal(distance(996), "1.0 km");
  assert.equal(distance(6_240), "6.2 km");
  assert.equal(distance(9_960), "10 km");
  assert.equal(distance(1_743_210), "1,743 km");
});

test("a price says what it is for, and an unknown one is never 0", () => {
  assert.equal(price(60, "dish"), "₹60 a dish");
  assert.equal(price(1200, "for_two"), "₹1,200 for two");
  assert.equal(price(300, "per_person"), "₹300 per person");
  assert.equal(price(60, null), "₹60 (for what: unknown)");
  assert.equal(price(null, null), "price unknown");
});

test("Labels read as the glossary writes them, and a missing one is unknown", () => {
  assert.equal(labels("famous", "pricey"), "Famous · Pricey");
  assert.equal(labels("hidden_gem", null), "Hidden gem");
  assert.equal(labels(null, "best_value"), "Best value");
  assert.equal(labels(null, null), "Label unknown");
});

test("the age of the last Vouch is counted in the visitor's own days", () => {
  const ages = {
    "2027-01-03": "last vouched today", // it is tomorrow already where it was posted
    "2027-01-02": "last vouched today",
    "2027-01-01": "last vouched yesterday",
    "2026-12-20": "last vouched 13 days ago",
    "2026-12-12": "last vouched 3 weeks ago",
    "2026-11-02": "last vouched 2 months ago",
    "2025-12-31": "last vouched 1 year ago",
    "2024-06-01": "last vouched 2 years ago",
  };
  for (const [posted, age] of Object.entries(ages)) assert.equal(lastVouched(posted, TODAY), age);
});

test("an unknown date is unknown, never today", () => {
  assert.equal(lastVouched(null, TODAY), "date of last Vouch unknown");
});

test("Vouchers and kinds of source are counted and named", () => {
  assert.equal(vouchers(1), "1 Voucher");
  assert.equal(vouchers(3), "3 Vouchers");
  assert.equal(sources(["web"]), "from the web");
  assert.equal(sources(["private_message", "web"]), "from private messages and the web");
});

test("directions lead to the pin", () => {
  assert.equal(
    directions({ latitude: 12.9661, longitude: 77.7169 }),
    "https://www.google.com/maps/dir/?api=1&destination=12.9661%2C77.7169",
  );
});
