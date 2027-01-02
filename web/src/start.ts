import { WHITEFIELD } from "./config.ts";
import type { Place } from "./spot.ts";

export type Start = Place & { shared: boolean };

/** Where to measure from: the visitor, or Whitefield if we can't know where they are. */
export function startingPoint(
  location: Pick<Geolocation, "getCurrentPosition"> | undefined,
  patience = 10_000,
): Promise<Start> {
  return new Promise((resolve) => {
    const settle = (start: Start) => {
      clearTimeout(timer);
      resolve(start);
    };
    const fallBack = () => settle({ ...WHITEFIELD, shared: false });
    // The browser's own timeout doesn't start until the visitor has answered its question.
    const timer = setTimeout(fallBack, patience);
    if (!location) return fallBack();
    location.getCurrentPosition(
      ({ coords }) =>
        settle({ latitude: coords.latitude, longitude: coords.longitude, shared: true }),
      fallBack,
      { maximumAge: 60_000 },
    );
  });
}
