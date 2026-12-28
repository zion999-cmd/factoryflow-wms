"""独立专库下两进程重跑，首进程执行，第二进程在撤权后查证。"""

import httpx2
import pytest
from p0008_live import instances
from test_p0008_receipt_access import scenario, scene


@pytest.fixture(scope="module")
def clients(tmp_path_factory):
    with instances(tmp_path_factory.mktemp("receipt")) as (a, b):
        with (
            httpx2.Client(base_url=a, trust_env=False) as c,
            httpx2.Client(base_url=b, trust_env=False) as other,
        ):
            yield c, other


@pytest.mark.parametrize("action", ["list", "preview", "poll"])
def test_two_instances(db, scene, clients, action):
    scenario(db, scene, action, clients)
