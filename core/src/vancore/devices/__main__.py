"""Toggle a configured light from the shell.

    python -m vancore.devices <config.yaml> <name> [level]
"""

import sys

from vancore.devices.registry import Registry


def main() -> None:
    config_path, name = sys.argv[1], sys.argv[2]
    level = float(sys.argv[3]) if len(sys.argv) > 3 else None
    light = Registry.from_file(config_path).get(name)
    if level is None:
        light.switch_off() if light.state().on else light.switch_on()
    else:
        light.set_level(level)
    print(f"{light.name}: {light.state()}")


if __name__ == "__main__":
    main()
