"""Reproduce the fuzzy ASP benchmark matrix recorded in runs/."""

import argparse
import csv
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "runs"
DEFAULT_CONTROLLERS = ("gnn", "gnn-rnn")
CONTROLLERS = (*DEFAULT_CONTROLLERS, "rnn")
DIFFICULTIES = ("easy", "medium", "hard")
TEST_ITERS = 50
THRESHOLD = 0.5
HISTORICAL_RUNS = {
    "3lp": {
        "easy": ARCHIVE / "random_asp/3lp/easy/run_20261118_162858",
        "medium": ARCHIVE / "random_asp/3lp/medium/run_20261118_152013",
    },
    "neutral": {d: ARCHIVE / "graph_coloring" / d / "neutral" for d in DIFFICULTIES[:2]},
    "ordered-anchored": {
        d: ARCHIVE / "graph_coloring" / d / "ordered_anchored" for d in DIFFICULTIES[:2]
    },
}
TEST_SPLITS = {
    "3lp": {d: Path("3lp") / f"test_{d}" for d in DIFFICULTIES},
    "neutral": {d: Path("neutral/test") / d for d in DIFFICULTIES},
    "ordered-anchored": {d: Path("graph_coloring_ordered_anchored/test") / d for d in DIFFICULTIES},
}
TRAIN_OPTIONS = (
    "seed", "verbosity", "max_stable_models", "epochs", "lr", "model_iters", "atom_hidden",
    "logical_dimension", "tnorm", "tnorm_wfs", "decision_normalization", "loss_type",
    "log_every", "sample_threshold", "batch_size", "convergence_tol", "disable_convergence",
    "clingo_path",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--controller", "--decision-controller", choices=CONTROLLERS, action="append",
                        help="Repeatable. Defaults to gnn and gnn-rnn.")
    parser.add_argument("--benchmark", choices=HISTORICAL_RUNS, action="append",
                        help="Repeatable. Defaults to all three historical benchmarks.")
    parser.add_argument("--difficulty", choices=DIFFICULTIES[:2], action="append",
                        help="Repeatable training split. Tests always cover easy, medium and hard.")
    parser.add_argument("--benchmark-root", type=Path, default=ROOT / "benchmarks")
    parser.add_argument("--log-root", type=Path, default=ARCHIVE / "fuzzy_asp")
    parser.add_argument("--epochs", type=int, help="Override the archived training epoch count.")
    parser.add_argument("--batch-size", type=int, help="Override the archived batch size.")
    parser.add_argument("--clingo-path", help="Override the Clingo executable.")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print the benchmark matrix.")
    args = parser.parse_args()
    for name in ("epochs", "batch_size"):
        value = getattr(args, name)
        if value is not None and value < 1:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    return args


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def run_script(script: str, *args: str | Path | int | float) -> None:
    command = [sys.executable, str(ROOT / "src" / script), *map(str, args)]
    print(shlex.join(command), flush=True)
    subprocess.run(command, cwd=ROOT, check=True)


def benchmark_path(path: str, root: Path) -> Path:
    parts = Path(path).parts
    return root.joinpath(*parts[parts.index("benchmarks") + 1:])


def program_names(directory: Path, suffixes: tuple[str, ...] = (".lp",)) -> set[str]:
    names = {path.name for suffix in suffixes for path in directory.glob(f"*{suffix}") if path.is_file()}
    if not names:
        raise SystemExit(f"No benchmark programs in {directory}. See the dataset setup in README.md.")
    return names


def train(run: Path, config: dict, controller: str, device: str) -> None:
    arguments = ["--run-dir", str(run), "--controller", controller, "--device", device,
                 "--train-dir", str(config["train_dir"]), "--eval-dir", str(config["eval_dir"])]
    for key in TRAIN_OPTIONS:
        value = config.get(key)
        if value is None or value is False:
            continue
        arguments.append("--" + key.replace("_", "-"))
        if value is not True:
            arguments.append(str(value))
    run_script("main.py", *arguments)


def analyze(
    run: Path, tests: dict[str, Path], config: dict, device: str, title: str
) -> dict[str, float]:
    summary = []
    manifests = []
    accuracies = {}
    clingo = ["--clingo-path", config["clingo_path"]] if config.get("clingo_path") else []
    for split, cases_dir in tests.items():
        run_script(
            "analyze.py", "--run-dir", run, "--cases-dir", cases_dir,
            "--device", device, "--seed", config["seed"], "--no-visualize",
            "--model-iters", TEST_ITERS, "--threshold", THRESHOLD, "--timestamp", split, *clingo,
        )
        analysis = run / "analysis" / split
        results = read_json(analysis / "eval.json")
        successes = sum(results.values())
        accuracies[split] = successes / len(results)
        summary.extend((split, successes, len(results)))
        manifests.extend(("--label", split.removeprefix("test_"), "--manifest", analysis / "manifest.json"))
    run_script("experiment_utils/plot_random_asp_difficulty.py", run / "analysis/difficulty_accuracy.png",
               *summary, "--title", f"{title} · Accuracy by difficulty")
    run_script("experiment_utils/plot_random_asp_iterations.py", run / "analysis/iteration_accuracy.png",
               *manifests, "--title", f"{title} · Accuracy by iteration")
    return accuracies


def archived_accuracy(paths, cases: set[str]) -> float | None:
    for path in sorted(paths, reverse=True):
        results = read_json(path)
        if results.keys() == cases:
            return sum(results.values()) / len(results)
    return None


def archived_results(benchmark: str, difficulties: list[str], cases: dict[str, set[str]]) -> dict:
    series = {}
    for difficulty in difficulties:
        run = HISTORICAL_RUNS[benchmark][difficulty]
        prefix = "random_asp_3lp_" if benchmark == "3lp" else "graph_coloring_analysis_"
        series[f"NDProp-RNN (archived) train {difficulty}"] = {
            split: archived_accuracy(run.glob(f"analysis/{prefix}*_{split}/eval.json"), names)
            for split, names in cases.items()
        }

    if benchmark == "3lp":
        matched_splits = {split for values in series.values() for split, value in values.items() if value is not None}
        comparison = ARCHIVE / "random_asp/3lp/random_asp_3lp_method_comparison.csv"
        with comparison.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                method = row["method"]
                split = f"test_{row['difficulty'].lower()}"
                if method.startswith(("Random", "RDProp-")) and split in matched_splits and row["accuracy"]:
                    series.setdefault(method, {})[split] = float(row["accuracy"])
    else:
        root = ARCHIVE / "graph_coloring" / benchmark.replace("-", "_") / "baselines"
        series["Random"] = {
            split: archived_accuracy(root.glob(f"random/*_{split}/eval.json"), names)
            for split, names in cases.items()
        }
        for restarts in (1, 10, 100):
            series[f"RDProp-{restarts}"] = {
                split: archived_accuracy(root.glob(f"rdprop/*_r{restarts}_{split}/eval.json"), names)
                for split, names in cases.items()
            }
    return {method: values for method, values in series.items() if any(v is not None for v in values.values())}


def main() -> None:
    args = parse_args()
    benchmarks = list(dict.fromkeys(args.benchmark or HISTORICAL_RUNS))
    controllers = list(dict.fromkeys(args.controller or DEFAULT_CONTROLLERS))
    difficulties = list(dict.fromkeys(args.difficulty or DIFFICULTIES[:2]))
    benchmark_root = args.benchmark_root.resolve()

    setups = {}
    for benchmark in benchmarks:
        tests = {f"test_{d}": benchmark_root / path for d, path in TEST_SPLITS[benchmark].items()}
        cases = {split: program_names(path) for split, path in tests.items()}
        configs = {}
        for difficulty in difficulties:
            config = read_json(HISTORICAL_RUNS[benchmark][difficulty] / "config.json")
            for key in ("train_dir", "eval_dir"):
                config[key] = benchmark_path(config[key], benchmark_root)
                program_names(config[key], (".lp", ".aspif"))
            for key in ("epochs", "batch_size", "clingo_path"):
                if getattr(args, key) is not None:
                    config[key] = getattr(args, key)
            configs[difficulty] = config
            print(f"{benchmark} train={difficulty} controllers={','.join(controllers)} "
                  f"epochs={config['epochs']} train_dir={config['train_dir']} val_dir={config['eval_dir']}")
        print(f"  Test at {TEST_ITERS} iterations: " + ", ".join(
            f"{path} ({len(cases[split])})" for split, path in tests.items()
        ), flush=True)
        setups[benchmark] = (tests, cases, configs)

    if args.dry_run:
        return

    from plot_random_asp_methods import plot, write_csv

    log_root = args.log_root.resolve()
    log_root.mkdir(parents=True, exist_ok=True)
    session = Path(tempfile.mkdtemp(prefix="run_", dir=log_root))
    print(f"Benchmark outputs: {session}", flush=True)

    for benchmark, (tests, cases, configs) in setups.items():
        series = {}
        for controller in controllers:
            method = f"NDProp-{controller.upper()}"
            for difficulty, config in configs.items():
                run = session / benchmark / controller / difficulty
                title = f"{method} · {benchmark} · Train {difficulty.capitalize()}"
                train(run, config, controller, args.device)
                series[f"{method} train {difficulty}"] = analyze(run, tests, config, args.device, title)
        series.update(archived_results(benchmark, difficulties, cases))
        target = session / benchmark / "method_comparison"
        write_csv(target.with_suffix(".csv"), series)
        plot(target.with_suffix(".png"), benchmark, series, title=f"Fuzzy ASP · {benchmark}")


if __name__ == "__main__":
    main()
