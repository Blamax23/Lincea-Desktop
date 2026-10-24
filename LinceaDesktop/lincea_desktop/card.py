"""Carte de presentation du montage, posee sur le debut du premier clip.

Mise en page « bas de cadre » dans la direction artistique de Lincea : un
degrade sombre a gauche (l'image reste visible), le nom du rallye en grand
avec un filet de couleur, la date, l'equipage, le numero dans un badge en
haut a droite, le logo en haut a gauche, le monteur en bas a droite.

Toutes les mesures sont des fractions de la HAUTEUR de l'image (constantes
L) : l'apercu de la page Monter (ui/app.css, .m-card) utilise les memes
valeurs en unites cqh, pour un apercu fidele. Polices : celles de
l'interface (ui/fonts, Inter et JetBrains Mono), avec repli si illisibles.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import engine_path

ACCENT = (232, 160, 35)          # iris Lincea (rallye), = --iris de l'interface
INK = (17, 17, 19)
WHITE = (246, 246, 250)

# Mesures en fraction de la hauteur (meme valeurs que .m-card dans app.css).
L = {
    "pad": 0.075,                # marges laterales et haute
    "bottom": 0.09,              # marge basse du bloc de texte
    "date": 0.032, "date_gap": 0.018,
    "title": 0.085, "title_min": 0.05, "title_w": 0.60,   # largeur max du titre : fraction de la LARGEUR
    "crew": 0.042, "crew_gap": 0.012, "crew_top": 0.03,
    "bar_x": 0.022, "bar_w": 0.007,
    "badge_label": 0.03, "badge_num": 0.105, "badge_pad": 0.022, "badge_min_w": 0.82,
    "logo_h": 0.16, "logo_w": 0.30,                       # logo : largeur max en fraction de la LARGEUR
    "by": 0.028,
}

_FONTS = {"sans": "Inter.woff2", "mono": "JetBrainsMono.woff2"}
_FALLBACK = ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def font(kind: str, size: float, weight: int = 400):
    """Police de l'interface a la graisse demandee (axe variable), sinon une
    police systeme, sinon la police par defaut de Pillow."""
    size = max(1, round(size))
    try:
        f = ImageFont.truetype(str(engine_path.UI_DIR / "fonts" / _FONTS[kind]), size)
        try:
            axes = f.get_variation_axes()
            f.set_variation_by_axes([weight if a.get("name") in (b"Weight", "Weight")
                                     else a.get("default", a.get("minimum")) for a in axes])
        except (OSError, AttributeError):
            pass   # police non variable : graisse par defaut
        return f
    except OSError:
        for path in _FALLBACK:
            if Path(path).exists():
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
    return ImageFont.load_default(size)


def _gradient(w: int, h: int) -> Image.Image:
    """Assombrit la gauche et le bas, la ou se trouve le texte."""
    from PIL import ImageChops
    left = Image.linear_gradient("L").rotate(-90, expand=True).resize((w, h))   # 255 a gauche -> 0 a droite
    left = left.point(lambda v: int(max(0, (v - 255 * 0.3) / (255 * 0.7)) * 200))
    bottom = Image.linear_gradient("L").resize((w, h)).point(lambda v: int(max(0, (v - 255 * 0.45) / (255 * 0.55)) * 150))
    alpha = ImageChops.lighter(left, bottom)
    shade = Image.new("RGBA", (w, h), (8, 10, 14, 0))
    shade.putalpha(alpha)
    return shade


def _fit(draw, text, kind, size, weight, max_w, min_size):
    f = font(kind, size, weight)
    while draw.textlength(text, font=f) > max_w and size > min_size:
        size *= 0.94
        f = font(kind, size, weight)
    return f


def render(metadata: dict, out_png, width: int = 1920, height: int = 1080) -> bool:
    """Ecrit la carte (PNG transparent width x height). `metadata` : rallye,
    date, pilote, copilote, monteur, logo (chemin), numero."""
    H, W = height, width
    u = lambda k: L[k] * H  # noqa: E731
    img = _gradient(W, H)
    draw = ImageDraw.Draw(img)
    x = u("pad")

    # Bloc du bas, construit de bas en haut.
    y = H - u("bottom")
    crew = [t for t in (f"Pilote : {metadata['pilote']}" if metadata.get("pilote") else "",
                        f"Copilote : {metadata['copilote']}" if metadata.get("copilote") else "") if t]
    f_crew = font("sans", u("crew"), 500)
    for line in reversed(crew):
        y -= u("crew")
        draw.text((x, y), line, font=f_crew, fill=WHITE + (255,), anchor="lt")
        y -= u("crew_gap")
    if crew:
        y -= u("crew_top") - u("crew_gap")
    title = (metadata.get("rallye") or "").strip()
    bar_bottom = y
    if title:
        f_title = _fit(draw, title, "sans", u("title"), 700, L["title_w"] * W, u("title_min"))
        y -= f_title.size
        draw.text((x, y), title, font=f_title, fill=WHITE + (255,), anchor="lt")
    date = (metadata.get("date") or "").strip().upper()
    if date:
        y -= u("date_gap") + u("date")
        draw.text((x, y), date, font=font("sans", u("date"), 600), fill=ACCENT + (255,), anchor="lt")
    if title or date:
        bx = x - u("bar_x")
        draw.rectangle([bx, y, bx + u("bar_w"), bar_bottom], fill=ACCENT + (255,))

    # Numero (badge haut droite).
    num = (metadata.get("numero") or "").strip()
    if num:
        f_lab, f_num = font("sans", u("badge_label"), 600), font("mono", u("badge_num"), 700)
        tw = max(draw.textlength("N°", font=f_lab), draw.textlength(num, font=f_num))
        bh = u("badge_label") + u("badge_num") + 2.4 * u("badge_pad")
        bw = max(tw + 2 * u("badge_pad"), bh * L["badge_min_w"])   # un seul chiffre : badge pas trop etroit
        bx1, by0 = W - u("pad"), u("pad")
        draw.rounded_rectangle([bx1 - bw, by0, bx1, by0 + bh], radius=u("badge_pad"), fill=ACCENT + (255,))
        cx = bx1 - bw / 2
        draw.text((cx, by0 + u("badge_pad")), "N°", font=f_lab, fill=INK + (255,), anchor="mt")
        draw.text((cx, by0 + u("badge_pad") * 1.4 + u("badge_label")), num, font=f_num, fill=INK + (255,), anchor="mt")

    # Logo (haut gauche).
    logo_path = metadata.get("logo")
    if logo_path and Path(logo_path).is_file():
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo.thumbnail((int(L["logo_w"] * W), int(u("logo_h"))))
            img.alpha_composite(logo, (int(x), int(u("pad"))))
        except OSError:
            pass

    # Monteur (bas droite).
    if metadata.get("monteur"):
        draw.text((W - u("pad"), H - u("bottom")), f"Montage : {metadata['monteur']}",
                  font=font("sans", u("by"), 500), fill=WHITE + (205,), anchor="rd")
    try:
        img.save(str(out_png))
        return True
    except OSError:
        return False
