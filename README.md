# 🐍🐦 SnakeBird Bot Tuner & Local Referee

A complete, portable GUI tool to train and tune your C++ bot for the CodinGame Winter Challenge 2026 (SnakeBird).

This tool features a built-in Local Referee and a Graphical User Interface (GUI) to help you optimize your bot's hyperparameters without manually editing code or JSON files. It utilizes a Genetic Algorithm (GA) to automatically discover the best weight combinations through iterative self-play or by competing against a pool of specific opponents.

---

## ✨ Features

- **🖥️ User-Friendly GUI:** A visual interface to configure your workspace paths, GA settings, and bot parameters dynamically.
- **🧬 Genetic Algorithm Tuner:** Automatically evolves your bot's parameters (handling Population, Crossover, Mutation, and Elitism).
- **🔄 Iterative Self-Play (Master Mode):** Trains the bot against its own past versions. The winner of each cycle is automatically promoted to become the baseline opponent for the next cycle.
- **⚔️ Multi-Opponent Evaluation:** Train your bot against a designated list of opponent bots, with the ability to assign custom weights to each opponent.
- **🚀 Dynamic C++ Compilation:** Injects parameters directly into your C++ bot during compilation using `-D` compiler flags (eliminating the need for hardcoded parameters).
- **📊 Local Referee Included:** Comes with a fully functional C++ local referee that accurately simulates the SnakeBird game logic, complete with procedural grid generation and game rules.

---

## 🛠️ Requirements

- **Python 3.8+** (requires `tkinter` to be installed for the GUI)
- **`g++` (GCC):** Must support C++17 for compiling the referee and the bots.
- **OS:** Linux, macOS, or WSL on Windows (the tool relies on Unix process management like `os.killpg` and pipes).

---

## 🚀 How to Start

1. Clone this repository to your local machine.
2. Launch the GUI by running:

```bash
python3 run.py
```

3. In the UI, set your **Workspace** (project folder), **Bot source**, and **Referee source**.
4. Add your **Bot Parameters** in the right-hand panel.
5. Click **START TRAINING** and monitor the logs.

---

## ⚙️ How to Prepare Your C++ Bot

The tool compiles your bot for every evaluation, overriding your parameters by passing `-D` flags to `g++` (e.g., `g++ -DMY_WEIGHT=50.5 ...`).

For your bot to work seamlessly with this system, you must wrap your tuning parameters in `#ifndef` preprocessor directives. This allows the GA to override your default values during training:

```cpp
// Inside your C++ bot code:

#ifndef AGGRO_WEIGHT
#define AGGRO_WEIGHT 50.0  // Default fallback value for standard local testing
#endif

#ifndef DEFENSE_WEIGHT
#define DEFENSE_WEIGHT 20.0
#endif

#ifndef SEARCH_DEPTH
#define SEARCH_DEPTH 4
#endif

// Use these macros normally in your evaluation logic:
double score = (aggro * AGGRO_WEIGHT) + (defense * DEFENSE_WEIGHT);
```

In the GUI, you will add these exact parameter names (`AGGRO_WEIGHT`, `DEFENSE_WEIGHT`, `SEARCH_DEPTH`), define their types (`int`/`float`), and set their Min/Max ranges.

---

## 🎛️ GUI Options Explained

### 1. Bot & Opponents

| Option | Description |
|---|---|
| Workspace | The root directory of your project. |
| Bot source | The relative path to your bot's `.cpp` file (e.g., `src/main.cpp`). |
| Referee source | The relative path to the local referee (usually `src/referee.cpp`). |
| Self-play only | If checked, the bot trains exclusively against its baseline version. If unchecked, you must add specific **Opponents** (other bot source files) to evaluate against. |

### 2. Training Settings (GA)

| Option | Description |
|---|---|
| Mode | **Master (cycles):** Runs continuous GA cycles — the winner becomes the baseline for the next. **Single Run:** Executes a standard GA run for a fixed number of generations. |
| Population & Elite | The total number of bot variants per generation, and the number of top performers guaranteed to pass to the next generation without mutation. |
| Seeds / Verify Seeds | Matches played per evaluation to calculate Win Rate (WR). "Verify Seeds" is a stricter final validation step with more games to confirm a winning bot. |
| Target Winrate | The win rate threshold (e.g., `0.75` for 75%) the bot must reach to win a cycle and be saved. |
| Workers | The number of CPU cores/threads dedicated to running matches in parallel. |

### 3. Bot Parameters

This is where you define the hyperparameter search space:

| Option | Description |
|---|---|
| Name | The parameter name (must match your C++ `#define` macro). |
| Type | Select either `float` or `int`. |
| Min / Max | The boundaries within which the GA will search for optimal values. |
| Default | The baseline value used for initial evaluation. |
| Tune | If unchecked, the GA will freeze the parameter at its default value and will not mutate it. |

---

## 📂 Outputs & Artifacts

All training data and compiled binaries are saved in a `trainer_artifacts` folder created inside your workspace:

| File / Folder | Description |
|---|---|
| `best_result.json` | The exact parameter values of your best bot, its metrics, and the full `g++` command needed to compile it for production. |
| `results.jsonl` | Detailed logs of every evaluated candidate (Win Rate, Fitness score, Score differentials). |
| `bins/` | A temporary directory where compiled referee and candidate bots are stored. |
| `cycles/` | When using Master Mode, the winning configuration of every cycle is permanently archived here. |
