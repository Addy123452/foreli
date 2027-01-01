"""CI integration check against a disposable PostgreSQL service."""
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from time import sleep
from uuid import uuid4

import httpx


def start(stack, port):
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port)])
    stack.callback(process.wait, timeout=10)
    stack.callback(process.terminate)
    url = f"http://127.0.0.1:{port}/api"
    for _ in range(80):
        if process.poll() is not None:
            raise RuntimeError("server startup failed")
        try:
            health = httpx.get(url + "/health").json()
            assert health["storage"] == "postgres" and health["database"] == "connected"
            return url
        except httpx.ConnectError:
            sleep(0.1)
    raise RuntimeError("server startup timed out")


if __name__ == "__main__":
    assert os.environ["FORELI_DATABASE_URL"].endswith("@localhost:5432/foreli_test")
    with ExitStack() as stack, httpx.Client() as client:
        a, b = start(stack, 8191), start(stack, 8192)
        details = {"email": f"{uuid4().hex}@example.test", "password": "temporary-test-only"}
        user = client.post(a + "/auth/register", json=details).raise_for_status().json()
        assert client.get(b + "/auth/me").json()["id"] == user["id"]
        assert client.post(b + "/auth/register", json=details).status_code == 409
        client.post(b + "/tasks", json={"title": "Shared task"}).raise_for_status()
        saved = dict(client.cookies)
        client.post(a + "/auth/logout").raise_for_status()
        assert httpx.get(b + "/auth/me", cookies=saved).status_code == 401
        client.post(b + "/auth/login", json=details).raise_for_status()
        assert client.get(a + "/tasks?q=SHARED").json()[0]["title"] == "Shared task"
        code = client.post(a + "/auth/recovery-code", json={"password": details["password"]}).raise_for_status().json()["code"]
        reset = {"token": code, "password": "replacement-test-only"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda host: httpx.post(host + "/auth/reset", json=reset).status_code, [a, b]))
        assert sorted(results) == [200, 400], results
        assert client.get(a + "/auth/me").status_code == 401
        assert client.post(b + "/auth/login", json=details).status_code == 401
        details["password"] = reset["password"]
        client.post(a + "/auth/login", json=details).raise_for_status()
        assert client.get(b + "/tasks").json()[0]["title"] == "Shared task"
        print("Cross-process sessions, tasks and simultaneous recovery passed")
