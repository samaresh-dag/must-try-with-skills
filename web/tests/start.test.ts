import assert from "node:assert/strict";
import { test } from "node:test";

import { WHITEFIELD } from "../src/config.ts";
import { startingPoint } from "../src/start.ts";

const HERE = { latitude: 12.9352, longitude: 77.6245 };
type Ask = Geolocation["getCurrentPosition"];

test("the list is measured from the visitor when they share where they are", async () => {
  const shares: Ask = (found) => found({ coords: HERE } as GeolocationPosition);
  assert.deepEqual(await startingPoint({ getCurrentPosition: shares }), { ...HERE, shared: true });
});

test("the list is measured from Whitefield when location is refused", async () => {
  const refuses: Ask = (_found, failed) => failed?.({ code: 1 } as GeolocationPositionError);
  assert.deepEqual(await startingPoint({ getCurrentPosition: refuses }), {
    ...WHITEFIELD,
    shared: false,
  });
});

test("a question nobody answers, or a browser that can't ask, also means Whitefield", async () => {
  const unanswered: Ask = () => {};
  const expected = { ...WHITEFIELD, shared: false };
  assert.deepEqual(await startingPoint({ getCurrentPosition: unanswered }, 20), expected);
  assert.deepEqual(await startingPoint(undefined), expected);
});
