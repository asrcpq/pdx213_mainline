# Stock restore

Rebuilds the stock images flashed to restore stock boot, from a firmware
dump placed in `firmware/` (gitignored).

- `firmware/`: a Sony firmware dump as obtained from XperiFirm, untracked.
- `xf-unsparse.py`: unsparses a Sony firmware partition (Android sparse and
  Sony 0xCAC5 LZ4 chunks) into a raw image. Needs the `lz4` Python package.
- `prepare_stock.py`: extracts every partition in `firmware/` into
  `build/stock/raw/*.img`.
- `build_stock.py`: copies the partitions needed to restore stock boot into
  `build/stock/flash/`.
- `flash_stock.py`: flashes `build/stock/flash/*.img` to slot a.
