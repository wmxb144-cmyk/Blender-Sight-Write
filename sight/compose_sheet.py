# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sys

from PIL import Image, ImageDraw, ImageFont


def compose(output, tiles, columns):
    loaded = []
    for tile in tiles:
        with Image.open(tile["path"]) as source:
            if source.format != "PNG" or source.size != (tile["width"], tile["height"]):
                raise ValueError(f'Invalid PNG for {tile["label"]}')
            image = source.convert("RGB")
        if not any(high for _, high in image.getextrema()):
            tile["warning"] = "All pixels are black; check scene visibility or GPU capture."
        loaded.append(image)

    gap, caption = 10, 28
    cell_width = max(item.width for item in loaded)
    cell_height = max(item.height for item in loaded)
    columns = min(columns, len(tiles))
    rows = (len(tiles) + columns - 1) // columns
    sheet = Image.new("RGB", (gap + columns * (cell_width + gap),
                              gap + rows * (cell_height + caption + gap)), "#151923")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=16)
    for index, (tile, image) in enumerate(zip(tiles, loaded)):
        left = gap + index % columns * (cell_width + gap)
        top = gap + index // columns * (cell_height + caption + gap)
        sheet.paste(image, (left + (cell_width - image.width) // 2,
                            top + (cell_height - image.height) // 2))
        label = tile["label"] + ("  [BLACK]" if "warning" in tile else "")
        draw.text((left + 4, top + cell_height + 4), label, fill="#edf2fa", font=font)
    sheet.save(output)
    return {"width": sheet.width, "height": sheet.height, "tiles": tiles}


if __name__ == "__main__":
    print(json.dumps(compose(**json.load(sys.stdin))))
