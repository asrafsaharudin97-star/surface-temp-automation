import tkinter as tk
from tkinter import ttk
from typing import Iterable, Optional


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

    _active: Optional["ToolTip"] = None

    def __init__(
        self,
        widget: tk.Widget,
        text: str,
        delay_ms: int = 350,
        extra_widgets: Optional[Iterable[tk.Widget]] = None,
    ):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._after_id = None
        self._tip: Optional[tk.Toplevel] = None
        self._bound_widgets = [widget]
        if extra_widgets:
            self._bound_widgets.extend(extra_widgets)
        for bound_widget in self._bound_widgets:
            self.bind_widget(bound_widget)

    def bind_widget(self, widget: tk.Widget) -> None:
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")
        if widget not in self._bound_widgets:
            self._bound_widgets.append(widget)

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
        if ToolTip._active is not None and ToolTip._active is not self:
            ToolTip._active._hide()
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(
            tip,
            text=self.text,
            bg="#1E293B",
            fg="#F8FAFC",
            font=("Segoe UI", 8),
            wraplength=280,
            justify="left",
            padx=6,
            pady=3,
            relief="solid",
            borderwidth=1,
        ).pack()
        tip.update_idletasks()

        tip_w = tip.winfo_reqwidth()
        tip_h = tip.winfo_reqheight()
        screen_w = tip.winfo_screenwidth()
        screen_h = tip.winfo_screenheight()
        widget_x = self.widget.winfo_rootx()
        widget_y = self.widget.winfo_rooty()
        widget_h = self.widget.winfo_height()

        x = widget_x + 12
        y = widget_y + widget_h + 4
        if y + tip_h > screen_h - 45:
            y = widget_y - tip_h - 6
        x = min(x, max(8, screen_w - tip_w - 12))
        x = max(8, x)
        tip.wm_geometry(f"+{x}+{y}")
        self._tip = tip
        ToolTip._active = self

    def _hide(self, _event=None) -> None:
        if _event is not None:
            x = getattr(_event, "x_root", None)
            y = getattr(_event, "y_root", None)
            if x is not None and y is not None:
                for bound_widget in self._bound_widgets:
                    try:
                        if not bound_widget.winfo_exists():
                            continue
                        left = bound_widget.winfo_rootx()
                        top = bound_widget.winfo_rooty()
                        if (
                            left <= x < left + bound_widget.winfo_width()
                            and top <= y < top + bound_widget.winfo_height()
                        ):
                            return
                    except Exception:
                        continue
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None
        if ToolTip._active is self:
            ToolTip._active = None
