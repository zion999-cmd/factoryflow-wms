"""Run all isolated client checks against one dedicated browser database."""

import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from p0008_live import instances


def main():
    python = os.environ["FFWMS_PLANT_PYTHON"]
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("FFWMS_") and not key.startswith("FFWMS_CLI_TEST_"):
            del env[key]
    env.pop("PYTHONPATH", None)

    def run(*args):
        result = subprocess.run(
            [python, *args],
            env=env,
            stdout=subprocess.PIPE,
            text=True,
            timeout=360,
            check=True,
        )
        print(result.stdout, flush=True)
        return result.stdout

    with TemporaryDirectory() as tmp:
        with instances(Path(tmp), client_check=True) as (url,):
            assert url == env["FFWMS_CLI_TEST_URL"]
            run("-m", "unittest", "discover", "-s", "cli/tests")
            run("cli/tests/live.py")
            flow = run("cli/tests/flow.py")
            (row,) = [
                line.split() for line in flow.splitlines() if line.startswith("A ")
            ]
            env.update(TEST_WAREHOUSE=row[2], TEST_OWNER=row[3])
            run("cli/tests/approval.py")


if __name__ == "__main__":
    main()
