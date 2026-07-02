# Hordozható vízminőség-monitorozó rendszer

Ez a repó a szakdolgozathoz tartozó Arduino firmware-t és a Python alapú adatnaplózó / vizualizáló alkalmazást tartalmazza.

## Fájlok

- `water_monitor_thesis_final.ino` - Arduino UNO R3 firmware pH-, zavarosság- és vezetőképesség-szenzorhoz.
- `water_logger.py` - Python adatnaplózó és vizualizáló alkalmazás.
- `requirements.txt` - Python függőségek.
- `measurements_sample.csv` - rövid példa a CSV kimeneti formátumra.

## Arduino firmware

A firmware a három analóg szenzor jelét olvassa be, az értékeket egyszerű kalibrációs képletekkel feldolgozza, LCD-n megjeleníti, majd a soros porton továbbítja. A soros kommunikáció sebessége 9600 baud.

Példa kimenet:

```text
pH=7.83 | Turb=0.0 NTU | EC=34 uS/cm | Raw[pH=713, Turb=798, EC=17] | Status: POTABLE
```

A `POTABLE` állapotjelzés prototípus-szintű, tájékoztató jellegű visszajelzés. Nem helyettesít hivatalos laboratóriumi vagy mikrobiológiai vízvizsgálatot.

## Python alkalmazás

Telepítés:

```bash
pip install -r requirements.txt
```

Futtatás példa:

```bash
python water_logger.py --port COM3 --csv measurements.csv
```

macOS/Linux alatt a port neve például `/dev/tty.usbmodem...` vagy `/dev/ttyACM0` lehet.
