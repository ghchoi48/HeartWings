"""Export committed square PNG masters to Windows and macOS icon containers."""
from pathlib import Path
from struct import unpack_from

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1] / 'resources' / 'icons'


def desktop_icon(source: Image.Image, *, inset: int = 200) -> Image.Image:
    """Apply the desktop silhouette explicitly; legacy icon APIs do not mask it."""
    # Render at 2x for smooth corners.
    size = 2048
    tile_size = size - 2 * inset
    radius = round(tile_size * 360 / 1648)
    tile = source.convert('RGBA').resize((tile_size, tile_size), Image.Resampling.LANCZOS)
    mask = Image.new('L', tile.size)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, tile_size - 1, tile_size - 1), radius=radius, fill=255)
    tile.putalpha(mask)
    canvas = Image.new('RGBA', (size, size))
    canvas.alpha_composite(tile, (inset, inset))
    return canvas.resize((1024, 1024), Image.Resampling.LANCZOS)


def save_windows_icon(master: Image.Image, path: Path) -> None:
    sizes = (16, 20, 24, 28, 32, 40, 48, 56, 64, 80, 96, 128, 256)
    master.save(path, sizes=[(n, n) for n in sizes])
    # NiceGUI calls LoadImageW without dimensions, which selects the first entry.
    # Pillow sorts sizes ascending. Reorder the directory, preserving data offsets.
    data = path.read_bytes()
    count, = unpack_from('<H', data, 4)
    end = 6 + 16 * count
    entries = [data[pos:pos + 16] for pos in range(6, end, 16)]
    entries.sort(key=lambda entry: entry[0] or 256, reverse=True)
    path.write_bytes(data[:6] + b''.join(entries) + data[end:])


def main():
    for name in ('icon', 'icon-dark'):
        with Image.open(ROOT / f'{name}.png') as source:
            if source.width != source.height or source.width < 1024:
                raise ValueError(f'{name}: expected a square master of at least 1024px')
            master = desktop_icon(source)
            master.save(ROOT / f'{name}-desktop.png')
            save_windows_icon(desktop_icon(source, inset=64), ROOT / f'{name}.ico')
            master.save(ROOT / f'{name}.icns', sizes=[(n, n) for n in (16, 32, 64, 128, 256, 512, 1024)])


if __name__ == '__main__':
    main()
