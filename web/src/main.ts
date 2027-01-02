import "./style.css";
import { nearestSpots } from "./nearest.ts";
import type { Spot } from "./spot.ts";
import { startingPoint } from "./start.ts";
import { directions, distance, labels, lastVouched, price, sources, vouchers } from "./words.ts";

const status = document.querySelector<HTMLElement>("#status")!;
const list = document.querySelector<HTMLOListElement>("#spots")!;
const again = document.querySelector<HTMLButtonElement>("#again")!;

/** Text always goes in as text, never as HTML, because names and dishes come from pasted notes. */
function line(tag: string, text: string, className = ""): HTMLElement {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

function card(spot: Spot): HTMLLIElement {
  const link = document.createElement("a");
  link.href = directions(spot);
  link.textContent = "Open in Google Maps";
  link.target = "_blank";
  link.rel = "noopener";

  const item = document.createElement("li");
  item.append(
    line("h2", spot.name),
    line("p", `${distance(spot.metres)} away · ${spot.area ?? "area unknown"}`),
    line("p", `Order: ${spot.dishes.join(", ")}`, "dishes"),
    line("p", `${labels(spot.fame_label, spot.value_label)} · ${price(spot.price_inr, spot.price_kind)}`),
    line("p", `${vouchers(spot.vouchers)} ${sources(spot.source_types)} · ${lastVouched(spot.last_vouched_on, new Date())}`),
    link,
  );
  return item;
}

async function show(): Promise<void> {
  again.hidden = true;
  status.textContent = "Finding where you are…";
  const start = await startingPoint(navigator.geolocation);
  status.textContent = "Loading the nearest Spots…";
  try {
    const spots = await nearestSpots(start);
    list.replaceChildren(...spots.map(card));
    const from = start.shared ? "you" : "Whitefield, because we don't know where you are";
    status.textContent = spots.length ? `Nearest to ${from}.` : "No Spots are live yet.";
    again.textContent = "Use my location";
    again.hidden = start.shared;
  } catch (error) {
    console.error(error);
    const earlier = list.childElementCount > 0;
    status.textContent = `The Spots couldn't be loaded.${earlier ? " This is the earlier list." : ""}`;
    again.textContent = "Try again";
    again.hidden = false;
  }
}

again.addEventListener("click", show);
show();
