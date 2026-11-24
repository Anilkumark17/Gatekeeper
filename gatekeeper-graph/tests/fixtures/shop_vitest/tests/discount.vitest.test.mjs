import { test, expect } from "vitest";
import { checkout } from "../src/main.js";

test("checkout applies the advertised discount before tax", () => {
  expect(checkout("total", [100])).toBe("Till: $97.20 Total");
});
