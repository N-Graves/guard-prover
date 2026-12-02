import { test, expect } from "vitest";
import { clamp, double } from "./mod.js";

test("clamp negative", () => { expect(clamp(-5)).toBe(0); });
test("clamp positive", () => { expect(clamp(3)).toBe(3); });
test("double runs", () => { expect(double(2)).toBeGreaterThanOrEqual(0); });
