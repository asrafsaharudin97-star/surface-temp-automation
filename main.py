import tkinter as tk
from ui.dashboard import SurfaceTempDashboardApp


def main() -> None:
    root = tk.Tk()
    app = SurfaceTempDashboardApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
