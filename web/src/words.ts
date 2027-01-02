// Turns the facts about a Spot into the words on its card. What is unknown is never guessed.

import type { Place, Spot } from "./spot.ts";

const LABELS = {
  famous: "Famous",
  hidden_gem: "Hidden gem",
  best_value: "Best value",
  pricey: "Pricey",
};
const PRICE_FOR = { dish: " a dish", per_person: " per person", for_two: " for two" };
const SOURCES = { web: "the web", private_message: "private messages" };
const DAY = 24 * 60 * 60 * 1000;

const grouped = (number: number) => number.toLocaleString("en-IN");
const counted = (number: number, unit: string) => `${number} ${unit}${number === 1 ? "" : "s"}`;

export function distance(metres: number): string {
  const rounded = Math.round(metres / 10) * 10;
  if (rounded < 1000) return `${rounded} m`;
  const km = (metres / 1000).toFixed(1);
  return Number(km) < 10 ? `${km} km` : `${grouped(Math.round(metres / 1000))} km`;
}

export function price(inr: Spot["price_inr"], kind: Spot["price_kind"]): string {
  if (inr === null) return "price unknown";
  return `₹${grouped(inr)}${kind === null ? " (for what: unknown)" : PRICE_FOR[kind]}`;
}

export function labels(fame: Spot["fame_label"], value: Spot["value_label"]): string {
  const known = [fame, value].filter((label) => label !== null);
  return known.map((label) => LABELS[label]).join(" · ") || "Label unknown";
}

export function vouchers(count: number): string {
  return counted(count, "Voucher");
}

export function sources(kinds: Spot["source_types"]): string {
  return `from ${kinds.map((kind) => SOURCES[kind]).join(" and ")}`;
}

export function lastVouched(postedOn: Spot["last_vouched_on"], now: Date): string {
  if (postedOn === null) return "date of last Vouch unknown";
  // Both as midnight UTC, so that they are whole days apart whatever the time zone.
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return `last vouched ${age((today - Date.parse(postedOn)) / DAY)}`;
}

function age(days: number): string {
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  if (days < 365) return `${Math.round(days / 30.44)} months ago`;
  return `${counted(Math.floor(days / 365.25) || 1, "year")} ago`;
}

export function directions(to: Place): string {
  const query = new URLSearchParams({ api: "1", destination: `${to.latitude},${to.longitude}` });
  return `https://www.google.com/maps/dir/?${query}`;
}
