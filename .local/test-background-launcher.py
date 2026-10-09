"""Manual integration check: run only while ALAS is stopped."""
from pathlib import Path
import subprocess
import urllib.request

import psutil


ROOT = Path(__file__).resolve().parent.parent


def launch(command):
    process = subprocess.Popen(
        [str(ROOT / command), "--no-browser"], cwd=str(ROOT),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        output, _ = process.communicate(timeout=45)
    except subprocess.TimeoutExpired:
        process.terminate()
        process.communicate(timeout=35)
        raise AssertionError("Launcher did not return; ALAS is still tied to its terminal")
    print(output.strip())
    assert process.returncode == 0, output


def listener():
    result = subprocess.run(
        ["/usr/sbin/lsof", "-t", "-iTCP:22267", "-sTCP:LISTEN"],
        capture_output=True, text=True,
    )
    pids = set(result.stdout.split())
    assert len(pids) == 1, "Expected exactly one ALAS server: %r" % pids
    return psutil.Process(int(pids.pop()))


if __name__ == "__main__":
    launch("Start ALAS.command")
    server = listener()
    assert server.ppid() == 1, "ALAS still depends on its launcher process"
    with urllib.request.urlopen("http://127.0.0.1:22267/", timeout=5) as response:
        assert response.status == 200
    children = server.children(recursive=True)
    launch("Start ALAS.command")
    assert listener().pid == server.pid, "Repeated Start spawned another server"
    launch("Stop ALAS.command")
    _, alive = psutil.wait_procs([server] + children, timeout=10)
    assert not alive, "Stop left ALAS processes running: %r" % alive
    launch("Stop ALAS.command")
    print("PASS: detached launch, HTTP, repeated start, stop, and child cleanup")
