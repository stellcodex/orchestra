# Manager prototype CI

The existing `boundary-gate` is unchanged. `manager-ci` runs on push and pull
request without path filtering, and can run without PostgreSQL, Redis, Docker,
CAD workers, live credentials, a GPU, or another repository. It installs the
existing runtime requirements plus test-only HTTP dependencies and constraints,
using wheels rather than compiling packages. Runtime requirements and deployment
files are unchanged.

Both Python 3.11 x64 jobs (Ubuntu and Windows) discover every `test*.py` under
`tests/` sequentially. The runner fails on missing approved test IDs, import
errors, skipped tests, expected failures, or ordinary test failures. The original
20 tests include 2 legacy CAD API contract tests with a fake backend. Queue
coverage includes process termination after claim, lease expiry/fencing, retry
and dead-letter, atomicity and concurrency. A new loopback HTTP regression
exercises a real transport disconnect, no job creation while offline, retry with
the same request key, approval and durable restart without duplicate execution.
Its planner response is a fixture, not a live Stell AI service. This is not
a real STEP/XT conversion, a production load test or an ACL audit. A CI check is
not a branch protection rule: enforce required checks separately only after
review and successful CI runs.

## Windows 10/11 x64, 8 GB RAM

From this repository root in PowerShell, with Python 3.11 x64 installed:

```powershell
$ErrorActionPreference = "Stop"
py -3.11 -m venv .venv-ci
if ($LASTEXITCODE -ne 0) { throw "venv failed" }
$python = ".\.venv-ci\Scripts\python.exe"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:OMP_NUM_THREADS = "1"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
& $python -c "import sys,struct; assert sys.version_info[:2] == (3,11) and struct.calcsize('P') == 8"
if ($LASTEXITCODE -ne 0) { throw "Python 3.11 x64 required" }
& $python -m pip install --no-cache-dir --only-binary=:all: -r requirements-ci.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }
& $python -m pip check
if ($LASTEXITCODE -ne 0) { throw "Dependency mismatch" }
& $python ci/run_tests.py
if ($LASTEXITCODE -ne 0) { throw "Regression failed" }
```

Run the two repositories one after another on a low-memory machine. No shell
activation is required. The GitHub-hosted OS/Python matrix verifies compatibility
but cannot certify the physical RAM behavior of a particular workstation or
a large CAD workload. If a test fails, use its verbose log instead of retrying
indiscriminately or suppressing failure.
