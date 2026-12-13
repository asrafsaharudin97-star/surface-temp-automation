import tkinter as tk
from tkinter import ttk, messagebox
from typing import Callable, Dict, List, Optional, Tuple
from ui.widgets import SafeCombobox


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
        self.all_ch_names: List[str] = [f"CH{i:02d}" for i in range(1, max_channels + 1)]
        self.amb_var = tk.StringVar(value=ambient_channel)
        self.uut_rows: List[Tuple[str, tk.BooleanVar, tk.StringVar]] = []

        self._build_ui(uut_channels)

    def _build_ui(self, uut_channels: Dict[str, str]) -> None:
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Ambient Channel:", font=("Segoe UI", 9, "bold")).pack(side="left")
        amb_cb = SafeCombobox(top, textvariable=self.amb_var, values=self.all_ch_names, width=10)
        amb_cb.pack(side="left", padx=8)
        ttk.Label(
            top,
            text="(Auto-Sense assigns the first active channel)",
            foreground="#555555",
            font=("Segoe UI", 8),
        ).pack(side="left")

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

        for idx, ch in enumerate(self.all_ch_names, start=1):
            is_active = ch in uut_channels
            b_var = tk.BooleanVar(value=is_active)
            l_var = tk.StringVar(value=uut_channels.get(ch, f"UUT {idx}"))
            self.uut_rows.append((ch, b_var, l_var))

            ttk.Checkbutton(inner, variable=b_var).grid(row=idx, column=0, padx=4, pady=2)
            ttk.Label(inner, text=ch, width=8).grid(row=idx, column=1, padx=6, pady=2)
            ttk.Entry(inner, textvariable=l_var, width=28).grid(row=idx, column=2, padx=6, pady=2, sticky="w")

        btn_bar = ttk.Frame(self, padding=10)
        btn_bar.pack(fill="x")
        ttk.Button(btn_bar, text="Cancel", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(btn_bar, text="Save Channels", command=self._save).pack(side="right", padx=4)

    def _save(self) -> None:
        amb = self.amb_var.get().strip()
        selected: Dict[str, str] = {}
        for ch, b_var, l_var in self.uut_rows:
            if b_var.get():
                if ch == amb:
                    messagebox.showwarning(
                        "Channel Conflict",
                        f"{ch} is already selected as the Ambient channel. Please select another channel.",
                        parent=self,
                    )
                    return
                selected[ch] = l_var.get().strip() or ch

        if not selected:
            messagebox.showwarning("No UUT", "Please select at least one UUT channel.", parent=self)
            return

        self.on_save(amb, selected)
        self.destroy()
