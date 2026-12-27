"""Start the BLE peripheral and relay fresh ANT+ power measurements."""
import argparse
import asyncio
import logging
import os
import signal
import sys
import time

from .protocol import CyclingData

LOG = logging.getLogger("antbridge")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device-id", type=int, default=33947)
    parser.add_argument("--wheel-mm", type=int, default=2105)
    parser.add_argument("--adapter", default="hci0")
    parser.add_argument("--name", default="Pi ANT Power")
    parser.add_argument("--stale-seconds", type=float, default=3.0)
    parser.add_argument("--demo", action="store_true",
                        help="Advertise fixed TEST watts; no ANT USB needed")
    parser.add_argument("--verbose", action="store_true",
                        help="Log power measurements (not enabled by default)")
    args = parser.parse_args()
    if not 1 <= args.device_id <= 65535:
        parser.error("device ID must be 1–65535")
    if not 500 <= args.wheel_mm <= 4000:
        parser.error("wheel circumference must be 500–4000 mm")
    if not args.adapter.startswith("hci") or not args.adapter[3:].isdigit():
        parser.error("adapter must look like hci0")
    if not args.name or len(args.name.encode("utf-8")) > 16:
        parser.error("name must be 1–16 UTF-8 bytes")
    if not 0.5 <= args.stale_seconds <= 60:
        parser.error("stale timeout must be 0.5–60 seconds")
    return args


async def read_worker(args, sample):
    # Isolate the blocking USB loop. No shell, no network, bounded stdout.
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "antbridge.ant_worker", str(args.device_id),
        stdout=asyncio.subprocess.PIPE, env=env, limit=1024, start_new_session=True
    )
    try:
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), 30)
            if not line:
                code = await proc.wait()
                raise RuntimeError(f"ANT+ reader exited ({code}); check USB access")
            sample.ingest(line, time.monotonic())
    finally:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), 4)
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()


async def receive(args, sample):
    while True:
        try:
            await read_worker(args, sample)
        except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
            LOG.warning("ANT+ reader stopped (%r), retrying in 5 seconds", exc)
            sample.values.clear()
            await asyncio.sleep(5)


async def simulate(sample):
    while True:
        for line in (b"power 123", b"rpm 90", b"speed 8420"):
            sample.ingest(line, time.monotonic())
        await asyncio.sleep(0.5)


async def publish(ble, sample, args):
    last_received = None
    fresh = False
    last_log = 0.0
    while True:
        now = time.monotonic()
        watts, wheel, crank, speed, rpm, stamp = sample.current(now, args.stale_seconds, args.wheel_mm)
        if watts is None:
            if fresh:
                LOG.warning("ANT+ power stale, notifications suspended")
            fresh = False
        else:
            if not fresh:
                LOG.info("Fresh data received")
            fresh = True
            if stamp != last_received:
                ble.measurement.publish(watts, wheel, crank)
                last_received = stamp
                if args.verbose and now - last_log >= 1:
                    kmh = None if speed is None else round(speed * 0.0036, 2)
                    LOG.info("%d W, %s km/h, %s rpm", watts, kmh, rpm)
                    last_log = now
        await asyncio.sleep(0.25)


async def session(args, stop):
    from .ble import BlueZPower
    name = "Pi ANT TEST" if args.demo else args.name
    sample = CyclingData()
    ble = BlueZPower(args.adapter, name)
    tasks = []
    try:
        await asyncio.wait_for(ble.start(), 20)
        if args.demo:
            LOG.warning("DEMO ONLY: artificial fixed 123 W; do not save a workout")
        else:
            LOG.info("Waiting for ANT+ power meter %d", args.device_id)
        tasks = [
            asyncio.create_task(stop.wait(), name="stop"),
            asyncio.create_task(ble.monitor(), name="adapter"),
            asyncio.create_task(ble.bus.wait_for_disconnect(), name="dbus"),
            asyncio.create_task(ble.advertisement.released.wait(), name="advertisement"),
            asyncio.create_task(
                simulate(sample) if args.demo else receive(args, sample),
                name="receiver"
            ),
            asyncio.create_task(publish(ble, sample, args), name="publisher"),
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        if not stop.is_set():
            raise RuntimeError("Bridge component stopped unexpectedly")
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await ble.close()


async def run(args):
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    while not stop.is_set():
        try:
            await session(args, stop)
        except Exception:
            LOG.exception("Bridge disconnected, retrying in 5 seconds")
            try:
                await asyncio.wait_for(stop.wait(), 5)
            except asyncio.TimeoutError:
                pass


def main():
    args = arguments()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        LOG.error("%s: %s", type(exc).__name__, exc)
        if args.verbose:
            LOG.exception("Bridge failure")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
