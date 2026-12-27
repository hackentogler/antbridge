"""Child process: owns the ANT USB stick and emits cycling readings."""
import argparse
import signal
import sys
import traceback

from .protocol import valid_power


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("device_id", type=int)
    args = parser.parse_args()
    if not 1 <= args.device_id <= 65535:
        parser.error("device ID must be 1–65535")
    # Redirect library output to stderr; stdout is the private measurement pipe.
    output = sys.stdout
    sys.stdout = sys.stderr
    node = None

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    try:
        from openant.devices import ANTPLUS_NETWORK_KEY
        from openant.devices.power_meter import PowerMeter, PowerData
        from openant.devices.fitness_equipment import FitnessEquipment
        from openant.easy.node import Node

        node = Node()
        node.set_network_key(0, ANTPLUS_NETWORK_KEY)
        meter = PowerMeter(node, device_id=args.device_id)

        trainer = FitnessEquipment(node, device_id=args.device_id)

        def on_trainer(page, page_name, data):
            if page_name == "general_fe" and 0 <= data.speed < 65.535:
                print("speed", round(data.speed * 1000), file=output, flush=True)
            elif page_name == "standard_power":
                if 0 <= data.instantaneous_power < 4095:
                    print("trainer_power", data.instantaneous_power, file=output, flush=True)
                if 0 <= data.cadence < 255:
                    print("trainer_rpm", data.cadence, file=output, flush=True)

        trainer.on_device_data = on_trainer

        def on_data(page, page_name, data):
            # Ignore common pages, torque pages and invalid/sentinel values.
            if page_name != "standard_power" or not isinstance(data, PowerData):
                return
            if 0 <= data.cadence < 255:
                print("rpm", data.cadence, file=output, flush=True)
            watts = data.instantaneous_power
            if valid_power(watts):
                print("power", watts, file=output, flush=True)

        meter.on_device_data = on_data
        print(f"Listening for ANT+ power meter {args.device_id}", file=sys.stderr)
        node.start()
    except KeyboardInterrupt:
        return 0
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        if node is not None:
            try:
                node.stop()
            except Exception:
                traceback.print_exc(file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
