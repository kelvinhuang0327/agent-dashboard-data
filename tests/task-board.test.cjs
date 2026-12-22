const test = require("node:test");
const assert = require("node:assert/strict");
const {statusAt} = require("../tools/task-board.js");

const event = {observed_at:"2026-12-17T12:00:00+08:00", published_at:"2026-12-17T04:05:00Z", state:"IN_PROGRESS"};
const source = {ttl_seconds:3600, offline:false};
const end = Date.parse("2026-12-17T05:00:00Z");

test("expires at the observation boundary, including after delayed re-import", () => {
    assert.equal(statusAt(event, source, end-1).state, "IN_PROGRESS");
    for (const when of [end, end+1, end+60000]) {
        const result = statusAt({...event, published_at:"2026-12-17T04:59:50Z"}, source, when);
        assert.equal(result.state, "HISTORY");
        assert.equal(result.end, end);
        assert.equal(result.reason, "已過期");
    }
});
test("the earlier of adapter expiry and provider TTL wins", () => {
    const e = {...event, stale_at:"2026-12-17T04:30:00Z"};
    assert.equal(statusAt(e, source, end-1800000).state, "HISTORY");
    assert.equal(statusAt(e, {...source, ttl_seconds:600}, end-3000000).state, "HISTORY");
});
test("offline, unknown, future and missing signals never display as running", () => {
    assert.equal(statusAt(event, {...source, offline:true}, end-1).reason, "來源離線");
    assert.equal(statusAt({...event, state:"UNKNOWN", last_known_state:"IN_PROGRESS"}, source, end-1).state, "HISTORY");
    for (const when of [NaN, end-7200000, end-3599999]) {
        assert.equal(statusAt(event, source, when).state, "HISTORY");
    }
    assert.equal(statusAt({...event, observed_at:null}, source, end-1).state, "HISTORY");
});
test("all known states remain distinct until offline or expired", () => {
    for (const state of ["BLOCKED","REPORTED","IN_PROGRESS","ACCEPTED"]) {
        const e = {...event, state};
        assert.equal(statusAt(e, source, end-1).state, state);
        assert.equal(statusAt(e, source, end).state, "HISTORY");
        assert.equal(statusAt(e, {...source,offline:true}, end-1).state, "HISTORY");
    }
});
