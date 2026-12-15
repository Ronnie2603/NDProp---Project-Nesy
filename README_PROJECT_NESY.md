# NDProp Project NeSy

See the [main README](./README.md) for how NDProp works, installation, dependencies, standard entry points, and the original experiment workflows. This document covers the project benchmarks on `master`, the decision-controller and loss experiments on `experimental-*`, and the replication archive on `results`.

## Benchmarks on `master`

### Random ASP

The upstream workflow supports Negative Two Literal (N2L) and 3-LP. The project replicated **3-LP**, training separate models on Easy and Medium and testing each on Easy, Medium, and Hard. These tiers contain programs with 5–10, 11–50, and 51–100 atoms, respectively. Follow the [Random ASP instructions](./README.md#random-asp) for generation, training, analysis, and baselines. The command below uses the default training and test splits for 3-LP.

```bash
bash scripts/random_asp/main.sh all --family 3lp --device cuda:0
```

### SAT graph 3-coloring

The [graph generator](./scripts/graph_coloring/generate_graph.py) uses exact backtracking to keep only colorable graphs and deduplicates graphs across splits. It writes DIMACS `.col` files, fully grounded ASP `.lp` files, and metadata containing the coloring witnesses. The default benchmark uses 22 vertices and three colors. Each edge-count tier has 1,000 training, 100 validation, and 100 test graphs. Easy has 38–41 edges, Medium has 42–45, and Hard has 46–49. These tiers measure graph density. The generator uses seed 42 by default.

| Encoding | ASP formulation |
| --- | --- |
| `neutral` | Each vertex chooses a color locally. Odd-loop rules with `bad` rule out adjacent vertices that share a color. |
| `ordered-anchored` | Two adjacent vertices are assigned different colors as facts to break color symmetry. Other vertices choose based on earlier neighbors, and additional conflict rules enforce the edges outside those local dependencies. |

The [graph-coloring entry point](./scripts/graph_coloring/main.sh) uses the generated splits for training, accuracy by test difficulty, accuracy by iteration, the Random and RDProp baselines, and a comparison CSV and plot. Use a separate output directory for each encoding. The archived runs limited Clingo to 16 stable-model targets per training and validation program.

```bash
python scripts/graph_coloring/generate_graph.py \
  --encoding neutral --out benchmarks/graph_coloring_neutral
python scripts/graph_coloring/generate_graph.py \
  --encoding ordered-anchored --out benchmarks/graph_coloring_ordered_anchored

bash scripts/graph_coloring/main.sh all --device cuda:0 \
  --benchmark-root benchmarks/graph_coloring_neutral \
  --log-root runs/graph_coloring/neutral -- --max-stable-models 16
bash scripts/graph_coloring/main.sh all --device cuda:0 \
  --benchmark-root benchmarks/graph_coloring_ordered_anchored \
  --log-root runs/graph_coloring/ordered_anchored -- --max-stable-models 16
```

Graph coloring also added parsing for body literals whose predicate arguments contain commas, a configurable Clingo enumeration limit via `--max-stable-models`, and faster stable-model supervision. The loss scores a program’s targets in batches before backpropagating through the closest targets. Training and validation use packed binary target sets for exact-match checks. These changes also apply when training on 3-LP.

## Experimental branches

### `experimental-gnn`

- Adds a graph decision controller that exchanges degree-scaled messages from atoms to rules and back. Positive body literals, negative body literals, and rule heads use distinct relations. Each logical channel shares the controller parameters and maintains its own state for each atom. The controller reads the current truth, falsity, and undecidedness values at each decision step.
- Adds `--decision-controller gnn|rnn` to the Random ASP training wrapper and the Python ASP and NeSy entry points. `gnn` is the training default. Evaluation restores the recorded controller and uses the original GRU for checkpoints that predate the controller option.
### `experimental-gnn_rnn`

- Adds `gnn-rnn`, which feeds the graph embedding and previous state of each atom and logical channel into a `GRUCell` at every decision step. The three controllers share the same fuzzy propagation.
- Accepts `--controller` and `--decision-controller` for `rnn`, `gnn`, and `gnn-rnn`, with `gnn` as the default. New run configurations store `controller`.
- Adds [`run_fuzzy_asp.py`][fuzzy-runner] to train from archived configurations, evaluate all three test tiers, and produce per-benchmark comparison CSVs and plots. It defaults to GNN and GNN-RNN with Easy and Medium training across all three benchmarks, and it can run the original RNN on request.

### `experimental-gnn_loss` and `experimental-rnn_loss`

The original objective compares the program’s confidence-selected output channel with the closest Clingo stable model. The channel-loss variants score every final logical channel against the available stable targets and supervise the best channel and target pair per program. `return_channels=True` exposes all differentiable final channels alongside the usual prediction and is mutually exclusive with iterate tracing and debug output. Accuracy uses the confidence-selected prediction, so the metric reflects which channel the model can select at inference time.

- **`experimental-gnn_loss`** builds on `experimental-gnn` and activates channel loss for the GNN when `--logical-dimension` exceeds one. A single channel or the optional RNN uses the original objective.
- **`experimental-rnn_loss`** applies the best-channel objective to the original GRU when `--logical-dimension` exceeds one. A single channel uses the original objective.

### Running the controller variants

The commands below select `gnn-rnn` on `experimental-gnn_rnn`.

```bash
bash scripts/random_asp/main.sh train --family 3lp --difficulty easy \
  --device cuda:0 --controller gnn-rnn
bash scripts/graph_coloring/main.sh train --difficulty easy --device cuda:0 \
  --benchmark-root benchmarks/graph_coloring_ordered_anchored \
  --log-root runs/graph_coloring/gnn-rnn \
  -- --controller gnn-rnn --max-stable-models 16
```

On `experimental-gnn` and `experimental-gnn_loss`, use `--decision-controller gnn`. On `experimental-rnn_loss`, use the original RNN training commands with multiple logical channels. The wrappers default to 32 channels.

Copy the `results` configurations and comparison files into their original `runs/` paths in the experiment checkout before using the matrix runner. The runner resolves training and validation paths under `--benchmark-root` using the archived configuration. Neutral training and validation use `graph_coloring_neutral_easy` and `graph_coloring_neutral_medium`. Neutral tests are read from `neutral/test/<tier>`, ordered-anchored tests from `graph_coloring_ordered_anchored/test/<tier>`, and 3-LP tests from `3lp/test_<tier>`. The command below validates the 3-LP Easy training setup.

```bash
python src/experiment_utils/run_fuzzy_asp.py --controller gnn-rnn \
  --benchmark 3lp --difficulty easy --device cuda:0 --dry-run
```

## Replicated results and experimental runs

The [`results` branch][results] archives the original RNN checkpoints and analysis for 3-LP and both graph encodings. Each benchmark has Easy- and Medium-trained checkpoints, with tests on all three tiers. The archive includes run configurations, training metrics, input programs, plots, per-instance `eval.json` outcomes and reports, and a small four-instance graph-coloring pilot evaluated with the Medium-trained 3-LP checkpoint. The Random and RDProp scores for 3-LP are in the [comparison CSV][3lp-csv] and [plot][3lp-plot]. Graph-coloring baseline summaries and per-instance outcomes are under the [neutral baseline directory][neutral-baselines] and the [ordered-anchored baseline directory][ordered-baselines].

| Run archive | Contents |
| --- | --- |
| [`results` → `runs/random_asp/3lp`][results-3lp] and [`runs/graph_coloring`][results-graph] | Original RNN replication runs and baseline comparisons |
| [`experimental-gnn` → `runs/gnn_20261201_162138`][gnn-runs] | GNN with the original objective |
| [`experimental-gnn_rnn` → `runs/gnn-rnn_20261202_102004`][gnn-rnn-runs] | GNN followed by a GRU with the original objective |
| [`experimental-gnn_loss` → `runs/gnn_channel_loss_20261203_093250`][gnn-loss-runs] | GNN with best-channel supervision |
| [`experimental-rnn_loss` → `runs/rnn_channel_loss_20261204_215238`][rnn-loss-runs] | Original GRU with best-channel supervision |

The archived models used seed 7, 1,000 epochs, a batch size of 64, 10 training iterations, 32 hidden features and 32 logical channels, a learning rate of `0.001`, the Gödel t-norm, and binary cross-entropy. The benchmark analyses use a 0.5 prediction threshold and a budget of 50 test iterations. Each number below is the percentage of 100 test programs for which the method found a stable model. Each cell lists percentages in **Easy / Medium / Hard test order**.

[results]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/results
[results-3lp]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/results/runs/random_asp/3lp
[results-graph]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/results/runs/graph_coloring
[3lp-csv]: https://github.com/Ronnie2603/NDProp---Project-Nesy/blob/results/runs/random_asp/3lp/random_asp_3lp_method_comparison.csv
[3lp-plot]: https://github.com/Ronnie2603/NDProp---Project-Nesy/blob/results/runs/random_asp/3lp/random_asp_3lp_method_comparison.png
[neutral-baselines]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/results/runs/graph_coloring/neutral/baselines
[ordered-baselines]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/results/runs/graph_coloring/ordered_anchored/baselines
[fuzzy-runner]: https://github.com/Ronnie2603/NDProp---Project-Nesy/blob/experimental-gnn_rnn/src/experiment_utils/run_fuzzy_asp.py
[gnn-runs]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/experimental-gnn/runs/gnn_20261201_162138
[gnn-rnn-runs]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/experimental-gnn_rnn/runs/gnn-rnn_20261202_102004
[gnn-loss-runs]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/experimental-gnn_loss/runs/gnn_channel_loss_20261203_093250
[rnn-loss-runs]: https://github.com/Ronnie2603/NDProp---Project-Nesy/tree/experimental-rnn_loss/runs/rnn_channel_loss_20261204_215238
