"""Demo control: runs, deterministic batches, pause/resume, replay speed, reset/clear."""
from __future__ import annotations

import asyncio
import random
import time
from typing import Any

from payguard import db, scenarios, seed as seeder
from payguard.events import HUB, RUNTIME

DEFAULT_MIX = {"normal": 55, "new_beneficiary": 12, "high_value": 8, "unusual": 8, "rapid": 5, "combined": 5, "insufficient": 4, "duplicate": 3}
CONFIRM_CLEAR = "CLEAR DEMO DATA"


class DemoController:
    def __init__(self, platform) -> None:
        self.p = platform
        self.task: asyncio.Task | None = None
        self.state: dict[str, Any] = {"mode": "idle", "total": 0, "done": 0, "current": None, "seed": None, "started_at": None, "batch_id": None, "log": []}
        self._resume = asyncio.Event(); self._resume.set()
        self._stop = False

    # ---- environment
    def status(self) -> dict[str, Any]:
        return {**self.state, "run_id": db.get_meta("run_id"), "env_seed": db.get_meta("seed"), "paused": RUNTIME.paused, "speed": RUNTIME.speed, "stage_dwell_ms": RUNTIME.stage_dwell_ms,
                "has_accounts": bool(db.q1("SELECT 1 x FROM accounts LIMIT 1")), "clients": len(HUB.clients), "mix": DEFAULT_MIX}

    async def broadcast(self) -> None:
        await HUB.emit("demo", self.status())

    async def stop(self) -> None:
        self._stop = True
        self._resume.set()
        if self.task and not self.task.done():
            try:
                await asyncio.wait_for(self.task, 10)
            except Exception:  # noqa: BLE001
                self.task.cancel()
        self.state.update({"mode": "idle", "current": None})

    async def reset(self, seed: int = 42, label: str = "demo") -> dict[str, Any]:
        await self.stop()
        for t in list(self.p.tasks):
            t.cancel()
        self.p.locks.clear(); self.p.pin_failures.clear()
        seeder.clear_all(include_audit=False)
        run_id = seeder.load_environment(seed, label)
        self.state.update({"mode": "idle", "total": 0, "done": 0, "current": None, "seed": seed, "log": [], "batch_id": None})
        await self.p.audit("DEMO_RESET", actor="demo-control", entity_type="run", entity_id=run_id, detail={"seed": seed})
        await HUB.emit("reset", {"run_id": run_id})
        await self.broadcast()
        return self.status()

    async def load_accounts(self, seed: int = 42) -> dict[str, Any]:
        if db.q1("SELECT 1 x FROM accounts LIMIT 1"):
            return self.status()
        seeder.clear_all(include_audit=False)
        seeder.load_environment(seed, "demo")
        await HUB.emit("reset", {"run_id": db.get_meta("run_id")})
        await self.broadcast()
        return self.status()

    async def clear(self, confirm: str) -> dict[str, Any]:
        if confirm != CONFIRM_CLEAR:
            raise ValueError(f"Type exactly '{CONFIRM_CLEAR}' to confirm")
        await self.stop()
        seeder.clear_all(include_audit=True)
        with db.tx() as c:
            db.audit(c, "DEMO_DATA_CLEARED", actor="demo-control", entity_type="run", entity_id="all", run_id="-", detail={"audit_purged_by_explicit_confirmation": True})
        await HUB.emit("reset", {"run_id": None})
        await self.broadcast()
        return self.status()

    # ---- controls
    async def set_runtime(self, speed: float | None = None, dwell: int | None = None, paused: bool | None = None) -> dict[str, Any]:
        if speed is not None:
            RUNTIME.speed = min(max(float(speed), 0.25), 20.0)
        if dwell is not None:
            RUNTIME.stage_dwell_ms = min(max(int(dwell), 0), 3000)
        if paused is not None:
            RUNTIME.paused = bool(paused)
            (self._resume.clear if paused else self._resume.set)()
            await self.p.audit("SIMULATION_PAUSED" if paused else "SIMULATION_RESUMED", actor="demo-control", entity_type="run", entity_id=db.get_meta("run_id"))
        await self.broadcast()
        return self.status()

    def _system_auth(self, account_id: str) -> str:
        auth_id = db.new_id("AUTH")
        with db.tx() as c:
            c.execute("INSERT INTO auth_sessions(auth_id,account_id,ts,expires_at) VALUES (?,?,?,?)", (auth_id, account_id, db.utcnow(), time.time() + 3600))
            db.audit(c, "AUTHENTICATION_COMPLETED", actor="demo-control", entity_type="account", entity_id=account_id, detail={"method": "scripted demo session (no PIN)", "auth_id": auth_id})
        return auth_id

    async def run_scenario(self, account_id: str, scenario_id: str, amount: float | None = None) -> dict[str, Any]:
        """Operator-triggered single scenario (fire-and-track)."""
        if self.task and not self.task.done():
            raise RuntimeError("A batch is already running; stop or wait for it first")
        batch_id = db.new_id("SCN")
        self.state.update({"mode": "scenario", "total": 1, "done": 0, "current": {"scenario": scenario_id, "account": account_id}, "batch_id": batch_id, "log": []})
        self._stop = False

        async def go():
            try:
                res = await scenarios.run_plan(self.p, account_id, self._system_auth(account_id), scenario_id, int(db.get_meta("seed") or 42), "scenario", nonce=batch_id, amount=amount)
                self.state["log"].append({"scenario": scenario_id, "account": account_id, "txns": [r["txn_id"] for r in res]})
            finally:
                self.state.update({"mode": "idle", "done": 1, "current": None})
                await self.broadcast()
        self.task = asyncio.create_task(go())
        await self.broadcast()
        return self.status()

    async def start_batch(self, n: int, seed: int, mix: dict[str, int] | None = None) -> dict[str, Any]:
        if self.task and not self.task.done():
            raise RuntimeError("A batch is already running")
        mix = {k: v for k, v in (mix or DEFAULT_MIX).items() if k in scenarios.BY_ID and v > 0}
        if not mix:
            raise ValueError("Empty scenario mix")
        n = min(max(int(n), 1), 500)
        rng = random.Random(f"batch:{seed}")
        customers = [r["account_id"] for r in db.q("SELECT account_id FROM accounts WHERE kind='customer' ORDER BY account_id")]
        if not customers:
            raise ValueError("No accounts loaded")
        plan_items = [(rng.choice(customers), rng.choices(list(mix), weights=list(mix.values()))[0]) for _ in range(n)]
        batch_id = db.new_id("BATCH")
        self._stop = False
        self.state.update({"mode": "batch", "total": n, "done": 0, "seed": seed, "batch_id": batch_id, "started_at": db.utcnow(), "log": []})
        await self.p.audit("BATCH_STARTED", actor="demo-control", entity_type="batch", entity_id=batch_id, detail={"n": n, "seed": seed, "mix": mix})

        async def go():
            try:
                for i, (acct, scn) in enumerate(plan_items):
                    await self._resume.wait()
                    if self._stop:
                        break
                    self.state["current"] = {"scenario": scn, "account": acct, "index": i + 1}
                    await self.broadcast()
                    try:
                        res = await scenarios.run_plan(self.p, acct, self._system_auth(acct), scn, seed, "batch", nonce=f"{batch_id}:{i}")
                        self.state["log"] = (self.state["log"] + [{"scenario": scn, "account": acct, "txns": [r["txn_id"] for r in res]}])[-30:]
                    except Exception as exc:  # noqa: BLE001
                        self.state["log"] = (self.state["log"] + [{"scenario": scn, "account": acct, "error": str(exc)}])[-30:]
                    self.state["done"] = i + 1
                    await asyncio.sleep(max(0.05, 0.9 / RUNTIME.speed))
            finally:
                self.state.update({"mode": "idle", "current": None})
                await self.p.audit("BATCH_FINISHED", actor="demo-control", entity_type="batch", entity_id=batch_id, detail={"done": self.state["done"], "of": n, "stopped": self._stop})
                await self.broadcast()
        self.task = asyncio.create_task(go())
        await self.broadcast()
        return self.status()
