# Stock restore

Rebuilds the stock images from a firmware dump placed in `firmware/`
(gitignored), to flash manually to restore stock boot.

- `firmware/`: a Sony firmware dump as obtained from XperiFirm, untracked.
- `xf-unsparse.py`: unsparses a Sony firmware partition (Android sparse and
  Sony 0xCAC5 LZ4 chunks) into a raw image. Needs the `lz4` Python package.
- `prepare_stock.py`: extracts every partition in `firmware/` into
  `build/stock/raw/*.img`.
