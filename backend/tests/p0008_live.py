"""Explicit release checks only; independent loopback API processes."""

from contextlib import contextmanager, ExitStack
from time import monotonic
from threading import Event
import os, socket, subprocess, sys
import httpx2 as httpx
from p0008_plant import database


def stop(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise
    assert p.returncode in (0, -15), p.returncode


@contextmanager
def instances(folder, *, client_check=False):
    if client_check:
        import re
        from sqlalchemy.engine import make_url

        url = make_url(os.environ["FFWMS_DATABASE_URL"])
        assert url.host == "127.0.0.1" and not url.query
        if url.database == "factoryflow_test":
            assert url.username == "ff_test" and url.port == 55680
            assert os.getenv("FFWMS_LOCAL_INSTANCE")
        else:
            assert url.port == 55499
            assert re.fullmatch("factoryflow_e2e_v1_cli[a-z0-9]+", url.database)
        assert url.database == os.environ["FFWMS_E2E_DB"]
    else:
        database()
    with ExitStack() as stack:
        urls = []
        for i in range(1 if client_check else 2):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 18605 if client_check else 0))
            sock.listen()
            url = "http://127.0.0.1:" + str(sock.getsockname()[1])
            log = stack.enter_context((folder / f"api{i}.log").open("xb"))
            app = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "factoryflow.main:app",
                    "--fd",
                    str(sock.fileno()),
                    "--no-access-log",
                ],
                env=dict(os.environ, FFWMS_AUTH="database"),
                pass_fds=(sock.fileno(),),
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            stack.callback(stop, app)
            deadline = monotonic() + 30
            with httpx.Client(base_url=url, trust_env=False, timeout=3) as c:
                while True:
                    assert app.poll() is None and monotonic() < deadline, "API 未就绪"
                    try:
                        resp = c.get("/health/ready")
                        assert resp.status_code == 200, resp.status_code
                        break
                    except (httpx.ConnectError, httpx.TimeoutException):
                        Event().wait(0.15)
            sock.close()
            urls.append(url)
            print("应用已就绪", app.pid, url, flush=True)
        yield urls
