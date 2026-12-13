import tkinter as tk
from tkinter import ttk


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
