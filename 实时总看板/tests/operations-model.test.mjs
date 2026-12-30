import test from "node:test";
import assert from "node:assert/strict";
import { businessState, contentIndex, dailyPublished, dateKey, needsVerification, runtimeState } from
  "../src/content/dashboard/operations-model.mjs";

const flow = "FLOW-20261230-0000000000000001";
const other = "FLOW-20261230-0000000000000002";

test("exact FLOW, work, quality and publication links lead to one record", () => {
  const index = contentIndex({
    topics: { items: [{ id: "event", angles: [{ id: "angle@1", flow, title: "编辑选题" }] }] },
    stages: [
      { id: "planning", planningPreviews: [{ flow, work: "#W636", title: "策划题目" }] },
      { id: "article", graphicPreviews: [{ flow, work: "#W637", title: "最终题目", identity: "version", qualityPassed: true }] },
      { id: "quality", qualityReceipts: [{ flow, work: "W640", sourceWork: "W637", structured: true,
        packageIdentity: "version", code: "QUALITY_CLEAR" }] },
      { id: "publish", publicationHistory: [{ work: "W637", job_id: "xhs-W637", quality_ref: "W640", status: "VERIFIED_PUBLIC" }] },
    ],
    publishedArchive: [{ id: "version", work: "xhs-W637", sourceWork: "#W637", flow, title: "公开作品",
      platform: "xiaohongshu", account: "bound", platformObjectId: "note", receiptRef: "receipt" }],
  }, [{ snapshot_ref: "stats", publish_job_id: "xhs-W637", object_type: "CONTENT", object_id: "note",
    account_id: "bound", platform: "xiaohongshu", receipt_ref: "receipt" },
  { snapshot_ref: "wrong-account", publish_job_id: "xhs-W637", object_type: "CONTENT", object_id: "note",
    account_id: "other", platform: "xiaohongshu", receipt_ref: "receipt" }]);
  assert.equal(index.rows.length, 1);
  const row = index.rows[0];
  assert.equal(row.id, flow);
  assert.deepEqual(row.works, ["W636", "W637", "W640"]);
  assert.equal(index.bound("W640"), flow);
  assert.equal(index.archiveKeys.get("version"), flow);
  assert.equal(row.metrics.length, 1);
  assert.equal(row.qualityCurrent.length, 1);
  assert.equal(row.passed, true);
});

test("similar titles cannot create a link and conflicting references stay separate", () => {
  const title = "相同题名";
  const index = contentIndex({ stages: [
    { id: "planning", planningPreviews: [{ flow, work: "#W1", title }, { flow: other, work: "#W2", title }] },
    { id: "publish", publicationJobs: [{ work: "W1", quality_ref: "W2", title, job_id: "xhs-W1" },
      { work: "W3", title, job_id: "xhs-W3" }] },
  ] });
  assert.equal(index.rows.length, 4);
  assert.equal(index.jobKeys.get("xhs-W1"), "publish:xhs-W1");
  assert.equal(index.jobKeys.get("xhs-W3"), "publish:xhs-W3");
});

test("historical quality does not clear the current frozen version", () => {
  const index = contentIndex({ stages: [
    { id: "article", graphicPreviews: [{ flow, work: "#W1", identity: "new", qualityPassed: false }] },
    { id: "quality", qualityReceipts: [{ flow, sourceWork: "W1", work: "W2", code: "QUALITY_CLEAR", structured: true, packageIdentity: "old" }] },
  ] });
  assert.equal(index.rows[0].passed, false);
  assert.equal(index.rows[0].qualityCurrent.length, 0);
});

test("release uses Beijing actual-publication date and separates verification", () => {
  const now = dateKey("2026-12-29T16:05:00Z");
  const verified = dailyPublished([
    { publishedAt: "2026-12-29T16:00:00Z" },
    { publishedAt: null, verifiedAt: "2026-12-29T17:00:00Z" },
    { publishedAt: "2026-12-29T15:59:00Z" },
  ], { issues: [
    { record_status: "MANUALLY_PUBLISHED", published_at: "2026-12-30T13:00:00+08:00" },
    { record_status: "MANUAL_HANDOFF_READY", published_at: "2026-12-30T13:00:00+08:00" },
  ] }, now);
  assert.equal(now, "2026-12-30");
  assert.equal(verified.records.length, 1);
  assert.equal(verified.unknown.length, 1);
  assert.equal(verified.issues.length, 1);
  assert.equal(needsVerification({ status: "UNKNOWN", historical: true }), true);
  assert.equal(needsVerification({ status: "BLOCKED_BEFORE_SUBMIT" }), false);
});

test("Harness idle can coexist with waiting business", () => {
  const row = { state: "idle", serviceState: "waiting" };
  assert.equal(runtimeState(row), "idle");
  assert.equal(businessState(row), "waiting");
});
