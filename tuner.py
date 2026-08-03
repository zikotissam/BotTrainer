#!/usr/bin/env python3
"""
Portable GA hyperparameter tuner — reads all param specs from config.

Usage:
    python tuner.py --config config.json [--max-generations 20]

Config format:
{
  "workspace": "/path/to/project",
  "bot_source": "src/myBot.cpp",
  "referee_source": "src/referee.cpp",
  "opponents": [{"path": "src/opp.cpp", "weight": 1.0}],
  "params": [
    {"name": "WEIGHT_X", "kind": "float", "lo": 0, "hi": 100, "default": 50, "enabled": true}
  ],
  "ga": { "population": 12, "elite": 3, ... }
}

Exit codes:
  0 — found a winner (WR >= target)
  2 — max-generations exhausted (Nash)
"""
import argparse
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

RESULT_RE = re.compile(
    r"^(P0_WIN|P1_WIN|TIE)\s+(-?\d+)\s+(-?\d+)\s+losses=(\d+),(\d+)\s+turns=(\d+)\s+seed=(\d+)"
)
MAX_TURNS = 200


@dataclass(frozen=True)
class ParamSpec:
    name: str
    kind: str  # int | float
    lo: float
    hi: float
    default: float
    enabled: bool = True  # False = frozen at default


def load_config(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def specs_from_config(cfg: dict) -> List[ParamSpec]:
    specs = []
    for p in cfg.get("params", []):
        enabled = p.get("enabled", True)
        lo = p["lo"] if enabled else p["default"]
        hi = p["hi"] if enabled else p["default"]
        specs.append(ParamSpec(
            name=p["name"],
            kind=p.get("kind", "float"),
            lo=lo, hi=hi,
            default=p["default"],
            enabled=enabled,
        ))
    return specs


def run_cmd(cmd: List[str], timeout: int = 300) -> str:
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stdout[-3000:]}")
    return proc.stdout.strip()


def parse_result_line(output: str) -> Tuple[str, int, int, int, int, int]:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    for line in reversed(lines):
        m = RESULT_RE.match(line)
        if m:
            return (m.group(1), int(m.group(2)), int(m.group(3)),
                    int(m.group(4)), int(m.group(5)), int(m.group(6)))
    tail = "\n".join(lines[-10:])
    raise RuntimeError(f"Could not parse referee output. Tail:\n{tail}")


def clamp(spec: ParamSpec, v: float):
    vv = max(spec.lo, min(spec.hi, v))
    return int(round(vv)) if spec.kind == "int" else round(float(vv), 6)


def defaults(specs: List[ParamSpec]) -> Dict[str, object]:
    return {s.name: (int(s.default) if s.kind == "int" else float(s.default)) for s in specs}


def random_candidate(rng: random.Random, specs: List[ParamSpec]) -> Dict[str, object]:
    out = {}
    for s in specs:
        if not s.enabled or s.lo == s.hi:
            out[s.name] = int(s.default) if s.kind == "int" else float(s.default)
        elif s.kind == "int":
            out[s.name] = rng.randint(int(s.lo), int(s.hi))
        else:
            out[s.name] = round(rng.uniform(s.lo, s.hi), 6)
    return out


def mutate_candidate(rng: random.Random, base: Dict[str, object],
                     strength: float, specs: List[ParamSpec]) -> Dict[str, object]:
    c = dict(base)
    for s in specs:
        if not s.enabled or s.lo == s.hi:
            continue
        if rng.random() < 0.55:
            span = s.hi - s.lo
            if s.kind == "int":
                step = max(1, int(round(strength * span * 0.12)))
                c[s.name] = clamp(s, int(c[s.name]) + rng.randint(-step, step))
            else:
                sigma = max(1e-6, span * 0.12 * strength)
                c[s.name] = clamp(s, float(c[s.name]) + rng.gauss(0.0, sigma))
    return c


def crossover(rng: random.Random, a: Dict[str, object],
              b: Dict[str, object], specs: List[ParamSpec]) -> Dict[str, object]:
    child = {}
    for s in specs:
        av, bv = a[s.name], b[s.name]
        if not s.enabled or s.lo == s.hi:
            child[s.name] = av
            continue
        if s.kind == "int":
            child[s.name] = int(av) if rng.random() < 0.5 else int(bv)
            if rng.random() < 0.2:
                child[s.name] = int(round((int(av) + int(bv)) / 2.0))
            child[s.name] = clamp(s, child[s.name])
        else:
            w = rng.random()
            child[s.name] = clamp(s, float(av) * w + float(bv) * (1.0 - w))
    return child


def params_key(params: Dict[str, object], specs: List[ParamSpec]) -> str:
    parts = []
    for s in specs:
        v = params[s.name]
        parts.append(f"{s.name}={int(v)}" if s.kind == "int" else f"{s.name}={float(v):.6f}")
    return "|".join(parts)


def params_hash(params: Dict[str, object], specs: List[ParamSpec]) -> str:
    return hashlib.sha1(params_key(params, specs).encode()).hexdigest()[:16]


def compile_bot(src: Path, out_bin: Path, params: Dict[str, object], specs: List[ParamSpec]) -> None:
    cmd = ["g++", "-std=c++17", "-O3", "-pipe", str(src), "-o", str(out_bin)]
    for s in specs:
        v = params[s.name]
        cmd.append(f"-D{s.name}={int(v)}" if s.kind == "int" else f"-D{s.name}={float(v):.6f}")
    run_cmd(cmd, timeout=300)


def ensure_referee(ref_src: Path, ref_bin: Path) -> None:
    if ref_bin.exists() and ref_bin.stat().st_mtime >= ref_src.stat().st_mtime:
        return
    run_cmd(["g++", "-std=c++17", "-O3", "-pipe", str(ref_src), "-o", str(ref_bin)], timeout=300)


def run_one_game(ref_bin: Path, p0_bin: Path, p1_bin: Path, seed: int) -> dict:
    out = run_cmd([str(ref_bin), str(p0_bin), str(p1_bin), str(seed), "--quiet"], timeout=240)
    result, p0s, p1s, p0l, p1l, turns = parse_result_line(out)
    return {"result": result, "p0_score": p0s, "p1_score": p1s,
            "p0_losses": p0l, "p1_losses": p1l, "turns": turns}


def game_fitness(cand_win: bool, cand_tie: bool, turns: int,
                 score_diff: int, losses_diff: int, cand_score: int) -> float:
    suicide_penalty = -800_000.0 if cand_score == 0 else 0.0
    if cand_win:
        return 900_000 + score_diff * 30_000 + losses_diff * 14_000 + (MAX_TURNS - turns) * 2_500 + suicide_penalty
    if cand_tie:
        return 40_000 + score_diff * 34_000 + losses_diff * 26_000 - turns * 40 + suicide_penalty
    return -700_000 + score_diff * 24_000 + losses_diff * 18_000 + turns * 200 + suicide_penalty


def evaluate_candidate(ref_bin, cand_bin, base_bin, seeds, workers):
    tasks = []
    for sd in seeds:
        tasks.append((sd, True))
        tasks.append((sd, False))

    wins = ties = losses = turns_sum = diff_sum = losses_diff_sum = 0
    fit_sum = 0.0

    def run_task(task):
        sd, cand_is_p0 = task
        p0 = cand_bin if cand_is_p0 else base_bin
        p1 = base_bin if cand_is_p0 else cand_bin
        g = run_one_game(ref_bin, p0, p1, sd)
        if cand_is_p0:
            cs, os_, cl, ol = g["p0_score"], g["p1_score"], g["p0_losses"], g["p1_losses"]
            cw = g["result"] == "P0_WIN"
        else:
            cs, os_, cl, ol = g["p1_score"], g["p0_score"], g["p1_losses"], g["p0_losses"]
            cw = g["result"] == "P1_WIN"
        return cw, g["result"] == "TIE", g["turns"], cs - os_, ol - cl, cs

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(run_task, t) for t in tasks]
        for f in as_completed(futures):
            cw, ct, t, sd_, ld, cs = f.result()
            if cw: wins += 1
            elif ct: ties += 1
            else: losses += 1
            turns_sum += t; diff_sum += sd_; losses_diff_sum += ld
            fit_sum += game_fitness(cw, ct, t, sd_, ld, cs)

    games = max(1, len(tasks))
    return {"games": games, "wins": wins, "ties": ties, "losses": losses,
            "win_rate": (wins + 0.5 * ties) / games,
            "avg_turns": turns_sum / games, "avg_score_diff": diff_sum / games,
            "avg_losses_diff": losses_diff_sum / games, "fitness": fit_sum / games}


def evaluate_vs_pool(ref_bin, cand_bin, opp_bins, seeds, workers, weights=None):
    per_opp = [evaluate_candidate(ref_bin, cand_bin, ob, seeds, workers) for ob in opp_bins]
    n = len(per_opp)
    w = weights if weights and len(weights) == n else [1.0] * n
    tw = max(1e-9, sum(m["games"] * w[i] for i, m in enumerate(per_opp)))

    total_games = sum(m["games"] for m in per_opp)
    total_wins = sum(m["wins"] for m in per_opp)
    total_ties = sum(m["ties"] for m in per_opp)
    total_losses = sum(m["losses"] for m in per_opp)
    wr = (total_wins + 0.5 * total_ties) / max(1, total_games)
    asd = sum(m["avg_score_diff"] * m["games"] * w[i] for i, m in enumerate(per_opp)) / tw
    ald = sum(m["avg_losses_diff"] * m["games"] * w[i] for i, m in enumerate(per_opp)) / tw
    at = sum(m["avg_turns"] * m["games"] * w[i] for i, m in enumerate(per_opp)) / tw
    fit = sum(m["fitness"] * m["games"] * w[i] for i, m in enumerate(per_opp)) / tw

    return {"games": total_games, "wins": total_wins, "ties": total_ties, "losses": total_losses,
            "win_rate": wr, "avg_turns": at, "avg_score_diff": asd, "avg_losses_diff": ald,
            "fitness": fit, "per_opponent": [
                {"name": opp_bins[i].stem, **per_opp[i]} for i in range(n)]}


def stable_seeds(rng, n):
    return [rng.randint(1, 10**9 - 1) for _ in range(n)]


def log_jsonl(path, item):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, sort_keys=True) + "\n")


def format_compile_cmd(src, out_bin, params, specs):
    flags = " ".join(
        f"-D{s.name}={int(params[s.name])}" if s.kind == "int" else f"-D{s.name}={float(params[s.name]):.6f}"
        for s in specs
    )
    return f"g++ -std=c++17 -O3 -pipe {flags} {src} -o {out_bin}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Portable GA hyperparameter tuner")
    ap.add_argument("--config", required=True, help="Path to config.json")
    ap.add_argument("--max-generations", type=int, default=0)
    ap.add_argument("--seed", type=int, default=20260314)
    ap.add_argument("--base-params", default=None)
    ap.add_argument("--add-baseline-as-opponent", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config)
    specs = specs_from_config(cfg)
    ga = cfg.get("ga", {})

    ws = Path(cfg["workspace"]).resolve()
    src = ws / cfg["bot_source"]
    ref_src = ws / cfg["referee_source"]
    artifacts = ws / cfg.get("artifacts_dir", "trainer_artifacts")
    bins_dir = artifacts / "bins"
    artifacts.mkdir(parents=True, exist_ok=True)
    bins_dir.mkdir(parents=True, exist_ok=True)
    log_path = artifacts / "results.jsonl"
    best_path = artifacts / "best_result.json"

    population = ga.get("population", 12)
    elite_n = ga.get("elite", 3)
    seeds_per_eval = ga.get("seeds_per_eval", 30)
    verify_seeds_n = ga.get("verify_seeds", 40)
    verify_rounds = ga.get("verify_rounds", 2)
    target_wr = ga.get("target_winrate", 0.75)
    min_wr_opp = ga.get("min_wr_per_opponent", 0.0)
    workers = ga.get("workers", max(1, (os.cpu_count() or 4) - 2))
    max_gen = args.max_generations or ga.get("max_generations", 0)

    enabled_names = [s.name for s in specs if s.enabled and s.lo != s.hi]
    frozen_names = [s.name for s in specs if not s.enabled or s.lo == s.hi]
    print(f"[config] tuning: {enabled_names}", flush=True)
    if frozen_names:
        print(f"[config] frozen: {frozen_names}", flush=True)
    print(f"[config] pop={population} elite={elite_n} seeds={seeds_per_eval} "
          f"verify={verify_seeds_n}x{verify_rounds} target_wr={target_wr} workers={workers}", flush=True)

    ref_bin = bins_dir / "referee"
    ensure_referee(ref_src, ref_bin)

    opp_bins = []
    opp_weights = []
    for opp in cfg.get("opponents", []):
        opp_src = ws / opp["path"]
        if not opp_src.exists():
            raise FileNotFoundError(f"Opponent not found: {opp_src}")
        opp_bin = bins_dir / f"opp_{opp_src.stem}"
        if not opp_bin.exists() or opp_bin.stat().st_mtime < opp_src.stat().st_mtime:
            print(f"[build] compiling {opp_src.name}", flush=True)
            run_cmd(["g++", "-std=c++17", "-O3", "-pipe", str(opp_src), "-o", str(opp_bin)])
        opp_bins.append(opp_bin)
        opp_weights.append(opp.get("weight", 1.0))
        print(f"[opp] {opp_src.name} (w={opp.get('weight', 1.0)})", flush=True)

    # Base params
    base_params = defaults(specs)
    if args.base_params:
        raw = json.loads(Path(args.base_params).read_text())
        bp = raw.get("params", raw)
        base_params.update({k: v for k, v in bp.items() if k in base_params})
        print(f"[base] loaded from {args.base_params}", flush=True)

    src_mtime = src.stat().st_mtime
    bh = params_hash(base_params, specs)
    baseline_bin = bins_dir / f"baseline_{bh}"
    if not baseline_bin.exists() or baseline_bin.stat().st_mtime < src_mtime:
        print("[build] compiling baseline", flush=True)
        compile_bot(src, baseline_bin, base_params, specs)

    eval_weights = list(opp_weights)
    if args.add_baseline_as_opponent and args.base_params:
        opp_bins.append(baseline_bin)
        eval_weights.append(1.0)
        print("[opp] added baseline as opponent (self-play)", flush=True)

    rng = random.Random(args.seed)
    compiled_cache = {}

    def get_or_compile(params):
        key = params_key(params, specs)
        if key in compiled_cache and compiled_cache[key].exists():
            return compiled_cache[key]
        h = params_hash(params, specs)
        out = bins_dir / f"cand_{h}"
        if not out.exists() or out.stat().st_mtime < src_mtime:
            compile_bot(src, out, params, specs)
        compiled_cache[key] = out
        return out

    def eval_and_record(gen, idx, params, seeds):
        t0 = time.time()
        b = get_or_compile(params)
        m = evaluate_vs_pool(ref_bin, b, opp_bins, seeds, workers, eval_weights)
        row = {"ts": time.time(), "generation": gen, "index": idx, "params": params,
               "metrics": m, "bin": str(b), "elapsed_sec": round(time.time() - t0, 3)}
        log_jsonl(log_path, row)
        return row

    # Initial population
    pop = [base_params]
    for _ in range(max(0, population - 1)):
        if rng.random() < 0.5:
            pop.append(mutate_candidate(rng, base_params, rng.uniform(0.6, 1.4), specs))
        else:
            pop.append(random_candidate(rng, specs))

    generation = 0
    best_row = None

    while True:
        generation += 1
        eval_seeds = stable_seeds(rng, seeds_per_eval)
        print(f"\n[gen {generation}] evaluating {len(pop)} candidates with {2 * len(eval_seeds)} games each", flush=True)

        scored = []
        for i, cand in enumerate(pop):
            try:
                row = eval_and_record(generation, i, cand, eval_seeds)
                m = row["metrics"]
                po = "  ".join(f"{o['name']}:{o['win_rate']:.2f}" for o in m.get("per_opponent", []))
                print(f"  cand {i:02d} WR={m['win_rate']:.3f} W={m['wins']} T={m['ties']} L={m['losses']} "
                      f"pts={m['avg_score_diff']:+.1f} fit={m['fitness']:.0f}"
                      + (f"  [{po}]" if po else ""), flush=True)
                scored.append(row)
            except Exception as e:
                print(f"  cand {i:02d} failed: {e}", flush=True)

        if not scored:
            raise RuntimeError("No candidates evaluated.")

        scored.sort(key=lambda r: (r["metrics"]["fitness"], r["metrics"]["win_rate"],
                                   r["metrics"]["avg_score_diff"]), reverse=True)

        gen_best = scored[0]
        if best_row is None or (
            (gen_best["metrics"]["fitness"], gen_best["metrics"]["win_rate"]) >
            (best_row["metrics"]["fitness"], best_row["metrics"]["win_rate"])
        ):
            best_row = gen_best

        tm = gen_best["metrics"]
        print(f"[gen {generation}] best WR={tm['win_rate']:.3f} fit={tm['fitness']:.1f}", flush=True)

        # Verify
        verify_ok = True
        verify_rows = []
        for vr in range(verify_rounds):
            vs = stable_seeds(rng, verify_seeds_n)
            vm = evaluate_vs_pool(ref_bin, Path(gen_best["bin"]), opp_bins, vs, workers, eval_weights)
            verify_rows.append(vm)
            po = "  ".join(f"{o['name']}:{o['win_rate']:.2f}" for o in vm.get("per_opponent", []))
            print(f"  verify {vr+1}/{verify_rounds}: WR={vm['win_rate']:.3f} fit={vm['fitness']:.1f}"
                  + (f"  [{po}]" if po else ""), flush=True)
            if vm["win_rate"] < target_wr:
                verify_ok = False
            if min_wr_opp > 0:
                for o in vm.get("per_opponent", []):
                    if o["win_rate"] < min_wr_opp:
                        print(f"  verify: {o.get('name','?')} WR={o['win_rate']:.3f} < min {min_wr_opp}", flush=True)
                        verify_ok = False

        payload = {
            "updated_at": time.time(), "target_winrate": target_wr,
            "best_eval": best_row, "latest_generation": generation,
            "latest_verify": verify_rows,
            "compile_command": format_compile_cmd(src, bins_dir / "production", best_row["params"], specs),
            "best_compile_command": format_compile_cmd(src, bins_dir / "production", best_row["params"], specs),
        }
        best_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        if verify_ok:
            payload["best_eval"] = gen_best
            payload["best_compile_command"] = format_compile_cmd(src, bins_dir / "production", gen_best["params"], specs)
            best_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            print(f"\n[success] passed verification! WR >= {target_wr}", flush=True)
            print(f"[success] params: {json.dumps(gen_best['params'], sort_keys=True)}", flush=True)
            print(f"[success] build: {payload['best_compile_command']}", flush=True)
            return 0

        if max_gen > 0 and generation >= max_gen:
            print(f"\n[stop] max generations ({max_gen}) reached", flush=True)
            print(f"[best-so-far] {json.dumps(best_row['params'], sort_keys=True)}", flush=True)
            return 2

        # Next generation
        en = max(1, min(elite_n, len(scored)))
        elites = [scored[i]["params"] for i in range(en)]
        new_pop = [dict(e) for e in elites]
        while len(new_pop) < population:
            if rng.random() < 0.15:
                new_pop.append(random_candidate(rng, specs))
            else:
                child = crossover(rng, rng.choice(elites), rng.choice(elites), specs)
                child = mutate_candidate(rng, child, rng.uniform(0.5, 1.3), specs)
                new_pop.append(child)
        pop = new_pop


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
