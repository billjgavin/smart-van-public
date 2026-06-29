"""Print Victron BLE advertisements as hex — run on the van to capture
golden dumps for core/tests/fixtures/victron/.

    python -m vancore.victron.capture
"""

import asyncio

from vancore.victron.service import VICTRON_MANUFACTURER_ID


def main() -> None:
    from bleak import BleakScanner

    async def scan():
        seen = set()

        def on_advert(device, advertisement):
            raw = advertisement.manufacturer_data.get(VICTRON_MANUFACTURER_ID)
            if raw and (device.address, raw) not in seen:
                seen.add((device.address, raw))
                print(f"{device.address}  {device.name or '?'}  {raw.hex()}")

        async with BleakScanner(on_advert):
            await asyncio.sleep(60)

    asyncio.run(scan())


if __name__ == "__main__":
    main()
