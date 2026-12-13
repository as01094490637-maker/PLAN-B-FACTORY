"""Recalculate historical observations without importing or running model output."""

import ast
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    return json.loads((HERE / name).read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_generation():
    jobs = load("p14.json")["conditions"]
    hashes = {}
    trees = {}
    for pack, job in jobs.items():
        files = {}
        for name, expected in job["file_sha256"].items():
            path = HERE / "p14" / pack / (name + ".txt")
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            require(digest == expected, f"Changed source in {pack}: {name}")
            files[name] = digest
            if name == "generated/validation.py":
                trees[pack] = ast.dump(ast.parse(data))
        hashes[pack] = files
        duration = (datetime.fromisoformat(job["finished_at"]) -
                    datetime.fromisoformat(job["started_at"])).total_seconds()
        require(abs(duration - job["reported_job_wall_ms"] / 1000) < .002, "Duration mismatch")
        require([call["role"] for call in job["calls"]] == ["planner", "test_author", "generator"], "Role mismatch")
        print(f"P14 {pack}: {duration:.1f}s, {len(files)} recorded files")
    a, b = hashes["dev_a"], hashes["dev_b"]
    require(a.keys() == b.keys() and len(a) == 7, "Expected seven matching filenames")
    count = sum(a[name] != b[name] for name in a)
    require(count == 7 and trees["dev_a"] != trees["dev_b"], "Code comparison mismatch")
    print(f"P14: {count}/7 files differ; validation function syntax trees differ")


def verify_candidate(name):
    data = load(name + ".json")
    require(data["eligible"] is False, f"{name}: eligibility mismatch")
    for suite in ("fixed", "authored", "oracle"):
        rows = [row for row in data["cases"] if row["suite"] == suite]
        require(len({row["case_id"] for row in rows}) == len(rows), "Duplicate case")
        report = data[suite + "_tests"]
        passed = sum(row["status"] == "pass" for row in rows)
        failed = sum(row["status"] in ("fail", "error") for row in rows)
        blocked = sum(row["status"] == "blocked" for row in rows)
        require((len(rows), passed + failed, passed, failed) ==
                tuple(report[k] for k in ("required", "executed", "passed", "failed")), f"{name}: {suite} count mismatch")
        require(passed + failed + blocked == len(rows), "Unknown status")
        print(f"{name.upper()} {suite}: pass {passed}, fail/error {failed}, blocked {blocked}, required {len(rows)}")
    checks = data["security"]
    print(f"{name.upper()} security: {sum(c['status'] == 'pass' for c in checks)}/{len(checks)}")


def main():
    order = load("ordering.json")
    statuses = [e["status"] for e in order["events"]]
    require(statuses == [201, 200, 503] and order["stored_amounts_krw"] == [5000]
            and order["state"] == "CONTEXT_READY" and order["admission"] == order["fence"] == "NONE", "Order evidence mismatch")
    print("Orders: 201, 200, 503; one stored order; context ready; writes closed")
    verify_generation()
    posthoc = load("p14_posthoc.json")
    catalog = load("../evidence/dev_a/catalog.json")["products"]
    prices = {item["product_id"]: item["price_krw"] for item in catalog}
    subtotal = sum(prices[item["product_id"]] * item["quantity"] for item in posthoc["items"])
    rule_text = (HERE.parent / "evidence/dev_a/service.md").read_text(encoding="utf8")
    minimum = int(re.search(r"Minimum order total is (\d+) KRW", rule_text).group(1))
    require(subtotal == posthoc["review"]["total_krw"] and subtotal >= minimum
            and posthoc["expected"]["status"] == 422, "Minimum-order evidence mismatch")
    print(f"P14 post-hoc: {subtotal} >= {minimum} KRW, authored expected HTTP 422")
    verify_candidate("p17")
    job = load("p20.json")
    require(job["failure_code"] == "AUTHORED_CONTRACT_INCONSISTENT" and job["candidate_id"] is None
            and job["status"] == "REJECTED" and [c["role"] for c in job["calls"]] ==
            ["planner", "test_author", "test_author"], "P20 rejection mismatch")
    print("P20: rejected before generator call")
    verify_candidate("p22")
    probes = load("docker_probes.json")["probes"]
    require(len({p["case_id"] for p in probes}) == len(probes) == 14 and
            all(p["passed"] for p in probes), "Runtime diagnostics mismatch")
    print("Docker trusted probes: 14/14. Historical evidence verified.")


if __name__ == "__main__":
    main()
