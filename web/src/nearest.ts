import { DATABASE_URL, PUBLISHABLE_KEY } from "./config.ts";
import type { Place, Spot } from "./spot.ts";

/** The 5 live Spots nearest to a place. The place is in the body, so that it isn't in any URL log. */
export async function nearestSpots(from: Place): Promise<Spot[]> {
  const reply = await fetch(`${DATABASE_URL}/rpc/nearest_spots`, {
    method: "POST",
    headers: { "Content-Type": "application/json", apikey: PUBLISHABLE_KEY },
    body: JSON.stringify({ from_latitude: from.latitude, from_longitude: from.longitude }),
    signal: AbortSignal.timeout(15_000),
  });
  if (!reply.ok) throw new Error(`nearest_spots answered ${reply.status}`);
  return reply.json();
}
