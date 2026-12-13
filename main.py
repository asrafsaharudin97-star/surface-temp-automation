import tkinter as tk
from ui.dashboard import SurfaceTempDashboardApp as DashboardApp


def main() -> None:
    root = tk.Tk()
    app = DashboardApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
