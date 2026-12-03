import sys
from PIL import Image, ImageFilter, ImageEnhance
stage = Image.open('art/stage_2.jpg').convert('RGBA')
def comp(src, out, width, base_y):
    p = Image.open(src).convert('RGBA')
    p = p.crop(p.getbbox())
    h = round(p.height * width / p.width)
    p = p.resize((width, h), Image.LANCZOS)
    # tone the product slightly toward the scene: darker + cool tint
    rgb = ImageEnhance.Brightness(p.convert('RGB')).enhance(0.82)
    tint = Image.new('RGB', p.size, (40, 110, 200))
    rgb = Image.blend(rgb, tint, 0.08)
    p = Image.merge('RGBA', (*rgb.split(), p.split()[3]))
    bg = stage.copy()
    x = (bg.width - width) // 2
    y = base_y - h
    # soft contact shadow
    sh = Image.new('RGBA', bg.size, (0, 0, 0, 0))
    ell = Image.new('L', (int(width * 1.05), 60), 0)
    from PIL import ImageDraw
    ImageDraw.Draw(ell).ellipse((0, 0, ell.width, ell.height), fill=200)
    shadow = Image.new('RGBA', ell.size, (0, 5, 15, 255)); shadow.putalpha(ell)
    sh.paste(shadow, ((bg.width - ell.width) // 2, base_y - 30), shadow)
    sh = sh.filter(ImageFilter.GaussianBlur(14))
    bg = Image.alpha_composite(bg, sh)
    bg.alpha_composite(p, (x, y))
    bg.convert('RGB').save(out, quality=90)
comp('real/atom_openzeka.png', 'device-ai-top-atom.jpg', 600, 735)
comp('real/mac_wiki.png', 'device-mac-studio.jpg', 560, 725)
