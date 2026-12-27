# Pi ANT cycling bridge

I built this bridge to relay ANT+ cycling data through a Raspberry Pi to an
Apple Watch over Bluetooth Low Energy. It receives power and cadence from an
ANT+ power meter and speed from FE-C, with FE-C also providing backup power
and cadence. The readings are published through a single BLE Cycling Power
service. No resistance commands are sent to the trainer.

My setup uses ANT+ device ID `33947` for both channels. The device ID and wheel
circumference are configurable.

## Background and motivation

I built this app in order to avoid relying on the Zwift Companion app for Apple Watch. This allows me to record my rides directly on my watch while keeping the data from my trainer.

Before building this, I could start an Indoor Cycle workout separately on my Apple Watch, but that
alone didn't capture my trainer's cadence, wattage, or speed. This bridge
makes those ANT+ readings available to the watch over Bluetooth, so I can use
the watch's built-in workout recording and include my trainer data in the same
workout.

## Hardware I've tested

| Component | Tested setup |
| --- | --- |
| Bridge computer | Raspberry Pi 4 |
| ANT+ receiver | [Wahoo USB ANT+ Kit, ANT+ Dongle with 3 ft Extension Cable for PC and Mac](https://www.amazon.com/dp/B07KB23FWM), USB ID `0fcf:1009` |
| Data source | ANT+ power meter (Zwift Hub 2023) and FE-C channels using device ID `33947` |
| BLE client | Apple Watch series 12, Indoor Cycle workout |

YMMV with compatibility.

## Local development and tests

I run the tests locally without ANT hardware or Bluetooth. They use Python's
built-in `unittest`; the BLE resubscription test also imports `dbus-fast`, but
mocks notification delivery instead of connecting to BlueZ.
From a checkout of this repository, I create a virtual environment on the machine
where I'll use it:

```sh
cd antbridge
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'dbus-fast==5.2.0'
python -m unittest discover -s tests -v
```

I don't copy virtual environments between the Pi and my Mac: their interpreter
paths and compiled packages are platform-specific. If I've already copied the
Pi environment into `.venv`, I move it aside before creating the local one:

```sh
mv .venv .venv-pi-backup
python3 -m venv .venv
source .venv/bin/activate
```

After recreating the environment, install the dependency above before running
the full suite. To run just the protocol tests without third-party dependencies,
use:

```sh
python -m unittest discover -s tests -p 'test_protocol.py' -v
```

When I'm finished, I leave the environment with `deactivate`. Local unit tests
exercise data handling and packet encoding; I use the Pi for the full bridge,
which depends on Linux BlueZ and the system D-Bus.

## Raspberry Pi setup

I use Python 3 with `venv` and pip, BlueZ with a powered BLE adapter, and libusb
for the ANT stick. Before starting the bridge, make sure:

- The system Bluetooth service is running and the adapter is powered on.
- An `antusb` group exists and my Pi user belongs to it.
- A udev rule grants the `antusb` group read/write access to USB device
  `0fcf:1009` (the ANTUSB-m stick).
- Other ANT readers and any existing bridge service are stopped so they don't
  compete for the stick or BLE advertisement.

The repository doesn't install these OS prerequisites or the udev rule. For my
stick, the USB permission rule has this form:

```udev
SUBSYSTEM=="usb", ATTR{idVendor}=="0fcf", ATTR{idProduct}=="1009", GROUP="antusb", MODE="0660"
```

Place it in a rules file under `/etc/udev/rules.d/`, reload the rules, and
reconnect the stick. After adding my user to `antusb`, I log out and back in so
the group membership takes effect.

From the repository directory on the Pi, I create a fresh environment and install
the pinned runtime dependencies:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m unittest discover -s tests -v
python -m antbridge --verbose
```

Use `requirements.lock` for the pinned package set (`dbus-fast`, `openant`,
and `pyusb`). `requirements.txt` lists the unpinned direct dependencies; it isn't
the reproducible installation input used by the deployment script.

## Running and pairing

To select another device or wheel circumference, pass explicit options:

```sh
python -m antbridge --device-id 33947 --wheel-mm 2105 --verbose
```

Use the same device ID for the power meter and FE-C channels; separate IDs
aren't currently supported. The default wheel circumference is `2105` mm. I
match that setting on the watch because the displayed speed scales with it.
I can also select the BLE adapter with `--adapter hci0`, change the advertised
name with `--name "Pi ANT Power"`, or adjust the default three-second timeout
with `--stale-seconds 3`. I list all options with `python -m antbridge --help`.

On your Apple Watch, open **Settings > Bluetooth > Health Devices** and select
`pi4` (the name shown for my Pi). The bridge advertises `Pi ANT Power` and may
initially appear as `Accessory`. I use `700C × 25 mm` for the default `2105` mm
circumference and check the wheel setting in the sensor information.

Start an Indoor Cycle workout, check power, cadence, and speed while pedaling
at two different rates, then coast to a stop. Then compare the watch with the
verbose log, allowing for averaging and conversion to mph. Also check another
connection after leaving and returning to range; the watch controls when it
reconnects and subscribes. If it caches features from an earlier demo pairing,
forget that pairing and pair again.

For a BLE-only check on the Pi, you can run:

```sh
python -m antbridge --demo --verbose
```

Demo mode needs no ANT USB stick, but still needs BlueZ and Bluetooth. It
advertises `Pi ANT TEST` and sends artificial readings of 123 W, 90 rpm, and
30.31 km/h. I discard demo workouts.

## Installing as a service

Once the foreground bridge works, stop it and run the installer as my regular
Pi user from the repository directory:

```sh
./deploy/install.sh --check
./deploy/install.sh
sudo journalctl -u antbridge -f
```

The check runs the tests, checks dependencies, compares the environment's exact
package set with `requirements.lock`, and stages an offline installation with
an import check. I keep this Pi environment dedicated to the bridge because
extra packages cause the package-set comparison to fail.

The full installer then uses `sudo` to install root-owned files under
`/opt/antbridge`, install the systemd unit, and enable and restart the service.
I rerun it after code changes. If you change the device ID or wheel circumference, first update `ExecStart` in `deploy/antbridge.service`; the supplied unit uses
`33947` and `2105`, regardless of options are used in the foreground.

Run the service with a dedicated `antbridge` user, membership in `antusb`,
read-only system files, no capabilities, and Unix and netlink sockets. USB
access still depends on the host's udev permissions. Check the journal for
advertising, fresh data, and subscription messages.

To inspect or disable the service, I use:

```sh
sudo systemctl status antbridge
sudo systemctl disable --now antbridge
```

## Code and data flow

The bridge is split into four modules:

- `antbridge/ant_worker.py` owns the ANT USB stick in a child process and emits
  power, cadence, and speed readings.
- `antbridge/protocol.py` validates readings, handles freshness and fallback,
  estimates revolution counters, and encodes Cycling Power packets.
- `antbridge/ble.py` exposes the GATT service and advertisement through BlueZ.
- `antbridge/__main__.py` coordinates the reader, BLE session, and recovery.

I expose Cycling Power service `1818`, measurement notifications on `2A63`,
feature bits `0x0c` on `2A65`, and sensor location Other on `2A5D`. I estimate
wheel and crank counters from measured speed and cadence using elapsed monotonic
time. Wheel event timestamps use 2048 ticks per second; crank events use 1024.
With the default timeout, a missing rate drops its field after three seconds,
and stale power suspends measurement notifications.

I restart the USB reader after an exit or 30 seconds of silence, and retry BLE
sessions after D-Bus loss, advertisement release, or an unavailable adapter.
Systemd restarts the main process after it exits. To check USB recovery, I unplug
and reinsert the stick, then pedal and confirm readings resume in the journal
and on the watch. Reboot recovery works as well.

**NOTICE:** This is an independent project and is not affiliated with or endorsed by Apple Inc. or Zwift, Inc. Apple Watch is a trademark of Apple Inc. Zwift is a trademark of Zwift, Inc.

## License

I release this project under the [MIT License](LICENSE).
