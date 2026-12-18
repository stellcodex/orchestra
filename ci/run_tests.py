"""Discover the entire suite and fail closed if the approved baseline disappears."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Approved prototype tests, including the original mock-backend CAD contracts.
# New tests are discovered automatically; remove baseline IDs only by review.
REQUIRED_TESTS = {
    'test_manager_api.APITests.test_auth_and_fail_closed_roles',
    'test_manager_api.APITests.test_operator_cannot_approve_and_scope',
    'test_manager_api.APITests.test_full_api_flow',
    'test_manager_api.APITests.test_strict_models_reject_role_spoof_and_string_boolean',
    'test_manager_api.APITests.test_planner_unavailable_and_bad_payload_create_no_job',
    'test_manager_api.APITests.test_clarification_no_jobs',
    'test_manager_api.APITests.test_executor_failure_persists_retry_without_secret',
    'test_manager_api.APITests.test_duplicate_or_missing_tokens_rejected',
    'test_manager_legacy_cad.LegacyCADTests.test_legacy_flow_and_approval_gate',
    'test_manager_legacy_cad.LegacyCADTests.test_legacy_ready_share_and_state_order',
    'test_manager_queue.QueueTests.test_requires_approval_and_wrong_department',
    'test_manager_queue.QueueTests.test_rejected_and_no_second_decision',
    'test_manager_queue.QueueTests.test_concurrent_idempotent_submit_and_payload_conflict',
    'test_manager_queue.QueueTests.test_concurrent_claim_only_one',
    'test_manager_queue.QueueTests.test_restart_lease_recovery_and_fencing',
    'test_manager_queue.QueueTests.test_worker_process_exit_after_claim',
    'test_manager_queue.QueueTests.test_retry_backoff_and_dead_letter',
    'test_manager_queue.QueueTests.test_expired_final_attempt_dead_letter',
    'test_manager_queue.QueueTests.test_atomicity_on_event_failure',
    'test_manager_queue.QueueTests.test_all_departments_produce_unverified_drafts',
    'test_manager_recovery_http.HTTPRecoveryTests.test_disconnect_retry_restart_and_idempotency',
}


def test_ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def main():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test*.py")
    found = set(test_ids(suite))
    missing = REQUIRED_TESTS - found
    if loader.errors or missing:
        for error in loader.errors:
            print(error, file=sys.stderr)
        for name in sorted(missing):
            print(f"Missing required test: {name}", file=sys.stderr)
        return 1

    print(f"Python {sys.version.split()[0]}: {suite.countTestCases()} discovered tests",
          flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped or result.expectedFailures:
        print("CI requires all discovered tests to run without skips or expected failures",
              file=sys.stderr)
        return 1
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
