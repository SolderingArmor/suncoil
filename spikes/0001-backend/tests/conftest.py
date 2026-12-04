from __future__ import annotations

import json
import os
from pathlib import Path


def pytest_sessionfinish(session, exitstatus) -> None:
    """Write compute units measured by the tests, for the spike report."""
    from test_counter import cu_results

    out = os.environ.get("SPIKE_CU_OUT")
    if out and cu_results:
        data = {f"{build}/{ix}": cu for (build, ix), cu in sorted(cu_results.items())}
        Path(out).write_text(json.dumps(data, indent=2) + "\n")
