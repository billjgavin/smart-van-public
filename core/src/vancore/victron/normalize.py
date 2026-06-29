"""Normalize victron-ble parsed data into small JSON-ready payloads.

Duck-typed on the getters each device class exposes, so stubs test the
mapping without touching encryption.
"""


def _enum_name(value):
    return getattr(value, "name", str(value)).lower()


def normalize(parsed) -> tuple[str, dict]:
    if hasattr(parsed, "get_soc"):
        voltage = parsed.get_voltage()
        current = parsed.get_current()
        return "battery", {
            "soc": parsed.get_soc(),
            "voltage": voltage,
            "current": current,
            "power": (voltage * current) if voltage is not None and current is not None else None,
            "consumed_ah": parsed.get_consumed_ah(),
            "remaining_mins": parsed.get_remaining_mins(),
        }
    if hasattr(parsed, "get_solar_power"):
        return "solar", {
            "solar_power": parsed.get_solar_power(),
            "battery_charging_current": parsed.get_battery_charging_current(),
            "battery_voltage": parsed.get_battery_voltage(),
            "yield_today": parsed.get_yield_today(),
            "charge_state": _enum_name(parsed.get_charge_state()),
        }
    if hasattr(parsed, "get_input_voltage"):
        return "dcdc", {
            "input_voltage": parsed.get_input_voltage(),
            "output_voltage": parsed.get_output_voltage(),
            "charge_state": _enum_name(parsed.get_charge_state()),
        }
    raise ValueError(f"unsupported Victron device data: {type(parsed).__name__}")
