# Victron golden dumps

Capture on the van, one JSON file per device:

```json
{
  "mac": "aa:bb:cc:dd:ee:ff",
  "key": "<advertisement key from VictronConnect>",
  "raw_hex": "<manufacturer data bytes, hex>",
  "kind": "battery | solar | dcdc",
  "expected": {"soc": 87.0}
}
```

Capture raw advertisements with:

```bash
python -m vancore.victron.capture   # prints mac + manufacturer-data hex for Victron adverts
```

`test_victron.py` picks these up automatically; until they exist the golden
tests skip.
