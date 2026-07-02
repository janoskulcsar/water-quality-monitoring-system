"""
water_logger.py

Python adatnaplózó és vizualizáló alkalmazás az Arduino-alapú
vízminőség-ellenőrző rendszerhez.

A program a soros porton érkező mérési adatokat valós időben
beolvassa, eltárolja CSV-fájlba, és három paneles élő grafikonon
jeleníti meg.

"""

import re
import sys
import csv
import time
import argparse
from enum import Enum
from datetime import datetime
from pathlib import Path
from collections import deque

import serial
import serial.tools.list_ports
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation


PH_MIN = 6.5
PH_MAX = 8.5
TURBIDITY_MAX = 5.0       # NTU
CONDUCTIVITY_MAX = 500.0  # uS/cm

DEFAULT_BAUDRATE = 9600
DEFAULT_CSV_PATH = "measurements.csv"
PLOT_WINDOW_SIZE = 60     # az élő grafikon hány utolsó mérést mutat



class WaterStatus(Enum):
    """A víz állapota a határértékek alapján."""
    OK = "OK"
    WARNING = "FIGYELMEZTETES"

    def __str__(self):
        return self.value




class SerialReader:
    """A soros porton érkező adatok beolvasásáért és értelmezéséért
    felelős osztály.
    """

    # Egy tipikus sor: "pH=7.20 | Turb=2.10 NTU | EC=385.00 uS/cm"
    DATA_PATTERN = re.compile(
        r"pH\s*=\s*([\d.]+)"
        r".*?Turb\s*=\s*([\d.]+)"
        r".*?EC\s*=\s*([\d.]+)",
        re.IGNORECASE,
    )

    def __init__(self, port: str, baudrate: int = DEFAULT_BAUDRATE,
                 timeout: float = 1.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._serial = None

    def open(self) -> None:
        """Megnyitja a soros portot."""
        print(f"[SerialReader] Kapcsolódás: {self.port} @ {self.baudrate} baud")
        self._serial = serial.Serial(self.port, self.baudrate,
                                     timeout=self.timeout)
        # az Arduino reset miatt rövid várakozás
        time.sleep(2.0)
        # bemeneti puffer ürítése
        self._serial.reset_input_buffer()

    def close(self) -> None:
        """Bezárja a soros portot."""
        if self._serial and self._serial.is_open:
            self._serial.close()
            print("[SerialReader] Kapcsolat bezárva")

    def read_line(self) -> str | None:
        """Beolvas egy sort a soros portról, vagy None-t ad vissza
        időtúllépés esetén."""
        if not self._serial or not self._serial.is_open:
            return None
        try:
            raw = self._serial.readline()
            return raw.decode("utf-8", errors="ignore").strip()
        except (serial.SerialException, UnicodeDecodeError) as exc:
            print(f"[SerialReader] Hiba olvasáskor: {exc}")
            return None

    def parse(self, line: str) -> dict | None:
        """Egy beolvasott sorból kinyeri a pH, zavarosság és
        vezetőképesség értékeket. Ha a sor nem értelmezhető,
        None-t ad vissza.
        """
        if not line:
            return None
        match = self.DATA_PATTERN.search(line)
        if not match:
            return None
        try:
            return {
                "ph": float(match.group(1)),
                "turbidity": float(match.group(2)),
                "conductivity": float(match.group(3)),
            }
        except ValueError:
            return None

    @staticmethod
    def list_available_ports() -> list[str]:
        """Visszaadja az elérhető soros portok nevét."""
        return [p.device for p in serial.tools.list_ports.comports()]

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
        return False



class MeasurementStore:
    """A mérési adatok tárolásáért, CSV-mentésért és statisztikai
    elemzésért felelős osztály.
    """

    CSV_COLUMNS = ["timestamp", "ph", "turbidity_NTU",
                   "conductivity_uS_cm", "status"]

    def __init__(self, csv_path: str = DEFAULT_CSV_PATH):
        self.csv_path = Path(csv_path)
        self.df = pd.DataFrame(columns=self.CSV_COLUMNS)
        self._init_csv()

    def _init_csv(self) -> None:
        """Létrehozza a CSV-fájlt fejléccel, ha még nem létezik."""
        if not self.csv_path.exists():
            with open(self.csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(self.CSV_COLUMNS)
            print(f"[MeasurementStore] Új CSV-fájl: {self.csv_path}")
        else:
            print(f"[MeasurementStore] Hozzáfűzés a meglévő fájlhoz: "
                  f"{self.csv_path}")

    @staticmethod
    def evaluate_status(ph: float, turbidity: float,
                        conductivity: float) -> WaterStatus:
        """Eldönti a határértékek alapján, hogy a víz elfogadható-e."""
        if not (PH_MIN <= ph <= PH_MAX):
            return WaterStatus.WARNING
        if turbidity >= TURBIDITY_MAX:
            return WaterStatus.WARNING
        if conductivity >= CONDUCTIVITY_MAX:
            return WaterStatus.WARNING
        return WaterStatus.OK

    def add_measurement(self, ph: float, turbidity: float,
                        conductivity: float) -> dict:
        """Egy mérést hozzáad a DataFrame-hez és kiír a CSV-be.
        Az új rekordot vissza is adja."""
        timestamp = datetime.now().isoformat(timespec="seconds")
        status = self.evaluate_status(ph, turbidity, conductivity)
        record = {
            "timestamp": timestamp,
            "ph": ph,
            "turbidity_NTU": turbidity,
            "conductivity_uS_cm": conductivity,
            "status": str(status),
        }
        
        self.df.loc[len(self.df)] = record
        with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([record[col] for col in self.CSV_COLUMNS])
        return record

    def get_summary(self) -> dict | None:
        """Összefoglaló statisztikákat ad vissza az eddig mért
        adatokról. Üres adathalmaznál None."""
        if self.df.empty:
            return None
        numeric_df = self.df[["ph", "turbidity_NTU", "conductivity_uS_cm"]]
        summary = {
            "count": len(self.df),
            "duration_seconds": self._compute_duration(),
            "statistics": numeric_df.describe().to_dict(),
            "warnings": int((self.df["status"] !=
                             str(WaterStatus.OK)).sum()),
        }
        return summary

    def _compute_duration(self) -> float:
        """Kiszámolja a mérés időtartamát másodpercben."""
        if len(self.df) < 2:
            return 0.0
        try:
            start = pd.to_datetime(self.df["timestamp"].iloc[0])
            end = pd.to_datetime(self.df["timestamp"].iloc[-1])
            return (end - start).total_seconds()
        except (ValueError, IndexError):
            return 0.0

    def print_report(self) -> None:
        """A mérés végén kiír egy szöveges riportot a konzolra."""
        summary = self.get_summary()
        if summary is None:
            print("\n[Riport] Nem volt érvényes mérés.")
            return
        print("\n" + "=" * 60)
        print("MERESI RIPORT")
        print("=" * 60)
        print(f"Meresek szama:     {summary['count']}")
        print(f"Idotartam:         {summary['duration_seconds']:.1f} mp")
        print(f"Figyelmeztetesek:  {summary['warnings']}")
        print("\nStatisztikak:")
        stats = summary["statistics"]
        for param in ["ph", "turbidity_NTU", "conductivity_uS_cm"]:
            s = stats[param]
            print(f"  {param}:")
            print(f"    atlag = {s['mean']:.2f}, szoras = {s['std']:.2f}")
            print(f"    min   = {s['min']:.2f}, max    = {s['max']:.2f}")
        print(f"\nA teljes adatsor elerhetõ: {self.csv_path}")
        print("=" * 60)






class LivePlotter:
    """A mérési adatok valós idejű, három paneles
    grafikus megjelenítéséért felelős osztály.
    """

    def __init__(self, window_size: int = PLOT_WINDOW_SIZE):
        self.window_size = window_size
        self.timestamps = deque(maxlen=window_size)
        self.ph_values = deque(maxlen=window_size)
        self.turb_values = deque(maxlen=window_size)
        self.ec_values = deque(maxlen=window_size)

        self.fig, self.axes = plt.subplots(3, 1, figsize=(10, 8),
                                           sharex=True)
        self.fig.suptitle(
            "V\u00edzmin\u0151s\u00e9g-monitoroz\u00e1s - "
            "val\u00f3s idej\u0171 m\u00e9r\u00e9sek",
            fontsize=13, fontweight="bold")
        self._setup_axes()
        # vonalak az élő frissítéshez
        (self.ph_line,) = self.axes[0].plot([], [], "b-", linewidth=1.5)
        (self.turb_line,) = self.axes[1].plot([], [], "g-", linewidth=1.5)
        (self.ec_line,) = self.axes[2].plot([], [], "r-", linewidth=1.5)
        plt.tight_layout()

    def _setup_axes(self) -> None:
        """A 3 panel beállítása: címek, határértékek vonalai."""
        # pH panel
        self.axes[0].set_ylabel("pH")
        self.axes[0].set_title("pH-\u00e9rt\u00e9k")
        self.axes[0].axhspan(PH_MIN, PH_MAX, alpha=0.15, color="green",
                              label=f"Elfogadhat\u00f3 ({PH_MIN}-{PH_MAX})")
        self.axes[0].set_ylim(0, 14)
        self.axes[0].grid(True, alpha=0.3)
        self.axes[0].legend(loc="upper right", fontsize=9)

        # Turbidity panel
        self.axes[1].set_ylabel("Zavaross\u00e1g (NTU)")
        self.axes[1].set_title("Zavaross\u00e1g")
        self.axes[1].axhline(TURBIDITY_MAX, color="orange", linestyle="--",
                             linewidth=1.5,
                             label=f"Hat\u00e1r\u00e9rt\u00e9k ({TURBIDITY_MAX} NTU)")
        self.axes[1].grid(True, alpha=0.3)
        self.axes[1].legend(loc="upper right", fontsize=9)

        # EC panel
        self.axes[2].set_ylabel("Vezet\u0151k\u00e9pess\u00e9g (\u00b5S/cm)")
        self.axes[2].set_title("Elektromos vezet\u0151k\u00e9pess\u00e9g")
        self.axes[2].set_xlabel("M\u00e9r\u00e9s sz\u00e1ma")
        self.axes[2].axhline(CONDUCTIVITY_MAX, color="orange", linestyle="--",
                             linewidth=1.5,
                             label=f"Hat\u00e1r\u00e9rt\u00e9k ({CONDUCTIVITY_MAX} \u00b5S/cm)")
        self.axes[2].grid(True, alpha=0.3)
        self.axes[2].legend(loc="upper right", fontsize=9)

    def add_point(self, ph: float, turbidity: float,
                  conductivity: float) -> None:
        """Egy új mérési pont hozzáadása az élő grafikonhoz."""
        self.timestamps.append(len(self.timestamps) + 1)
        self.ph_values.append(ph)
        self.turb_values.append(turbidity)
        self.ec_values.append(conductivity)

    def update_plot(self, _frame=None):
        """A matplotlib animáció minden frame-jén meghívott
        frissítő függvény."""
        if not self.timestamps:
            return self.ph_line, self.turb_line, self.ec_line

        x = list(self.timestamps)
        self.ph_line.set_data(x, list(self.ph_values))
        self.turb_line.set_data(x, list(self.turb_values))
        self.ec_line.set_data(x, list(self.ec_values))

        # x tengely automatikus skálázása
        for ax in self.axes:
            ax.set_xlim(max(0, x[0] - 1), x[-1] + 1)
        # turb és EC y tengely autoskálázás
        if self.turb_values:
            t_max = max(max(self.turb_values), TURBIDITY_MAX) * 1.2
            self.axes[1].set_ylim(0, max(t_max, 6))
        if self.ec_values:
            e_max = max(max(self.ec_values), CONDUCTIVITY_MAX) * 1.2
            self.axes[2].set_ylim(0, max(e_max, 600))

        return self.ph_line, self.turb_line, self.ec_line

    def save_figure(self, path: str = "live_plot.png") -> None:
        """Az aktuális grafikon mentése képfájlba."""
        self.fig.savefig(path, dpi=120, bbox_inches="tight")
        print(f"[LivePlotter] Grafikon mentve: {path}")


# ---------------------------------------------------------------------------
# Főalkalmazás osztály
# ---------------------------------------------------------------------------

class WaterMonitorApp:
    """A program főosztálya. Összefogja a 3 réteget és koordinálja
    a működést.
    """

    def __init__(self, port: str, csv_path: str = DEFAULT_CSV_PATH,
                 baudrate: int = DEFAULT_BAUDRATE,
                 plot_window: int = PLOT_WINDOW_SIZE):
        self.reader = SerialReader(port, baudrate)
        self.store = MeasurementStore(csv_path)
        self.plotter = LivePlotter(plot_window)
        self._anim = None

    def _on_frame(self, frame):
        """A matplotlib animáció minden frame-jénél hívott
        feldolgozó függvény. Beolvas egy sort, parse-olja,
        elmenti és frissíti a grafikont.
        """
        line = self.reader.read_line()
        if line:
            parsed = self.reader.parse(line)
            if parsed:
                record = self.store.add_measurement(**parsed)
                self.plotter.add_point(
                    parsed["ph"],
                    parsed["turbidity"],
                    parsed["conductivity"],
                )
                self._print_measurement(record)
        return self.plotter.update_plot(frame)

    @staticmethod
    def _print_measurement(record: dict) -> None:
        """Egy mérés kiírása a konzolra."""
        ts = record["timestamp"].split("T")[-1]
        print(f"[{ts}] pH={record['ph']:.2f} | "
              f"Turb={record['turbidity_NTU']:.2f} NTU | "
              f"EC={record['conductivity_uS_cm']:.2f} uS/cm | "
              f"{record['status']}")

    def run(self, max_duration: float | None = None) -> None:
        """Elindítja a méréseket. Ha a max_duration meg van adva,
        annyi másodperc után automatikusan leáll."""
        print("\n" + "=" * 60)
        print("VIZMINOSEG-MONITOROZAS - INDULAS")
        print("=" * 60)
        print(f"Port:       {self.reader.port}")
        print(f"CSV fajl:   {self.store.csv_path}")
        if max_duration:
            print(f"Idotartam:  {max_duration:.0f} mp")
        print("Lealliashoz zard be az ablakot vagy nyomj Ctrl+C-t")
        print("=" * 60 + "\n")

        try:
            self.reader.open()
        except serial.SerialException as exc:
            print(f"HIBA: nem sikerult megnyitni a portot: {exc}")
            self._print_available_ports()
            sys.exit(1)

        # élő animáció
        self._anim = FuncAnimation(
            self.plotter.fig,
            self._on_frame,
            interval=200,  # 200 ms frissites
            cache_frame_data=False,
            blit=False,
        )

  
        if max_duration:
            stop_timer = self.plotter.fig.canvas.new_timer(
                interval=int(max_duration * 1000))
            stop_timer.add_callback(plt.close, "all")
            stop_timer.start()

        try:
            plt.show()
        except KeyboardInterrupt:
            print("\n[App] Megszakitva a felhasznalo altal")
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Az alkalmazás rendezett leállítása: port bezár,
        riport kiír, grafikon mentés."""
        self.reader.close()
        self.plotter.save_figure("final_plot.png")
        self.store.print_report()

    @staticmethod
    def _print_available_ports() -> None:
        """Kilistázza az elérhető soros portokat segítségnyújtásként."""
        ports = SerialReader.list_available_ports()
        if ports:
            print("\nElerheto soros portok:")
            for p in ports:
                print(f"   {p}")
        else:
            print("Nincs elerheto soros port. Csatlakoztasd az Arduinot.")




def parse_arguments() -> argparse.Namespace:
    """Parancssori argumentumok feldolgozása."""
    parser = argparse.ArgumentParser(
        description="Arduino-alapu vizminoseg-monitorozo "
                    "Python alkalmazas")
    parser.add_argument(
        "--port", "-p",
        help="Soros port (pl. /dev/ttyUSB0 vagy COM3). Ha nincs "
             "megadva, a program kilistazza az elerhetoeket."
    )
    parser.add_argument(
        "--baudrate", "-b", type=int, default=DEFAULT_BAUDRATE,
        help=f"Baud rate (alapertelmezett: {DEFAULT_BAUDRATE})"
    )
    parser.add_argument(
        "--csv", "-c", default=DEFAULT_CSV_PATH,
        help=f"CSV fajl utvonala (alapertelmezett: {DEFAULT_CSV_PATH})"
    )
    parser.add_argument(
        "--duration", "-d", type=float, default=None,
        help="Automatikus leallas N masodperc utan (opcionalis)"
    )
    return parser.parse_args()


def main() -> None:
    """A program belépési pontja."""
    args = parse_arguments()

    if not args.port:
        print("Nincs port megadva. Hasznald a --port kapcsolot.")
        WaterMonitorApp._print_available_ports()
        sys.exit(1)

    app = WaterMonitorApp(
        port=args.port,
        csv_path=args.csv,
        baudrate=args.baudrate,
    )
    app.run(max_duration=args.duration)


if __name__ == "__main__":
    main()
