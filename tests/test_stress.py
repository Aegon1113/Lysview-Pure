"""Run from the project directory. Optional PURE_PKG points at another build/pkg."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

STRESS = ["mix_17", "mix_53", "mix_97", "mix_139"]
FAULTS = ["late_output", "duplicate_output", "short_output", "slow_idle", "out_of_memory",
          "release_failed", "hold_copy", "missing_thread", "late_state", "partial_frame",
          "slow_render", "context_loss", "repeat_resume", "idle_timeout", "split_config",
          "large_packet", "input_backlog"]

if __name__ == "__main__":
    stories = sys.argv[1:] or STRESS + FAULTS
    if not set(stories) <= set(STRESS + FAULTS):
        raise SystemExit("Unknown scenario")
    def run(name):
        try:
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("test_unit.py")), name],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    timeout=300)
            print(result.stdout, flush=True)
            return result.returncode == 0
        except subprocess.TimeoutExpired:
            print("FAILED timeout", name, flush=True)
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(run, stories))
    print("PASS", sum(outcomes), "/", len(outcomes))
    sys.exit(0 if all(outcomes) else 1)
