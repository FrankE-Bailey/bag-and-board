"""Run every Python test module, a few at a time: python tools/run_tests.py [module...]. Exit 1 on any failure."""
import concurrent.futures
import glob
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(module):
    r = subprocess.run([sys.executable, "-m", "unittest", "tests." + module], cwd=ROOT, stdin=subprocess.DEVNULL,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return module, r.returncode, r.stderr


def main():
    modules = sys.argv[1:] or [os.path.basename(p)[:-3] for p in glob.glob(os.path.join(ROOT, "tests", "test_*.py"))]
    modules.sort(key=lambda m: (m != "test_server", m))  # the longest first
    ran, failed, start = 0, [], time.time()
    with concurrent.futures.ThreadPoolExecutor(max(2, os.cpu_count() or 2)) as pool:
        for module, code, out in pool.map(run, modules):
            m = re.search(r"^Ran (\d+) tests?.*", out, re.M)
            ran += int(m.group(1)) if m else 0
            print("%-6s %s" % ("ok" if code == 0 else "FAILED", module), flush=True)
            if code:
                failed.append(module)
                print(out, flush=True)
    print("%d tests in %d modules on %s, %.0f s: %s" % (ran, len(modules), sys.platform, time.time() - start,
                                                       "all passed" if not failed else "FAILED in " + ", ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
