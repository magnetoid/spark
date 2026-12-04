import { describe, expect, it } from "vitest";
import { countriesIn } from "./api";

describe("countriesIn", () => {
  it("keeps two-letter codes, upper-cased, once", () => {
    expect(countriesIn("us, de\nFR us usa")).toEqual(["US", "DE", "FR"]);
    expect(countriesIn("")).toEqual([]);
  });
});
