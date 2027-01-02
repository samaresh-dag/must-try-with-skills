import { WHITEFIELD } from "./config.ts";
import type { Place } from "./spot.ts";

export type Start = Place & { shared: boolean };

/** Where to measure from: the visitor, or Whitefield if we can't know where they are. */
export function startingPoint(
  location: Pick<Geolocation, "getCurrentPosition"> | undefined,
  patience = 10_000,
): Promise<Start> {
  return new Promise((resolve) => {
    const fallBack = () => resolve({ ...WHITEFIELD, shared: false });
    if (!location) return fallBack();
    // The browser's own timeout doesn't start until the visitor has answered its question.
    setTimeout(fallBack, patience);
    location.getCurrentPosition(
      ({ coords }) =>
        resolve({ latitude: coords.latitude, longitude: coords.longitude, shared: true }),
      fallBack,
      { maximumAge: 60_000 },
    );
  });
}
