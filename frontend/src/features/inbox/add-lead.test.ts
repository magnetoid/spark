import { describe, expect, it } from "vitest";
import { emailIn } from "@/features/inbox/add-lead";

describe("emailIn", () => {
  it("finds the first address someone wrote", () => {
    expect(emailIn(["Love it!", "Sure, it's Dana.Kim@Example.com, thanks"])).toBe("dana.kim@example.com");
  });
  it("is empty when nobody wrote one", () => {
    expect(emailIn(["How much is it?", "@acme hi"])).toBe("");
  });
});
