"""Wall-clock benchmark of Prime sandbox admission (run by hand; not collected by pytest):

    uv run --no-project --with prime-sandboxes==0.5.1 --with-editable base_forum/pier_adapter -- \
        python base_forum/scripts/tests/bench_prime_admission.py

Mocked SDK with latency scaled 10x down: a listing takes 0.2 s plus 1 ms per live sandbox, a create 0.1 s. Two
coordinators in different job folders request 80 sandboxes each at once, PRIME_MAX_CONCURRENCY=160. Prints the time
with batch admission, and the serial time of one listing plus one create per sandbox under the lock (the old path;
measured at 62.0 s against main's code on 2 December 2026).
"""
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "pier_adapter")]
import run_prime as rp  # noqa: E402


class Slow:
    def __init__(self):
        self.ids = []

    async def list(self, **kw):
        await asyncio.sleep(0.2 + 0.001 * len(self.ids))
        return NS(total=len(self.ids), sandboxes=[NS(id=i, labels=["decorum"]) for i in self.ids])

    async def create(self, request):
        await asyncio.sleep(0.1)
        self.ids.append(f"sb-{len(self.ids) + 1}")
        return NS(id=self.ids[-1])

    async def wait_for_creation(self, sandbox_id):
        pass


def main():
    tmp = Path(tempfile.mkdtemp())
    env = {"PRIME_MAX_CONCURRENCY": "160", "PRIME_IMAGE_CACHE": str(tmp / "cache/prime-images.json")}
    client, cs = Slow(), []
    for k in range(2):
        job = tmp / f"jobs-{k}/job"
        job.mkdir(parents=True)
        rp.save(job / "config.json", {"n_concurrent_trials": 80, "prime": {"team_id": None, "max_concurrency": 160}})
        cs.append(rp.Coordinator(job, client, None, env, poll=3))

    async def one(c, i):
        folder = c.job / f"t{i}"
        folder.mkdir()
        await c.sandbox(folder, {"sandboxes": {}, "jobs": {}}, "agent", "prime/x:v1",
                        {"cpus": 1, "memory_mb": 4096, "storage_mb": 10240})

    async def run():
        began = time.monotonic()
        await asyncio.gather(*(one(c, i) for c in cs for i in range(80)))
        took = time.monotonic() - began
        for c in cs:
            await c.end_admission()
        return took

    took = asyncio.run(run())
    serial = sum(0.2 + 0.001 * k + 0.1 for k in range(160))
    print(f"160 sandboxes: batch admission {took:.2f} s; serial (one listing per create) {serial:.1f} s; x10 for real")


if __name__ == "__main__":
    main()
