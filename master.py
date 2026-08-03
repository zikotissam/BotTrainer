#!/usr/bin/env python3
"""
Portable master iterative self-play trainer.

Runs tuner.py in cycles. Each cycle's winner becomes the baseline for the next.
Stop when: target cycles reached, or tuner exits with code 2 (Nash Equilibrium).

Usage:
    python master.py --config config.json
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def log(msg: str, log_file: Path) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with log_file.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def write_status(path: Path, payload: dict) -> None:
    payload["updated_at"] = time.time()
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="Portable master iterative self-play trainer")
    ap.add_argument("--config", required=True, help="Path to config.json")
    ap.add_argument("--no-resume", action="store_true")
    args = ap.parse_args()

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    ga = cfg.get("ga", {})

    ws = Path(cfg["workspace"]).resolve()
    artifacts_rel = cfg.get("artifacts_dir", "trainer_artifacts")
    artifacts = ws / artifacts_rel
    cycles_dir = artifacts / "cycles"
    artifacts.mkdir(parents=True, exist_ok=True)
    cycles_dir.mkdir(exist_ok=True)

    master_log = artifacts / "master_log.txt"
    master_status = artifacts / "master_status.json"
    best_result = artifacts / "best_result.json"

    target_cycles = ga.get("target_cycles", 10)
    max_gen = ga.get("max_generations", 20)

    tuner_script = Path(__file__).resolve().parent / "tuner.py"

    def L(msg):
        log(msg, master_log)

    L("=" * 60)
    L("MASTER TRAINER START")
    L(f"Target cycles={target_cycles}  max-gen/cycle={max_gen}")
    L("=" * 60)

    base_params_file = None
    best_overall = None

    # Resume from last completed cycle
    start_cycle = 1
    if not args.no_resume and cycles_dir.exists():
        completed = []
        for f in cycles_dir.iterdir():
            if f.is_file() and f.suffix == ".json" and f.stem.startswith("cycle_") and f.stem.endswith("_winner"):
                try:
                    n = int(f.stem.split("_")[1])
                    completed.append((n, f))
                except (IndexError, ValueError):
                    pass
        if completed:
            last_cycle, last_file = max(completed, key=lambda x: x[0])
            if last_cycle < target_cycles:
                try:
                    data = json.loads(last_file.read_text(encoding="utf-8"))
                    base_params_file = last_file
                    best_overall = {
                        "cycle": last_cycle,
                        "params": data.get("params", data),
                        "metrics": data.get("metrics", {}),
                    }
                    start_cycle = last_cycle + 1
                    L(f"RESUME: found cycle {last_cycle} — starting from cycle {start_cycle}")
                except Exception as e:
                    L(f"RESUME skip: {e}")

    for cycle in range(start_cycle, target_cycles + 1):
        L(f"--- CYCLE {cycle}/{target_cycles} ---")

        write_status(master_status, {
            "current_cycle": cycle, "target_cycles": target_cycles,
            "phase": "tuning", "best_overall": best_overall or {},
        })

        cmd = [
            sys.executable, str(tuner_script),
            "--config", str(Path(args.config).resolve()),
            "--max-generations", str(max_gen),
            "--seed", str(20260314 + cycle),
        ]
        if base_params_file:
            cmd += ["--base-params", str(base_params_file), "--add-baseline-as-opponent"]

        L(f"Launching: {' '.join(cmd)}")
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=str(ws))
        elapsed = round(time.time() - t0, 1)
        exit_code = proc.returncode

        if exit_code == 0:
            if not best_result.exists():
                L(f"ERROR: tuner exited 0 but {best_result} not found.")
                break

            br = json.loads(best_result.read_text())
            winner = br["best_eval"]
            wp = winner["params"]
            wm = winner["metrics"]

            L(f"CYCLE {cycle} SUCCESS in {elapsed}s: WR={wm['win_rate']:.3f} fit={wm['fitness']:.0f}")

            cycle_file = cycles_dir / f"cycle_{cycle:03d}_winner.json"
            cycle_file.write_text(json.dumps({
                "cycle": cycle, "ts": time.time(), "elapsed_sec": elapsed,
                "params": wp, "metrics": wm,
            }, indent=2), encoding="utf-8")

            best_overall = {"cycle": cycle, "params": wp, "metrics": wm}
            base_params_file = cycle_file

            write_status(master_status, {
                "current_cycle": cycle, "target_cycles": target_cycles,
                "phase": "promoting", "best_overall": best_overall,
            })
            L(f"Promoted cycle {cycle} winner as baseline")

        elif exit_code == 2:
            L(f"CYCLE {cycle}: Nash Equilibrium. Training converged.")
            break
        else:
            L(f"CYCLE {cycle}: Tuner exited with code {exit_code}. Stopping.")
            break

    L("=" * 60)
    L("MASTER TRAINER DONE")
    if best_overall:
        L(f"Best (cycle {best_overall['cycle']}): {json.dumps(best_overall['params'], sort_keys=True)}")
    else:
        L("No winner found.")
    L("=" * 60)

    write_status(master_status, {
        "current_cycle": "done", "target_cycles": target_cycles,
        "phase": "done", "best_overall": best_overall or {},
    })
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
