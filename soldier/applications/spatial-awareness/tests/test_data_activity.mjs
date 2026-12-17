// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0

import assert from "node:assert/strict";
import { test } from "node:test";
import { DataActivityController, dataActivityPolicy } from "../web/static/js/data_activity.js";

const session = {
  sessionKey: 1,
  sessionVisible: true,
  statusReady: true,
  telemetryVisible: true,
  detectionEnabled: true,
  detectionVisible: true,
  pointsVisible: true,
  baselineChecked: true,
  managedMapActive: false,
  hasLinkHealth: true,
};
const state = (overrides) => ({ ...session, ...overrides });
const policy = (overrides) => dataActivityPolicy(state(overrides));

async function tick(t, ms = 0) {
  t.mock.timers.tick(ms);
  await Promise.resolve();
  await Promise.resolve();
}

test("gallery and hidden tabs disable every poll, even during SLAM", () => {
  assert.deepEqual(policy({ sessionVisible: false, slamRunning: true }), {});
});

test("policies follow all consumers, geometry source and operating state", () => {
  assert.equal(policy({ telemetryVisible: false }).telemetry, undefined);
  assert.equal(policy({ detectionVisible: false }).detection, undefined);
  assert.equal(policy({ detectionEnabled: false }).detection, undefined);
  assert.equal(policy({ detectionEnabled: Promise.resolve(false) }).detection, undefined);
  assert.equal(policy().detection, 150);
  for (const change of [
    { pointsVisible: false },
    { meshVisible: true },
    { statusReady: false },
    { mapClearing: true },
  ]) {
    assert.equal(policy(change).baseline, undefined);
    assert.equal(policy(change).cloud, undefined);
  }
  assert.equal(policy({ baselineChecked: false }).cloud, undefined);
  assert.equal(policy({ managedMapActive: true }).cloud, undefined);
  assert.equal(policy({ pointsVisible: false }).status, 5000);
  assert.equal(policy().baseline, 0);
  assert.equal(policy().cloud, 0);
  const live = policy({ slamRunning: true, tracking: true });
  assert.equal(live.status, 250);
  assert.equal(live.baseline, 900);
  assert.equal(live.cloud, 1000);
  const committed = { slamRunning: true, committedBaseline: true };
  assert.equal(policy({ ...committed, managedMapActive: true }).baseline, 0);
  assert.equal(policy(committed).baseline, 500);
  assert.equal(policy({ floorCalActive: true }).status, 250);
});

test("fast status polling extends past floor confirmation before returning to idle", () => {
  assert.equal(policy({ floorCalElapsedMs: null }).status, 5000);
  assert.equal(policy({ floorCalElapsedMs: 6499 }).status, 250);
  assert.equal(policy({ floorCalElapsedMs: 6500 }).status, 5000);
  assert.equal(policy({ floorCalElapsedMs: 6500, slamRunning: true }).status, 250);
});

test("one-shot geometry refreshes on invalidation and reactivation, not on unrelated updates", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const controller = new DataActivityController();
  t.after(() => controller.stop());
  let calls = 0;
  controller.addPoll("baseline", {
    read: async () => ++calls,
    apply: () => {},
  });
  controller.update(state());
  await tick(t);
  controller.update(state({ telemetryVisible: false }));
  await tick(t, 60000);
  assert.equal(calls, 1);
  controller.update(state({ mapSignature: "new" }));
  await tick(t);
  assert.equal(calls, 2);
  controller.update(state({ pointsVisible: false }));
  controller.refresh("baseline");
  await tick(t, 60000);
  assert.equal(calls, 2);
  controller.update(state());
  await tick(t);
  assert.equal(calls, 3);
});

test("polling is single-flight, aborts on hide and rejects stale scene results", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const controller = new DataActivityController();
  t.after(() => controller.stop());
  const pending = [];
  const applied = [];
  controller.addPoll("telemetry", {
    read: (signal) => new Promise((resolve) => pending.push({ signal, resolve })),
    apply: (data) => applied.push(data),
  });
  controller.update(state());
  await tick(t);
  controller.refresh("telemetry");
  controller.refresh("telemetry");
  await tick(t, 10000);
  assert.equal(pending.length, 1);
  controller.update(state({ sessionVisible: false }));
  assert.equal(pending[0].signal.aborted, true);
  controller.update(state({ sessionKey: 2 }));
  await tick(t);
  assert.equal(pending.length, 1);
  pending[0].resolve("old");
  await tick(t);
  await tick(t);
  assert.equal(pending.length, 2);
  assert.deepEqual(applied, []);
  pending[1].resolve("new");
  await tick(t);
  assert.deepEqual(applied, ["new"]);
  await tick(t, 1999);
  assert.equal(pending.length, 2);
  await tick(t, 1);
  assert.equal(pending.length, 3);
  pending[2].resolve("next");
  await tick(t);
});

test("live geometry follows its interval despite metadata changes, then takes a final snapshot", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const controller = new DataActivityController();
  t.after(() => controller.stop());
  let calls = 0;
  controller.addPoll("baseline", {
    read: async () => ++calls,
    apply: () => {},
  });
  const live = state({ slamRunning: true, tracking: true });
  controller.update(live);
  await tick(t);
  await tick(t, 250);
  controller.update({ ...live, mapSignature: "updated" });
  await tick(t, 649);
  assert.equal(calls, 1);
  await tick(t, 1);
  assert.equal(calls, 2);
  controller.update(state());
  await tick(t);
  assert.equal(calls, 3);
  await tick(t, 60000);
  assert.equal(calls, 3);
});

test("failed requests report errors and back off instead of retrying at overlay speed", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const logged = t.mock.method(console, "error", () => {});
  const controller = new DataActivityController();
  t.after(() => controller.stop());
  let calls = 0;
  controller.addPoll("detection", {
    read: async () => {
      calls++;
      throw new Error("offline");
    },
    apply: () => {},
  });
  controller.update(state());
  await tick(t);
  await tick(t, 999);
  assert.equal(calls, 1);
  await tick(t, 1);
  assert.equal(calls, 2);
  await tick(t, 1999);
  assert.equal(calls, 2);
  await tick(t, 1);
  assert.equal(calls, 3);
  assert.equal(logged.mock.callCount(), 3);
});
