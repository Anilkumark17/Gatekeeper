import { test } from "node:test";
import assert from "node:assert/strict";
import { checkout } from "../src/main.js";

test("checkout applies the advertised discount before tax", () => {
  assert.equal(checkout("total", [100]), "Till: $97.20 Total");
});
