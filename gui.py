#!/usr/bin/env python3
"""
Portable visual trainer GUI — fully dynamic, no hardcoded params.

All bot parameters are defined in the GUI and saved to config.json.
Works with any bot on any machine.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR / "config.json"


class TrainerGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Bot Trainer")
        self.root.geometry("1250x920")
        self.root.minsize(1050, 750)

        self.process = None
        self.log_thread = None
        self.status_polling = False

        self.opponents = []   # [{path, weight}]
        self.bot_params = []  # [{name, kind, lo, hi, default, enabled}]

        self._build_ui()
        self._load_config()
        self._start_status_poll()

    # ═══════════════════════════════════════════════
    # UI
    # ═══════════════════════════════════════════════
    def _build_ui(self):
        style = ttk.Style()
        style.configure("H.TLabel", font=("", 11, "bold"))
        style.configure("S.TLabel", font=("", 9, "bold"))
        style.configure("Run.TButton", font=("", 11, "bold"))

        main = ttk.PanedWindow(self.root, orient=tk.VERTICAL)
        main.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # ── TOP: 3-column config ──
        top = ttk.Frame(main)
        main.add(top, weight=3)
        top.columnconfigure(0, weight=2)
        top.columnconfigure(1, weight=1)
        top.columnconfigure(2, weight=2)
        top.rowconfigure(0, weight=1)

        self._build_paths_and_opponents(top)
        self._build_ga_settings(top)
        self._build_params_panel(top)

        # ── MIDDLE: Controls ──
        ctrl = ttk.Frame(main)
        main.add(ctrl, weight=0)
        self._build_controls(ctrl)

        # ── BOTTOM: Log ──
        log_frame = ttk.LabelFrame(main, text="Training Log", padding=4)
        main.add(log_frame, weight=2)
        self._build_log(log_frame)

    def _build_paths_and_opponents(self, parent):
        f = ttk.LabelFrame(parent, text="Bot & Opponents", padding=8)
        f.grid(row=0, column=0, sticky="nsew", padx=(0, 3))

        # Workspace
        ttk.Label(f, text="Workspace:", style="H.TLabel").pack(anchor="w")
        wf = ttk.Frame(f); wf.pack(fill=tk.X, pady=(2, 6))
        self.workspace_var = tk.StringVar()
        ttk.Entry(wf, textvariable=self.workspace_var, width=35).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(wf, text="...", width=3, command=lambda: self._browse_dir(self.workspace_var)).pack(side=tk.LEFT, padx=2)

        # Bot source
        ttk.Label(f, text="Bot source (relative to workspace):", style="H.TLabel").pack(anchor="w")
        bf = ttk.Frame(f); bf.pack(fill=tk.X, pady=(2, 6))
        self.bot_src_var = tk.StringVar()
        ttk.Entry(bf, textvariable=self.bot_src_var, width=35).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(bf, text="...", width=3, command=self._browse_bot).pack(side=tk.LEFT, padx=2)

        # Referee source
        ttk.Label(f, text="Referee source:", style="H.TLabel").pack(anchor="w")
        rf = ttk.Frame(f); rf.pack(fill=tk.X, pady=(2, 6))
        self.ref_src_var = tk.StringVar(value="src/referee.cpp")
        ttk.Entry(rf, textvariable=self.ref_src_var, width=35).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(rf, text="...", width=3, command=self._browse_ref).pack(side=tk.LEFT, padx=2)

        # Self-play
        self.selfplay_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Self-play only", variable=self.selfplay_var,
                        command=self._toggle_selfplay).pack(anchor="w", pady=(0, 4))

        # Opponents
        ttk.Label(f, text="Opponents:", style="H.TLabel").pack(anchor="w")
        self.opp_frame = ttk.Frame(f)
        self.opp_frame.pack(fill=tk.BOTH, expand=True, pady=(2, 4))

        olst = ttk.Frame(self.opp_frame)
        olst.pack(fill=tk.BOTH, expand=True)
        self.opp_tree = ttk.Treeview(olst, columns=("path", "weight"), show="headings", height=4)
        self.opp_tree.heading("path", text="Source File")
        self.opp_tree.heading("weight", text="Weight")
        self.opp_tree.column("path", width=220)
        self.opp_tree.column("weight", width=55, anchor="center")
        osb = ttk.Scrollbar(olst, orient=tk.VERTICAL, command=self.opp_tree.yview)
        self.opp_tree.configure(yscrollcommand=osb.set)
        self.opp_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        osb.pack(side=tk.RIGHT, fill=tk.Y)

        ob = ttk.Frame(self.opp_frame)
        ob.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(ob, text="Add", command=self._add_opponent).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(ob, text="Remove", command=self._remove_opponent).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(ob, text="Weight", command=self._edit_weight).pack(side=tk.LEFT)

    def _build_ga_settings(self, parent):
        f = ttk.LabelFrame(parent, text="Training Settings", padding=8)
        f.grid(row=0, column=1, sticky="nsew", padx=3)

        self.ga_vars = {}
        defs = [
            ("Mode", None, None),
            ("mode", "combo", {"values": ["Master (cycles)", "Single Run"], "default": "Master (cycles)"}),
            ("GA", None, None),
            ("population", "int", {"default": 12, "min": 2, "max": 100}),
            ("elite", "int", {"default": 3, "min": 1, "max": 50}),
            ("seeds_per_eval", "int", {"default": 30, "min": 5, "max": 200}),
            ("verify_seeds", "int", {"default": 40, "min": 10, "max": 200}),
            ("verify_rounds", "int", {"default": 2, "min": 1, "max": 10}),
            ("Targets", None, None),
            ("target_winrate", "float", {"default": 0.75, "min": 0.5, "max": 1.0}),
            ("min_wr_per_opponent", "float", {"default": 0.0, "min": 0.0, "max": 1.0}),
            ("Cycles", None, None),
            ("target_cycles", "int", {"default": 10, "min": 1, "max": 100}),
            ("max_generations", "int", {"default": 20, "min": 0, "max": 500}),
            ("System", None, None),
            ("workers", "int", {"default": max(1, (os.cpu_count() or 4) - 2), "min": 1, "max": os.cpu_count() or 8}),
            ("", None, None),
            ("no_resume", "bool", {"default": False, "label": "No Resume"}),
        ]

        canvas = tk.Canvas(f, highlightthickness=0)
        sb = ttk.Scrollbar(f, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        row = 0
        for name, kind, opts in defs:
            if kind is None:
                ttk.Label(inner, text=name, style="H.TLabel").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=(6 if row > 0 else 0, 2))
                row += 1; continue
            label = opts.get("label", name.replace("_", " ").title())
            ttk.Label(inner, text=label + ":").grid(row=row, column=0, sticky="w", padx=(0, 6), pady=1)
            if kind == "int":
                var = tk.IntVar(value=opts["default"])
                ttk.Spinbox(inner, from_=opts["min"], to=opts["max"], textvariable=var, width=8).grid(row=row, column=1, sticky="w")
            elif kind == "float":
                var = tk.DoubleVar(value=opts["default"])
                ttk.Spinbox(inner, from_=opts["min"], to=opts["max"], increment=0.05, textvariable=var, width=8).grid(row=row, column=1, sticky="w")
            elif kind == "bool":
                var = tk.BooleanVar(value=opts["default"])
                ttk.Checkbutton(inner, variable=var).grid(row=row, column=1, sticky="w")
            elif kind == "combo":
                var = tk.StringVar(value=opts["default"])
                ttk.Combobox(inner, textvariable=var, values=opts["values"], state="readonly", width=16).grid(row=row, column=1, sticky="w")
            self.ga_vars[name] = var
            row += 1

    def _build_params_panel(self, parent):
        f = ttk.LabelFrame(parent, text="Bot Parameters (add/remove freely)", padding=8)
        f.grid(row=0, column=2, sticky="nsew", padx=(3, 0))

        # Treeview for params
        cols = ("enabled", "name", "kind", "min", "max", "default")
        self.param_tree = ttk.Treeview(f, columns=cols, show="headings", height=10)
        self.param_tree.heading("enabled", text="Tune")
        self.param_tree.heading("name", text="Name")
        self.param_tree.heading("kind", text="Type")
        self.param_tree.heading("min", text="Min")
        self.param_tree.heading("max", text="Max")
        self.param_tree.heading("default", text="Default/Fixed")
        self.param_tree.column("enabled", width=40, anchor="center")
        self.param_tree.column("name", width=160)
        self.param_tree.column("kind", width=45, anchor="center")
        self.param_tree.column("min", width=70, anchor="center")
        self.param_tree.column("max", width=70, anchor="center")
        self.param_tree.column("default", width=80, anchor="center")
        psb = ttk.Scrollbar(f, orient=tk.VERTICAL, command=self.param_tree.yview)
        self.param_tree.configure(yscrollcommand=psb.set)
        self.param_tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        psb.pack(side=tk.RIGHT, fill=tk.Y)

        # Double-click to edit
        self.param_tree.bind("<Double-1>", self._edit_param)

        # Buttons
        pb = ttk.Frame(f)
        pb.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(pb, text="Add Param", command=self._add_param).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(pb, text="Edit", command=lambda: self._edit_param(None)).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(pb, text="Remove", command=self._remove_param).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(pb, text="Toggle Tune", command=self._toggle_param).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Separator(pb, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=4)
        ttk.Button(pb, text="Save Config", command=self._save_config).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(pb, text="Load Config", command=self._load_config_dialog).pack(side=tk.LEFT)

    def _build_controls(self, parent):
        f = ttk.Frame(parent)
        f.pack(fill=tk.X, pady=4)

        self.start_btn = ttk.Button(f, text="START TRAINING", style="Run.TButton", command=self._start_training)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.stop_btn = ttk.Button(f, text="STOP", command=self._stop_training, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 16))

        self.status_lbl = ttk.Label(f, text="Idle")
        self.status_lbl.pack(side=tk.LEFT, padx=(8, 16))
        self.cycle_lbl = ttk.Label(f, text="")
        self.cycle_lbl.pack(side=tk.LEFT, padx=(0, 16))
        self.best_lbl = ttk.Label(f, text="")
        self.best_lbl.pack(side=tk.LEFT)

    def _build_log(self, parent):
        self.log_text = scrolledtext.ScrolledText(parent, wrap=tk.WORD, font=("Courier", 9),
                                                   bg="#1e1e1e", fg="#d4d4d4", state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.tag_configure("ok", foreground="#4ec954")
        self.log_text.tag_configure("err", foreground="#f44747")
        self.log_text.tag_configure("info", foreground="#569cd6")
        self.log_text.tag_configure("warn", foreground="#dcdcaa")

        bf = ttk.Frame(parent)
        bf.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(bf, text="Clear", command=self._clear_log).pack(side=tk.LEFT)
        ttk.Button(bf, text="Best Params", command=self._show_best).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bf, text="Compile Cmd", command=self._show_compile).pack(side=tk.LEFT, padx=(8, 0))

    # ═══════════════════════════════════════════════
    # PARAM MANAGEMENT (dynamic add/remove/edit)
    # ═══════════════════════════════════════════════
    def _refresh_param_tree(self):
        for item in self.param_tree.get_children():
            self.param_tree.delete(item)
        for p in self.bot_params:
            en = "Y" if p.get("enabled", True) else "N"
            self.param_tree.insert("", tk.END, values=(
                en, p["name"], p.get("kind", "float"),
                p["lo"], p["hi"], p["default"]))

    def _add_param(self):
        result = self._param_dialog("Add Parameter", {
            "name": "", "kind": "float", "lo": 0.0, "hi": 100.0, "default": 50.0, "enabled": True
        })
        if result:
            # Check duplicate
            for p in self.bot_params:
                if p["name"] == result["name"]:
                    messagebox.showwarning("Duplicate", f"{result['name']} already exists.")
                    return
            self.bot_params.append(result)
            self._refresh_param_tree()

    def _edit_param(self, event):
        sel = self.param_tree.selection()
        if not sel:
            return
        idx = self.param_tree.index(sel[0])
        result = self._param_dialog("Edit Parameter", self.bot_params[idx])
        if result:
            self.bot_params[idx] = result
            self._refresh_param_tree()

    def _remove_param(self):
        sel = self.param_tree.selection()
        if not sel:
            return
        idx = self.param_tree.index(sel[0])
        name = self.bot_params[idx]["name"]
        if messagebox.askyesno("Remove", f"Remove parameter '{name}'?"):
            del self.bot_params[idx]
            self._refresh_param_tree()

    def _toggle_param(self):
        sel = self.param_tree.selection()
        if not sel:
            return
        idx = self.param_tree.index(sel[0])
        self.bot_params[idx]["enabled"] = not self.bot_params[idx].get("enabled", True)
        self._refresh_param_tree()

    def _param_dialog(self, title: str, initial: dict) -> dict | None:
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.geometry("380x280")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        fields = {}
        row = 0
        for label, key, default in [
            ("Name (C++ define):", "name", initial.get("name", "")),
            ("Type:", "kind", initial.get("kind", "float")),
            ("Min:", "lo", initial.get("lo", 0)),
            ("Max:", "hi", initial.get("hi", 100)),
            ("Default / Fixed:", "default", initial.get("default", 50)),
        ]:
            ttk.Label(dlg, text=label).grid(row=row, column=0, sticky="w", padx=12, pady=4)
            if key == "kind":
                var = tk.StringVar(value=default)
                ttk.Combobox(dlg, textvariable=var, values=["int", "float"],
                             state="readonly", width=12).grid(row=row, column=1, sticky="w", padx=8)
            elif key == "name":
                var = tk.StringVar(value=default)
                ttk.Entry(dlg, textvariable=var, width=22).grid(row=row, column=1, sticky="w", padx=8)
            else:
                var = tk.DoubleVar(value=float(default))
                ttk.Entry(dlg, textvariable=var, width=14).grid(row=row, column=1, sticky="w", padx=8)
            fields[key] = var
            row += 1

        en_var = tk.BooleanVar(value=initial.get("enabled", True))
        ttk.Checkbutton(dlg, text="Enable tuning (uncheck to freeze at default)", variable=en_var).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=12, pady=8)

        result = [None]

        def ok():
            name = fields["name"].get().strip()
            if not name:
                messagebox.showwarning("Error", "Name cannot be empty.")
                return
            kind = fields["kind"].get()
            try:
                lo = float(fields["lo"].get())
                hi = float(fields["hi"].get())
                default = float(fields["default"].get())
            except (tk.TclError, ValueError):
                messagebox.showwarning("Error", "Min/Max/Default must be numbers.")
                return
            if kind == "int":
                lo, hi, default = int(round(lo)), int(round(hi)), int(round(default))
            result[0] = {"name": name, "kind": kind, "lo": lo, "hi": hi,
                         "default": default, "enabled": en_var.get()}
            dlg.destroy()

        bf = ttk.Frame(dlg)
        bf.grid(row=row + 1, column=0, columnspan=2, pady=8)
        ttk.Button(bf, text="OK", command=ok).pack(side=tk.LEFT, padx=8)
        ttk.Button(bf, text="Cancel", command=dlg.destroy).pack(side=tk.LEFT)

        dlg.wait_window()
        return result[0]

    # ═══════════════════════════════════════════════
    # OPPONENT MANAGEMENT
    # ═══════════════════════════════════════════════
    def _refresh_opp_tree(self):
        for item in self.opp_tree.get_children():
            self.opp_tree.delete(item)
        for opp in self.opponents:
            self.opp_tree.insert("", tk.END, values=(opp["path"], opp["weight"]))

    def _add_opponent(self):
        ws = self.workspace_var.get().strip()
        init_dir = ws if ws and Path(ws).is_dir() else str(Path.home())
        path = filedialog.askopenfilename(title="Select opponent source", initialdir=init_dir,
                                          filetypes=[("C++ source", "*.cpp"), ("All", "*.*")])
        if not path:
            return
        try:
            rel = str(Path(path).relative_to(self.workspace_var.get()))
        except ValueError:
            rel = path
        for opp in self.opponents:
            if opp["path"] == rel:
                messagebox.showinfo("Duplicate", f"{rel} already in list.")
                return
        weight = self._ask_float("Opponent Weight", "Weight:", 1.0)
        if weight is None:
            return
        self.opponents.append({"path": rel, "weight": weight})
        self._refresh_opp_tree()

    def _remove_opponent(self):
        sel = self.opp_tree.selection()
        if not sel: return
        del self.opponents[self.opp_tree.index(sel[0])]
        self._refresh_opp_tree()

    def _edit_weight(self):
        sel = self.opp_tree.selection()
        if not sel: return
        idx = self.opp_tree.index(sel[0])
        w = self._ask_float("Weight", "Weight:", self.opponents[idx]["weight"])
        if w is not None:
            self.opponents[idx]["weight"] = w
            self._refresh_opp_tree()

    def _ask_float(self, title, label, default) -> float | None:
        dlg = tk.Toplevel(self.root)
        dlg.title(title); dlg.geometry("240x90"); dlg.resizable(False, False)
        dlg.transient(self.root); dlg.grab_set()
        ttk.Label(dlg, text=label).pack(pady=(10, 2))
        var = tk.DoubleVar(value=default)
        ttk.Spinbox(dlg, from_=0.1, to=10.0, increment=0.5, textvariable=var, width=8).pack()
        result = [None]
        def ok(): result[0] = var.get(); dlg.destroy()
        ttk.Button(dlg, text="OK", command=ok).pack(pady=6)
        dlg.wait_window()
        return result[0]

    def _toggle_selfplay(self):
        if self.selfplay_var.get():
            self.opp_frame.pack_forget()
        else:
            self.opp_frame.pack(fill=tk.BOTH, expand=True, pady=(2, 4))

    def _browse_dir(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or str(Path.home()))
        if d: var.set(d)

    def _browse_bot(self):
        ws = self.workspace_var.get().strip()
        p = filedialog.askopenfilename(initialdir=ws or str(Path.home()),
                                       filetypes=[("C++", "*.cpp"), ("All", "*.*")])
        if p:
            try: p = str(Path(p).relative_to(ws))
            except ValueError: pass
            self.bot_src_var.set(p)

    def _browse_ref(self):
        ws = self.workspace_var.get().strip()
        p = filedialog.askopenfilename(initialdir=ws or str(Path.home()),
                                       filetypes=[("C++", "*.cpp"), ("All", "*.*")])
        if p:
            try: p = str(Path(p).relative_to(ws))
            except ValueError: pass
            self.ref_src_var.set(p)

    # ═══════════════════════════════════════════════
    # CONFIG SAVE / LOAD
    # ═══════════════════════════════════════════════
    def _build_config(self) -> dict:
        return {
            "workspace": self.workspace_var.get().strip(),
            "bot_source": self.bot_src_var.get().strip(),
            "referee_source": self.ref_src_var.get().strip(),
            "opponents": list(self.opponents),
            "params": list(self.bot_params),
            "artifacts_dir": "trainer_artifacts",
            "ga": {
                "population": self.ga_vars["population"].get(),
                "elite": self.ga_vars["elite"].get(),
                "seeds_per_eval": self.ga_vars["seeds_per_eval"].get(),
                "verify_seeds": self.ga_vars["verify_seeds"].get(),
                "verify_rounds": self.ga_vars["verify_rounds"].get(),
                "target_winrate": self.ga_vars["target_winrate"].get(),
                "min_wr_per_opponent": self.ga_vars["min_wr_per_opponent"].get(),
                "target_cycles": self.ga_vars["target_cycles"].get(),
                "max_generations": self.ga_vars["max_generations"].get(),
                "workers": self.ga_vars["workers"].get(),
            },
        }

    def _apply_config(self, cfg: dict):
        self.workspace_var.set(cfg.get("workspace", ""))
        self.bot_src_var.set(cfg.get("bot_source", ""))
        self.ref_src_var.set(cfg.get("referee_source", "src/referee.cpp"))

        self.opponents = cfg.get("opponents", [])
        self._refresh_opp_tree()

        self.bot_params = cfg.get("params", [])
        self._refresh_param_tree()

        ga = cfg.get("ga", {})
        for key, var in self.ga_vars.items():
            if key in ga:
                try: var.set(ga[key])
                except Exception: pass

    def _save_config(self):
        cfg = self._build_config()
        path = filedialog.asksaveasfilename(
            title="Save Config", initialdir=str(SCRIPT_DIR), initialfile="config.json",
            filetypes=[("JSON", "*.json"), ("All", "*.*")])
        if not path:
            return
        Path(path).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        self._log(f"Config saved to {path}\n", "ok")

    def _load_config_dialog(self):
        path = filedialog.askopenfilename(
            title="Load Config", initialdir=str(SCRIPT_DIR),
            filetypes=[("JSON", "*.json"), ("All", "*.*")])
        if path and Path(path).exists():
            cfg = json.loads(Path(path).read_text(encoding="utf-8"))
            self._apply_config(cfg)
            self._log(f"Config loaded from {path}\n", "info")

    def _load_config(self):
        """Auto-load config.json next to this script if it exists."""
        if DEFAULT_CONFIG.exists():
            try:
                cfg = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
                self._apply_config(cfg)
            except Exception:
                pass

    # ═══════════════════════════════════════════════
    # TRAINING
    # ═══════════════════════════════════════════════
    def _build_command(self) -> list[str]:
        cfg = self._build_config()
        ws = cfg["workspace"]
        if not ws or not Path(ws).is_dir():
            raise ValueError(f"Workspace not found: {ws}")
        bot = Path(ws) / cfg["bot_source"]
        if not bot.exists():
            raise ValueError(f"Bot source not found: {bot}")
        ref = Path(ws) / cfg["referee_source"]
        if not ref.exists():
            raise ValueError(f"Referee not found: {ref}")
        if not cfg["params"]:
            raise ValueError("No bot parameters defined. Add at least one.")
        if not any(p.get("enabled", True) for p in cfg["params"]):
            raise ValueError("No parameters enabled for tuning.")

        # Handle self-play
        if self.selfplay_var.get():
            cfg["opponents"] = [{"path": cfg["bot_source"], "weight": 1.0}]
        elif not cfg["opponents"]:
            raise ValueError("No opponents. Add opponents or enable self-play.")

        # Save working config
        artifacts = Path(ws) / cfg.get("artifacts_dir", "trainer_artifacts")
        artifacts.mkdir(parents=True, exist_ok=True)
        config_path = artifacts / "active_config.json"
        config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

        mode = self.ga_vars["mode"].get()
        if "Master" in mode:
            script = SCRIPT_DIR / "master.py"
            cmd = [sys.executable, str(script), "--config", str(config_path)]
            if self.ga_vars["no_resume"].get():
                cmd.append("--no-resume")
        else:
            script = SCRIPT_DIR / "tuner.py"
            max_gen = cfg["ga"].get("max_generations", 0)
            cmd = [sys.executable, str(script), "--config", str(config_path)]
            if max_gen > 0:
                cmd += ["--max-generations", str(max_gen)]

        return cmd

    def _start_training(self):
        try:
            cmd = self._build_command()
        except ValueError as e:
            messagebox.showerror("Config Error", str(e))
            return

        tuned = [p["name"] for p in self.bot_params if p.get("enabled", True)]
        frozen = [p["name"] for p in self.bot_params if not p.get("enabled", True)]
        self._log(f"Tuning: {tuned}\n", "info")
        if frozen:
            self._log(f"Frozen: {frozen}\n", "warn")
        self._log(f"Command: {' '.join(cmd)}\n", "info")

        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.status_lbl.config(text="Running")

        ws = self.workspace_var.get().strip()
        try:
            self.process = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, cwd=ws, preexec_fn=os.setsid)
        except Exception as e:
            self._log(f"Failed: {e}\n", "err")
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.status_lbl.config(text="Error")
            return

        self.log_thread = threading.Thread(target=self._read_output, daemon=True)
        self.log_thread.start()

    def _stop_training(self):
        if self.process and self.process.poll() is None:
            self._log("\nStopping...\n", "warn")
            try: os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)
            except ProcessLookupError: pass
            threading.Thread(target=self._force_kill, daemon=True).start()

    def _force_kill(self):
        time.sleep(3)
        if self.process and self.process.poll() is None:
            try: os.killpg(os.getpgid(self.process.pid), signal.SIGKILL)
            except ProcessLookupError: pass

    def _read_output(self):
        proc = self.process
        try:
            for line in proc.stdout:
                tag = None
                ll = line.lower()
                if "[success]" in ll or "passed" in ll: tag = "ok"
                elif "error" in ll or "failed" in ll: tag = "err"
                elif "[gen " in ll or "[build]" in ll or "[config]" in ll: tag = "info"
                elif "verify" in ll or "nash" in ll: tag = "warn"
                self.root.after(0, self._log, line, tag)
        except Exception: pass
        finally:
            ret = proc.wait()
            self.root.after(0, self._done, ret)

    def _done(self, rc):
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        if rc == 0:
            self.status_lbl.config(text="Success")
            self._log("\nTraining completed!\n", "ok")
        elif rc == 2:
            self.status_lbl.config(text="Nash")
            self._log("\nNash Equilibrium reached.\n", "warn")
        elif rc and rc < 0:
            self.status_lbl.config(text="Stopped")
        else:
            self.status_lbl.config(text=f"Exit {rc}")
            self._log(f"\nExited with code {rc}\n", "err")
        self.process = None

    # ═══════════════════════════════════════════════
    # LOG
    # ═══════════════════════════════════════════════
    def _log(self, text, tag=None):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, text, tag) if tag else self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _clear_log(self):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.config(state=tk.DISABLED)

    # ═══════════════════════════════════════════════
    # STATUS POLL
    # ═══════════════════════════════════════════════
    def _start_status_poll(self):
        self.status_polling = True
        self._poll()

    def _poll(self):
        if not self.status_polling:
            return
        ws = self.workspace_var.get().strip()
        if ws:
            art = Path(ws) / "trainer_artifacts"
            sp = art / "master_status.json"
            bp = art / "best_result.json"
            try:
                if sp.exists():
                    d = json.loads(sp.read_text())
                    self.cycle_lbl.config(text=f"Cycle {d.get('current_cycle','?')}/{d.get('target_cycles','?')}  {d.get('phase','')}")
                    best = d.get("best_overall", {})
                    if best and best.get("metrics"):
                        m = best["metrics"]
                        self.best_lbl.config(text=f"Best: c{best.get('cycle','?')} WR={m.get('win_rate',0):.3f} fit={m.get('fitness',0):.0f}")
                elif bp.exists():
                    d = json.loads(bp.read_text())
                    be = d.get("best_eval", {}).get("metrics", {})
                    self.cycle_lbl.config(text=f"Gen {d.get('latest_generation','?')}")
                    self.best_lbl.config(text=f"Best: WR={be.get('win_rate',0):.3f} fit={be.get('fitness',0):.0f}")
            except Exception: pass
        self.root.after(3000, self._poll)

    # ═══════════════════════════════════════════════
    # RESULTS
    # ═══════════════════════════════════════════════
    def _show_best(self):
        ws = self.workspace_var.get().strip()
        bp = Path(ws) / "trainer_artifacts" / "best_result.json" if ws else None
        if not bp or not bp.exists():
            messagebox.showinfo("No Results", "No results yet.")
            return
        d = json.loads(bp.read_text())
        be = d.get("best_eval", {})
        params = be.get("params", {})
        metrics = be.get("metrics", {})
        t = "\n=== Best Parameters ===\n"
        for k, v in sorted(params.items()):
            t += f"  {k}: {v}\n"
        t += "\n=== Metrics ===\n"
        for k, v in sorted(metrics.items()):
            if k == "per_opponent":
                for o in v:
                    t += f"  {o.get('name','?')}: WR={o.get('win_rate',0):.3f}\n"
            elif isinstance(v, float):
                t += f"  {k}: {v:.4f}\n"
            else:
                t += f"  {k}: {v}\n"
        self._log(t + "\n", "ok")

    def _show_compile(self):
        ws = self.workspace_var.get().strip()
        bp = Path(ws) / "trainer_artifacts" / "best_result.json" if ws else None
        if not bp or not bp.exists():
            messagebox.showinfo("No Results", "No results yet.")
            return
        d = json.loads(bp.read_text())
        self._log(f"\n{d.get('best_compile_command', 'N/A')}\n\n", "info")

    # ═══════════════════════════════════════════════
    # CLEANUP
    # ═══════════════════════════════════════════════
    def destroy(self):
        self.status_polling = False
        if self.process and self.process.poll() is None:
            try: os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)
            except ProcessLookupError: pass


def main():
    root = tk.Tk()
    app = TrainerGUI(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app.destroy(), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main()
