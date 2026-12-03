import { describe, expect, it } from "vitest";
import { keywordsIn } from "./comment-messages";

describe("keywordsIn", () => {
  it("splits on commas and lines and drops blanks", () => {
    expect(keywordsIn("guide, send it\nlink ,, ")).toEqual(["guide", "send it", "link"]);
    expect(keywordsIn("  ")).toEqual([]);
  });
});
