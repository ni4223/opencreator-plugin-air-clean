# Chamber air clean

**Filters the chamber air of your Creator 5 Pro after a heated print, without a sudden cold draft on the part.**

An [OpenCreator](https://github.com/FlashForge-C5-Modding-Group/OpenCreator) plugin. When a print that used the
chamber heater ends, the inner carbon fan runs for 30 minutes. If you like, the exhaust fan then blows the rest
of the air out, but only once the chamber has cooled down.

> **Early version.** It has only run on one printer.

## You need

- A Creator 5 **Pro** with OpenCreator. The Creator 5 doesn't have these fans.
- SSH, to install it.

## Install

On the printer, while it isn't printing:

```sh
oc-plugin install https://github.com/ni4223/opencreator-plugin-air-clean.git
```

Klipper restarts, and it's on. There's nothing to set up.

| | |
| --- | --- |
| Update | `oc-plugin update chamber-air-clean` |
| Remove | `oc-plugin remove chamber-air-clean` |

## What it does

| Step | Fan | How long |
| --- | --- | --- |
| 1. Clean | Inner carbon fan (`chamber_loop_fan`) at 10%, or at the print's last speed if that was higher | 30 minutes |
| 2. Exhaust, off by default | Exhaust fan (`chamber_fan`) at 20% | The minutes you set |

With the exhaust on, the inner fan keeps running after its 30 minutes until the chamber is below 45 °C. Then the
exhaust starts.

- **It starts** after finished, cancelled and failed prints that used the chamber heater.
- **It doesn't start** after prints without chamber heat, like most PLA and PETG, or after a Klipper shutdown.
- **It stops** when a print starts, the chamber heater is turned on, or Klipper restarts.
- **Fans you change by hand** during a clean stay as you set them until the next step.

## Settings

Type this in the console. No file to edit, no restart:

```
OC_AIR_CLEAN_SET SPEED=0.3 CLEAN=45 EXHAUST=10
```

| Setting | What it is | Default |
| --- | --- | --- |
| `SPEED` | Lowest speed of the inner fan, above 0 and up to 1 (0.3 is 30%) | 0.1 |
| `CLEAN` | Minutes of cleaning | 30 |
| `EXHAUST` | Minutes of exhaust, 0 for off | 0 |

Give only the ones you want to change. `OC_AIR_CLEAN_SET` alone shows your values. New minutes also apply to a
clean that's already running; a new speed applies from the next one. Restarts and updates keep your values.

**Go easy on the speed.** A strong draft on a hot ABS or ASA part can warp or split it.

## Commands

| Command | What it does |
| --- | --- |
| `OC_AIR_CLEAN_START` | Starts a clean now. `CLEAN=` and `EXHAUST=` set the minutes for this one only |
| `OC_AIR_CLEAN_START CLEAN=0 EXHAUST=5` | Goes to the exhaust, once the chamber is below 45 °C |
| `OC_AIR_CLEAN_STOP` | Stops it |
| `OC_AIR_CLEAN_STATUS` | Shows what it's doing and the minutes left |
| `OC_AIR_CLEAN_SET` | Shows or changes the settings |
| `OC_AUTO_AIR_CLEAN_ON` / `OC_AUTO_AIR_CLEAN_OFF` | Turns the automatic start on or off, like the `auto_air_clean` toggle in Fluidd |

## If it doesn't start

- **Did the print use the chamber heater?** Only those prints start it.
- **Is the chamber heater still on?** It waits until the heater is off.
- **Is `auto_air_clean` on in Fluidd?**
- **No exhaust?** It's off until you set `EXHAUST`, and it waits until the chamber is below 45 °C.

## Tests

```sh
python3 -m unittest discover -s tests
```

## License

[GPLv3](LICENSE), like Klipper.
