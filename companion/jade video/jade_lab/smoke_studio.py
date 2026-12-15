"""Opt-in integration check: isolated queue with the user's existing GPT CLI, never video generation.

Run from FVideo root with its platform Python, e.g.
.venv-platform/bin/python "../jade video/jade_lab/smoke_studio.py" --gpt
"""

from pathlib import Path
import argparse, asyncio, contextlib, sys, time, tempfile
import lab, reason, remix

ROOT = lab.ROOT.parent / "fvideo"
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpt", required=True, action="store_true")
    parser.add_argument("--cases", nargs="+", default=["P04", "N04"], choices=["P04", "N04"])
    args = parser.parse_args()
    from tests.conftest import offline_studio
    from tests.test_copy_studio import _create_app, STUDIO, MockSuccessProvider, CapabilityResult, TestClient
    from pytest import MonkeyPatch

    with tempfile.TemporaryDirectory() as work, MonkeyPatch.context() as patch:
        path = Path(work)
        sandbox = contextlib.contextmanager(offline_studio.__wrapped__)
        with sandbox(patch, path), TestClient(_create_app(path)) as client:
            rt = client.app.state.runtime

            async def invoke(req):
                if not req.node_name.startswith(("copy_", "prompt_", "topic_")):
                    raise ValueError("Only plan-only text stages are allowed")
                prompt = req.payload["prompt"]
                assert "爆款仿创" in prompt
                print(req.run_id, req.node_name, "requested", flush=True)
                data = await asyncio.to_thread(reason.invoke, prompt, req.output_schema)
                return CapabilityResult(provider="codex.local", status="completed", data=data)

            provider = MockSuccessProvider("codex.local", response_factory=invoke, cost_usd=0)
            rt.router.register_provider("codex.local", provider)
            rt.router.reload_from_yaml()
            ids = {}
            for k in args.cases:
                sk = remix.reference(k)["skeleton"]
                goal = "到店" if k == "P04" else "询价"
                sk["jadeReference"].update(axes=["hook", "pace", "conversion"], goal=goal)
                sk["shortTag"] += " · " + goal
                sk["spokespersonLogic"]["ctaIntent"] = ["location" if goal == "到店" else "quote"]
                resp = client.post(
                    STUDIO + "/tasks",
                    json=dict(
                        regions=["台湾"],
                        duration=28 if k == "P04" else 24,
                        host_share_tenths=9,
                        auto_duration=False,
                        variants_per_region=1,
                        reasoning_effort="high",
                        skeleton_mode="sequential",
                        skeleton_start_index=0,
                        skeleton_pool=[sk],
                        plan_only=True,
                        brand_brief="围绕同光线下实际看得到的差异，只做一个引导。不提优惠、数量、活动和未经证实的承诺。",
                    ),
                )
                assert resp.status_code == 200, resp.text[:300]
                ids[k] = resp.json()["tasks"][0]["id"]
            print(ids, flush=True)
            deadline = time.monotonic() + 1400
            failed = []
            while ids and time.monotonic() < deadline:
                for k, run in list(ids.items()):
                    d = client.get(STUDIO + "/batches/" + run).json()["batch"]
                    if d["run_status"] not in ("DONE", "ESCALATED"):
                        continue
                    job = d["jobs"][0] if d["jobs"] else {}
                    if not job.get("video_prompt") or d["run_status"] != "DONE":
                        failed.append(k)
                        print(k, "failed", str(d.get("error"))[:400], str(job.get("error"))[:400], flush=True)
                    else:
                        print(k, d["run_status"], job["skeleton_short_tag"], job["copywriting"], flush=True)
                        fields = (
                            "title",
                            "skeleton_short_tag",
                            "copywriting",
                            "video_prompt",
                            "duration",
                            "role_mode",
                            "region",
                        )
                        lab.save(lab.DATA / "live" / k / "studio_example.json", {f: job[f] for f in fields})
                    del ids[k]
                if ids:
                    time.sleep(1)
            assert not ids and not failed, (ids, failed)
            print("PASS", len(provider.calls), "GPT text calls, 0 productions", flush=True)


if __name__ == "__main__":
    main()
