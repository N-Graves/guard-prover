import { test } from "node:test";
import assert from "node:assert/strict";
import { clamp, double } from "./mod.mjs";

test("clamp negative", () => { assert.equal(clamp(-5), 0); });
test("clamp positive", () => { assert.equal(clamp(3), 3); });
test("double runs", () => { assert.ok(double(2) >= 0); });
