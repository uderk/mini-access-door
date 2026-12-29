"""Command-line tool to talk to the door (simulator now, real device later).

Examples:
    python -m door_master status
    python -m door_master pin 0 1234
    python -m door_master keys 1234#
    python -m door_master door open
    python -m door_master unlock
    python -m door_master config unlock_time_s 3
    python -m door_master events
    python -m door_master watch
"""

from __future__ import annotations

import argparse
import sys
import time

from .client import DoorClient, DoorError
from .registers import CONFIG_REGISTERS, MAX_USERS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="door_master", description="Mini access door Modbus master")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5020)
    parser.add_argument("--framing", choices=["tcp", "rtu"], default="tcp", help="rtu: the simulator runs with --rtu")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="show state, LEDs and config")
    pin = sub.add_parser("pin", help="set or clear a user PIN")
    pin.add_argument("slot", type=int, choices=range(MAX_USERS))
    pin.add_argument("pin", help="4 digits, or 'none' to clear")
    keys = sub.add_parser("keys", help="press keypad keys (simulator only)")
    keys.add_argument("keys", help="e.g. 1234#  ('*' clears, '#' submits)")
    door = sub.add_parser("door", help="open or close the door sensor (simulator only)")
    door.add_argument("position", choices=["open", "close"])
    sub.add_parser("unlock", help="remote unlock")
    cfg = sub.add_parser("config", help="show or change a setting")
    cfg.add_argument("name", nargs="?", choices=list(CONFIG_REGISTERS))
    cfg.add_argument("value", nargs="?", type=int)
    sub.add_parser("events", help="show the recent events")
    sub.add_parser("watch", help="print new events as they happen (Ctrl+C to stop)")

    args = parser.parse_args(argv)

    try:
        with DoorClient(args.host, args.port, framing=args.framing) as door_:
            return run(args, door_)
    except DoorError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


def run(args, door: DoorClient) -> int:
    if args.cmd == "status":
        status = door.status()
        print(f"{'state':<18} {status.state.name}")
        print(f"{'lock engaged':<18} {status.lock_engaged}")
        print(f"{'door open':<18} {status.door_open}")
        print(f"{'LEDs':<18} green={status.led_green} red={status.led_red}")
        print(f"{'failed attempts':<18} {status.failed_attempts}")
        for name, value in door.get_config().items():
            print(f"{name:<18} {value}")
    elif args.cmd == "pin":
        if args.pin.lower() == "none":
            door.set_pin(args.slot, None)
        else:
            if len(args.pin) != 4 or not args.pin.isdigit():
                print("error: PIN must be 4 digits", file=sys.stderr)
                return 2
            door.set_pin(args.slot, int(args.pin))
        print("ok")
    elif args.cmd == "keys":
        door.press_keys(args.keys)
        print(f"state: {door.state().name}")
    elif args.cmd == "door":
        door.set_door_open(args.position == "open")
        print("ok")
    elif args.cmd == "unlock":
        door.remote_unlock()
        print(f"state: {door.state().name}")
    elif args.cmd == "config":
        if args.name and args.value is not None:
            door.set_config(args.name, args.value)
        for name, value in door.get_config().items():
            print(f"{name:<18} {value}")
    elif args.cmd == "events":
        for event in door.events():
            print(event)
    elif args.cmd == "watch":
        last = door.status().event_seq
        print("watching events, Ctrl+C to stop")
        while True:
            for event in door.events(since=last):
                print(event)
                last = event.seq
            time.sleep(0.2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
