import tkinter as tk
from tkinter import ttk, messagebox
from typing import Callable, Dict, List, Tuple
from ui.widgets import ToolTip


class ChannelConfigDialog(tk.Toplevel):
    """
    Optional Channel Configuration Dialog (v3.25+).
    Allows Tester to override Auto-Sense Ambient channel or customize UUT labels.
    """

    def __init__(
        self,
        parent: tk.Widget,
        ambient_channel: str,
        uut_channels: Dict[str, str],
        on_save: Callable[[str, Dict[str, str]], None],
        max_channels: int = 20,
    ):
        super().__init__(parent)
        self.title("Configure Datalogger TC Channels")
        self.geometry("460x440")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.on_save = on_save
        self.uut_ch_names: List[str] = [f"CH{i:02d}" for i in range(2, max_channels + 1)]
        self.amb_var = tk.StringVar(value="CH01 (Locked - Ambient)")
        self.uut_rows: List[Tuple[str, tk.BooleanVar, tk.StringVar]] = []

        self._build_ui(uut_channels)

    def _build_ui(self, uut_channels: Dict[str, str]) -> None:
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Ambient Channel:", font=("Segoe UI", 9, "bold")).pack(side="left")
        ttk.Entry(top, textvariable=self.amb_var, state="readonly", width=24).pack(side="left", padx=8)

        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=10)

        # Scrollable list of channels
        list_container = ttk.Frame(self, padding=10)
        list_container.pack(fill="both", expand=True)

        canvas = tk.Canvas(list_container, highlightthickness=0)
        sb = ttk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)

        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)

        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        ttk.Label(inner, text="Active", font=("Segoe UI", 8, "bold")).grid(row=0, column=0, padx=4, pady=2)
        ttk.Label(inner, text="Channel", font=("Segoe UI", 8, "bold")).grid(row=0, column=1, padx=6, pady=2)
        ttk.Label(inner, text="UUT Label (example: IC U1)", font=("Segoe UI", 8, "bold")).grid(
            row=0, column=2, padx=6, pady=2, sticky="w"
        )

        for idx, ch in enumerate(self.uut_ch_names, start=1):
            is_active = ch in uut_channels
            b_var = tk.BooleanVar(value=is_active)
            l_var = tk.StringVar(value=uut_channels.get(ch, f"UUT {idx}"))
            self.uut_rows.append((ch, b_var, l_var))

            ttk.Checkbutton(inner, variable=b_var).grid(row=idx, column=0, padx=4, pady=2)
            ttk.Label(inner, text=ch, width=8).grid(row=idx, column=1, padx=6, pady=2)
            ttk.Entry(inner, textvariable=l_var, width=28).grid(row=idx, column=2, padx=6, pady=2, sticky="w")

        btn_bar = ttk.Frame(self, padding=10)
        btn_bar.pack(fill="x")
        btn_cancel = ttk.Button(btn_bar, text="Cancel", command=self.destroy)
        btn_cancel.pack(side="right", padx=4)
        ToolTip(btn_cancel, "Close without saving channel changes.")
        btn_save = ttk.Button(btn_bar, text="Save Channels", command=self._save)
        btn_save.pack(side="right", padx=4)
        ToolTip(btn_save, "Validate and save active UUT channel labels.")

    def _save(self) -> None:
        amb = "CH01"
        selected: Dict[str, str] = {}
        seen_labels: Dict[str, str] = {}
        for ch, b_var, l_var in self.uut_rows:
            if b_var.get():
                label = l_var.get().strip()
                if not label:
                    messagebox.showwarning(
                        "Invalid Label",
                        f"Please enter a non-empty label for {ch}.",
                        parent=self,
                    )
                    return
                key = label.lower()
                if key in seen_labels:
                    messagebox.showwarning(
                        "Duplicate Label",
                        f"Duplicate UUT label '{label}' on {ch} (already used by {seen_labels[key]}). Please use unique labels.",
                        parent=self,
                    )
                    return
                seen_labels[key] = ch
                selected[ch] = label

        if not selected:
            messagebox.showwarning("No UUT", "Please select at least one UUT channel.", parent=self)
            return

        self.on_save(amb, selected)
        self.destroy()
