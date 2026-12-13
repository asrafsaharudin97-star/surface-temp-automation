import tkinter as tk
from tkinter import ttk
from typing import Optional


def block_mousewheel(widget: tk.Widget) -> None:
    """Prevents accidental mouse-wheel changes on comboboxes/spinboxes."""
    widget.bind("<MouseWheel>", lambda e: "break")
    widget.bind("<Button-4>", lambda e: "break")
    widget.bind("<Button-5>", lambda e: "break")


class SafeCombobox(ttk.Combobox):
    """Readonly ttk.Combobox with mouse-wheel scrolling disabled."""

    def __init__(self, master=None, **kwargs):
        kwargs.setdefault("state", "readonly")
        super().__init__(master, **kwargs)
        block_mousewheel(self)


class ToolTip:
    """Lightweight hover tooltip that cleans up on leave, click, or destroy."""

    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 350):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._after_id = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self) -> None:
        if self._tip is not None or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        tk.Label(
            tip,
            text=self.text,
            bg="#1E293B",
            fg="#F8FAFC",
            font=("Segoe UI", 8),
            padx=6,
            pady=3,
            relief="solid",
            borderwidth=1,
        ).pack()
        self._tip = tip

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None
