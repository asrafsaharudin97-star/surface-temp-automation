from typing import Iterable, Optional


UUT_COLORS = (
    "#D62728",
    "#FF7F0E",
    "#2CA02C",
    "#1F77B4",
    "#9467BD",
    "#8C564B",
)
AMBIENT_COLOR = "#7F8C8D"
AMBIENT_LINEWIDTH = 1.6
UUT_LINEWIDTH = 1.8
AMBIENT_ZORDER = 2
UUT_ZORDER = 3
SETPOINT_COLOR = "#2E86C1"
POWER_COLOR = "#555555"


def channel_number(channel: str) -> Optional[int]:
    channel = channel.upper()
    if channel.startswith("CH") and channel[2:].isdigit():
        return int(channel[2:])
    return None


def sort_channels(channels: Iterable[str]) -> list:
    channels = list(channels)
    has_ch01 = any(channel.upper() == "CH01" for channel in channels)
    uut_channels = [channel for channel in channels if channel.upper() != "CH01"]
    uut_channels.sort(
        key=lambda channel: channel_number(channel)
        if channel_number(channel) is not None
        else 999
    )
    return (["CH01"] if has_ch01 else []) + uut_channels


def apply_bottom_legend(ax, fontsize: float = 8.0, framealpha: float = 0.9) -> None:
    handles, labels = ax.get_legend_handles_labels()
    if not handles:
        return

    def legend_rank(item):
        _, label = item
        upper_label = label.upper()
        if "(AMBIENT)" in upper_label or upper_label.startswith("CH01"):
            return (0, 0, label)
        num = channel_number(label.split(" ", 1)[0])
        if num is not None:
            return (1, num, label)
        return (2, 0, label)

    ordered = sorted(zip(handles, labels), key=legend_rank)
    ax.legend(
        [handle for handle, _ in ordered],
        [label for _, label in ordered],
        loc="upper center",
        bbox_to_anchor=(0.5, -0.18),
        ncol=4,
        fontsize=fontsize,
        frameon=True,
        framealpha=framealpha,
    )
