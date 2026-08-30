# -*- coding: utf-8 -*-
"""Génère le rapport PDF de la phase de préparation du projet rallye."""
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
    HRFlowable, KeepTogether,
)

OUT = "/Users/maximeblanc/Desktop/Rapport_Projet_Rallye.pdf"

INK = colors.HexColor("#0d1b2a")
ACCENT = colors.HexColor("#1d4ed8")
ACCENT2 = colors.HexColor("#2563eb")
LIGHT = colors.HexColor("#eef2ff")
GREEN = colors.HexColor("#15803d")
GREENBG = colors.HexColor("#dcfce7")
AMBER = colors.HexColor("#b45309")
GREY = colors.HexColor("#475569")
LINE = colors.HexColor("#cbd5e1")

styles = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=styles["Heading1"], fontName="Helvetica-Bold",
                    fontSize=16, textColor=colors.white, spaceAfter=6, spaceBefore=2, leading=20)
H2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName="Helvetica-Bold",
                    fontSize=12.5, textColor=ACCENT, spaceBefore=10, spaceAfter=4, leading=15)
BODY = ParagraphStyle("BODY", parent=styles["Normal"], fontName="Helvetica",
                      fontSize=10, leading=14.5, textColor=INK, spaceAfter=5)
BULLET = ParagraphStyle("BULLET", parent=BODY, leftIndent=12, bulletIndent=2, spaceAfter=2.5)
SMALL = ParagraphStyle("SMALL", parent=BODY, fontSize=8.5, textColor=GREY, leading=11)
CALL = ParagraphStyle("CALL", parent=BODY, fontName="Helvetica-Bold", fontSize=11,
                      textColor=INK)
TITLE = ParagraphStyle("TITLE", parent=styles["Title"], fontName="Helvetica-Bold",
                       fontSize=26, textColor=INK, leading=30, alignment=TA_LEFT)
SUB = ParagraphStyle("SUB", parent=BODY, fontSize=12, textColor=GREY)

story = []


def section(title):
    t = Table([[Paragraph(title, H1)]], colWidths=[170 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), INK),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(Spacer(1, 6))
    story.append(t)
    story.append(Spacer(1, 6))


def h2(t):
    story.append(Paragraph(t, H2))


def p(t):
    story.append(Paragraph(t, BODY))


def bullets(items):
    for it in items:
        story.append(Paragraph(f"• {it}", BULLET))
    story.append(Spacer(1, 4))


def callout(text, bg=GREENBG, fg=GREEN):
    t = Table([[Paragraph(text, ParagraphStyle("c", parent=CALL, textColor=fg))]],
              colWidths=[170 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("ROUNDEDCORNERS", [4, 4, 4, 4]),
    ]))
    story.append(t)
    story.append(Spacer(1, 6))


def datatable(rows, header=True, widths=None, align_right_last=True):
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    st = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    if header:
        st += [("BACKGROUND", (0, 0), (-1, 0), LIGHT),
               ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
               ("TEXTCOLOR", (0, 0), (-1, 0), ACCENT)]
    if align_right_last:
        st += [("ALIGN", (-1, 0), (-1, -1), "RIGHT")]
    t.setStyle(TableStyle(st))
    story.append(t)
    story.append(Spacer(1, 6))


# Barre de pourcentage façon "graphique" via tableau
def bar_rows(title, items):
    """items = [(label, pct, count)] -> tableau avec barre."""
    h2(title)
    rows = []
    for label, pct, count in items:
        filled = "█" * max(1, round(pct / 5))
        bar = Paragraph(f'<font color="#2563eb">{filled}</font>', SMALL)
        rows.append([Paragraph(label, BODY), bar, Paragraph(f"<b>{pct}%</b> ({count})", BODY)])
    t = Table(rows, colWidths=[70 * mm, 60 * mm, 40 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(t)
    story.append(Spacer(1, 6))


# ════════════════════════════════════════════════════════════════════════
# PAGE DE TITRE
# ════════════════════════════════════════════════════════════════════════
story.append(Spacer(1, 30 * mm))
story.append(Paragraph("Plateforme vidéo &amp; photo de rallye", TITLE))
story.append(Spacer(1, 4))
story.append(Paragraph("Rapport de la phase de préparation — étude de marché, "
                       "modèle économique &amp; architecture", SUB))
story.append(Spacer(1, 10))
story.append(HRFlowable(width="100%", thickness=2, color=ACCENT))
story.append(Spacer(1, 10))
story.append(Paragraph('« Devenir l\'e-WRC de la vidéo » — concept validé par '
                       '143 répondants', ParagraphStyle("q", parent=BODY, fontSize=12,
                       textColor=ACCENT2, fontName="Helvetica-Oblique")))
story.append(Spacer(1, 60 * mm))
story.append(Paragraph("Document interne · Juin 2026", SMALL))
story.append(PageBreak())

# ════════════════════════════════════════════════════════════════════════
# 1. SYNTHÈSE EXÉCUTIVE
# ════════════════════════════════════════════════════════════════════════
section("1. Synthèse exécutive")
p("Le projet consiste à transformer un savoir-faire existant — un moteur "
  "d'intelligence artificielle (YOLO + OCR) qui classe automatiquement les vidéos "
  "de rallye par numéro de voiture — en une <b>plateforme en ligne</b> où chaque "
  "pilote retrouve et achète ses vidéos et photos en tapant son numéro ou son nom.")
p("Un sondage de <b>143 répondants</b> issus du milieu rallye valide le concept de "
  "façon nette et stable. La demande est réelle (et non hypothétique), le prix "
  "envisagé dépasse le tarif actuel, et l'offre de départ est déjà en main via un "
  "vidéaste partenaire produisant ~570 montages/an.")
callout("VERDICT : feu vert. Demande validée, amorçage sécurisé (offre + clients "
        "déjà présents via le partenaire), marge positive dès le volume actuel. "
        "Le risque principal n'est plus la demande mais l'exécution technique et "
        "le recrutement progressif d'autres vidéastes/photographes.")

# ════════════════════════════════════════════════════════════════════════
# 2. MÉTHODOLOGIE
# ════════════════════════════════════════════════════════════════════════
section("2. Méthodologie du sondage")
bullets([
    "<b>143 réponses</b> collectées via un formulaire partagé par le vidéaste "
    "partenaire (story Instagram + diffusion dans le milieu).",
    "Population : pilotes (43%), copilotes (22%), équipes/assistance, "
    "spectateurs et photographes — soit le cœur de cible.",
    "Stabilité remarquable : les proportions n'ont quasiment pas bougé entre "
    "28, 48 et 143 réponses — signe que les tendances sont robustes, pas un "
    "artefact de petit échantillon.",
])
callout("Biais à garder en tête : l'échantillon provient en partie de la base "
        "existante du partenaire (clients déjà acquis et bienveillants). Les "
        "résultats valident donc surtout l'amorçage ; la conquête hors-réseau se "
        "mesurera sur le terrain au lancement.", bg=colors.HexColor("#fef3c7"), fg=AMBER)

# ════════════════════════════════════════════════════════════════════════
# 3. RÉSULTATS DÉTAILLÉS
# ════════════════════════════════════════════════════════════════════════
section("3. Résultats détaillés du sondage")

bar_rows("Fréquence de participation (rallyes / an)", [
    ("3 à 5", 50, 71), ("6 à 10", 28, 40), ("Plus de 10", 17, 24), ("1 à 2", 6, 8),
])
p("<b>95% font 3 rallyes ou plus par an</b> → clientèle récurrente, forte valeur "
  "vie client.")

bar_rows("As-tu déjà acheté une vidéo de toi ?", [
    ("Oui, régulièrement", 49, 70), ("Oui, une fois ou deux", 28, 40),
    ("Non, mais j'aimerais", 15, 22), ("Non, pas intéressé", 8, 11),
])
p("<b>77% ont déjà acheté</b>, +15% aimeraient → 92% de demande. Seuls 8% de "
  "réfractaires. La demande est <b>réelle, pas hypothétique</b>.")

bar_rows("Dépense actuelle par épreuve", [
    ("16-30 €", 30, 43), ("31-50 €", 29, 42), ("Plus de 50 €", 20, 28),
    ("0 €", 11, 16), ("1-15 €", 10, 14),
])
p("<b>79% dépensent 16 € ou plus</b>, et <b>49% dépensent 31 € ou plus</b> par "
  "épreuve. Pouvoir d'achat confirmé.")

bar_rows("Prix acceptable pour un montage complet", [
    ("16-25 €", 35, 50), ("5-15 €", 24, 35), ("26-40 €", 23, 33),
    ("Plus de 40 €", 9, 13), ("Ne paierait pas", 8, 12),
])
p("Médiane <b>16-25 €</b>, et <b>32% paieraient 26 € ou plus</b>. Le tarif moyen "
  "actuel du partenaire (~13 €) laisse donc une <b>marge de progression</b>.")

bar_rows("Ce qui compte le plus (choix multiples)", [
    ("La qualité du montage", 69, 99), ("Trouver MES passages", 43, 61),
    ("Le prix", 30, 43), ("La rapidité", 23, 33), ("Tout au même endroit", 23, 33),
])
p("<b>La qualité prime (69%), le prix n'arrive qu'en 3e (30%)</b> → marché "
  "<b>non</b> price-sensitive. Bon pour les marges.")

bar_rows("Intérêt pour un site « tape ton numéro → tes vidéos »", [
    ("Beaucoup", 71, 101), ("Plutôt oui", 29, 41), ("Pas du tout", 1, 1),
])
callout("100% d'avis positifs (1 seul « non » sur 143). Le concept central de la "
        "plateforme est validé de façon quasi unanime.")

bar_rows("Générer soi-même son montage en ligne (self-service)", [
    ("Oui, carrément", 44, 63), ("Oui, pourquoi pas", 34, 49),
    ("Préfère qu'on me le fasse", 17, 25), ("Indifférent", 4, 6),
])
p("<b>78% veulent le self-service</b>, mais <b>17% préfèrent un service fait main</b> "
  "→ proposer les deux (self-service + premium « on te le monte »).")

# ════════════════════════════════════════════════════════════════════════
# 4. CE QUI EST ACQUIS
# ════════════════════════════════════════════════════════════════════════
section("4. Ce qui est acquis (dé-risqué)")
datatable([
    ["Acquis", "Preuve"],
    ["Demande réelle", "77% achètent déjà, 92% intéressés, 8% réfractaires"],
    ["Concept central validé", "100% positifs sur la recherche par numéro"],
    ["Pouvoir d'achat", "79% dépensent 16 €+ ; 49% dépensent 31 €+"],
    ["Marge de prix", "Médiane 16-25 € > tarif actuel ~13 €"],
    ["Pas price-sensitive", "Qualité 69% >> prix 30%"],
    ["Clientèle récurrente", "95% font 3+ rallyes/an"],
    ["Amorçage sécurisé", "Partenaire = offre (570 montages/an) + base clients"],
], widths=[55 * mm, 115 * mm], align_right_last=False)

# ════════════════════════════════════════════════════════════════════════
# 5. INSIGHTS QUALITATIFS
# ════════════════════════════════════════════════════════════════════════
section("5. Insights qualitatifs (réponses libres)")
h2("Recherche par NOM, pas seulement par numéro")
p("Verbatim : « plutôt le nom des pilotes que le numéro car il change souvent ». "
  "Le numéro change d'un rallye à l'autre ; le nom est une clé durable. "
  "<b>Solution déjà prévue</b> : la liste des engagés (startlist) fournit la "
  "correspondance numéro ↔ nom, et alimente la recherche par nom + les bases "
  "d'une future API rallye.")
h2("Contenu contributif (spectateurs)")
p("Verbatim : « que vidéaste ET simple spectateur puissent mettre leurs vidéos ». "
  "Valide la fonctionnalité de contribution lambda avec modération.")
h2("Contact humain &amp; achat impulsif")
p("Verbatim : « un contact humain… on ne prévoit pas en amont d'acheter ». "
  "Deux enseignements : (1) capter l'acheteur <b>après la course</b> (QR au "
  "départ/arrivée, story du vidéaste), (2) conserver une option humaine "
  "(« on te le monte ») et un canal de contact.")

# ════════════════════════════════════════════════════════════════════════
# 6. MODÈLE ÉCONOMIQUE
# ════════════════════════════════════════════════════════════════════════
section("6. Modèle économique &amp; business plan")
h2("Principe")
bullets([
    "<b>Marketplace</b> : des vidéastes/photographes déposent leur contenu trié "
    "par numéro ; les pilotes achètent à l'unité ou en montage complet.",
    "<b>Paiement avant téléchargement</b> : le pilote sélectionne ses passages "
    "et paie ce panier en une seule transaction (protège le contenu et amortit "
    "les frais Stripe). Panier minimum pour éviter les micro-paiements.",
    "<b>Split automatique</b> via Stripe Connect : commission plateforme "
    "≈ 25% (soit ~0,50 € par passage à 2 €).",
    "<b>Sécurité du contenu</b> : aperçu = screenshot + label (spéciale / virage) ; "
    "fichier propre livré par URL signée expirante après paiement.",
])
h2("Données réelles du partenaire (2025)")
datatable([
    ["Indicateur", "Valeur"],
    ["Montages vendus", "570 / an"],
    ["Chiffre d'affaires", "7 362 €"],
    ["Passages vendus (estim.)", "~3 680 / an"],
    ["Potentiel déclaré", "x2 sans contrainte de temps"],
], widths=[90 * mm, 80 * mm])

h2("Projection de TES revenus (commission ~0,50 €/passage)")
datatable([
    ["Scénario", "Passages/an", "Revenu/an", "Revenu/mois"],
    ["Volume actuel du partenaire", "~3 680", "~1 840 €", "~153 €"],
    ["Partenaire x2 (potentiel)", "~7 360", "~3 680 €", "~307 €"],
    ["+ croissance hors-réseau", "↑", "potentiel", "potentiel"],
], widths=[58 * mm, 36 * mm, 38 * mm, 38 * mm])

h2("Coûts &amp; marge")
bullets([
    "<b>Démarrage 100% gratuit</b> : Vercel, Supabase, Cloudflare R2 (≤10 Go), "
    "Stripe (test) — domaine acheté seulement au lancement.",
    "Coûts d'infra estimés en production : <b>~60 à 95 €/mois</b> (année en cours, "
    "~3-4 To sur R2).",
    "<b>Marge nette positive dès le volume actuel</b> (~+80 €/mois), confortable à "
    "x2 (~+225 €/mois).",
])
callout("Point critique — l'archive 30 To : impossible à héberger en cloud premium "
        "(coûterait plus que les revenus). Le partenaire stocke sur disques durs "
        "externes (pas de NAS). Décision : archive « à la demande » (le disque est "
        "branché pour servir une épreuve précise), jamais en ligne permanente.",
        bg=colors.HexColor("#fef3c7"), fg=AMBER)

# ════════════════════════════════════════════════════════════════════════
# 7. ARCHITECTURE
# ════════════════════════════════════════════════════════════════════════
section("7. Architecture de la plateforme")
datatable([
    ["Couche", "Choix", "Pourquoi"],
    ["Front", "Next.js / Vercel", "SSR, SEO, gratuit au début"],
    ["BDD + Auth", "Supabase", "Catalogue, comptes, transactions"],
    ["Stockage vidéo", "Cloudflare R2", "Egress gratuit (clé pour la vidéo)"],
    ["Paiement", "Stripe Connect", "Split auto vidéaste / plateforme"],
    ["Traitement", "ffmpeg + moteur Apex", "Screenshots, montage, tri"],
], widths=[35 * mm, 45 * mm, 90 * mm], align_right_last=False)
h2("Rôles &amp; espaces")
bullets([
    "<b>Admin</b> (toi + partenaire) : créer un rallye, modérer, gérer modèles &amp; "
    "clients, tout faire.",
    "<b>Vidéaste/photographe</b> : déposer son contenu trié, le publier, vendre.",
    "<b>Client</b> : acheter, consulter (compte optionnel, achat invité possible).",
    "<b>Lambda</b> (spectateur) : peut soumettre du contenu, validé par un admin.",
])
h2("Atout d'amorçage")
p("L'application de tri (moteur Apex) sert d'<b>outil d'ingestion côté vidéaste</b> : "
  "il trie en local, vérifie le rangement, puis publie. Les deux produits "
  "s'emboîtent — pas de chicken-and-egg, car le partenaire apporte d'emblée "
  "l'offre <b>et</b> la demande.")

# ════════════════════════════════════════════════════════════════════════
# 8. PERSPECTIVES D'ÉVOLUTION
# ════════════════════════════════════════════════════════════════════════
section("8. Perspectives d'évolution")
bullets([
    "<b>Photos</b> : selon le partenaire, recruter des photographes est « un jeu "
    "d'enfant » → nouveau flux de revenu transactionnel + plus de contenu/SEO.",
    "<b>Recaps YouTube par rallye</b> : génèrent leur propre revenu publicitaire "
    "YouTube <b>et</b> ramènent du trafic vers le site.",
    "<b>« L'e-WRC de la vidéo »</b> (verbatim d'un répondant) : devenir un média de "
    "référence, pas une simple boutique.",
    "<b>Publicité / sponsoring</b> : viable seulement à fort trafic (≥150k pages/mois). "
    "À privilégier sur les pages gratuites (recaps, galeries, archive), JAMAIS sur "
    "le tunnel d'achat. Le sponsoring local battra l'AdSense générique.",
    "<b>API rallye</b> : sous-produit naturel des startlists accumulées (données "
    "légales et exclusives), pas un chantier dédié.",
    "<b>Abonnements</b> : prévus dans le modèle de comptes, activables plus tard.",
])

# ════════════════════════════════════════════════════════════════════════
# 9. ÉTAT D'AVANCEMENT
# ════════════════════════════════════════════════════════════════════════
section("9. État d'avancement actuel")
datatable([
    ["Chantier", "État"],
    ["Moteur Apex (YOLO11 réentraîné, mAP50 ~0,94)", "Fait / en validation"],
    ["Corrections moteur (panneaux, sponsors, lecture multi-chiffres)", "Fait"],
    ["App desktop : tri + écran de vérification du rangement", "Fait"],
    ["Parseur de liste des engagés (PDF / photo → CSV)", "Fait"],
    ["Front web : accueil, recherche par numéro, panier (mock)", "Fait"],
    ["Schéma base de données Supabase + comptes créés", "Fait"],
    ["Cloud (Supabase + R2) configuré", "En cours"],
    ["Publication (upload) + paiement Stripe", "À venir"],
    ["Montage en ligne, espaces &amp; rôles, archive", "À venir"],
], widths=[125 * mm, 45 * mm], align_right_last=False)

# ════════════════════════════════════════════════════════════════════════
# 10. RISQUES & PROCHAINES ÉTAPES
# ════════════════════════════════════════════════════════════════════════
section("10. Risques &amp; prochaines étapes")
h2("Risques principaux")
bullets([
    "<b>Conquête hors-réseau</b> non encore prouvée (à mesurer au lancement réel).",
    "<b>Côté offre</b> : recruter d'autres vidéastes au-delà du partenaire.",
    "<b>Exécution technique</b> : sécurité du contenu, robustesse de l'upload.",
    "<b>Archive 30 To</b> : à traiter en « à la demande » uniquement.",
])
h2("Prochaines étapes (priorité au 1er euro encaissé)")
bullets([
    "Finaliser le cloud (Supabase + R2) et brancher la publication depuis l'app.",
    "Recherche par <b>nom</b> en plus du numéro (via startlists).",
    "Checkout Stripe Connect + livraison protégée → <b>MVP encaissable</b>.",
    "Lancer sur 1 rallye du partenaire, mesurer la conversion réelle.",
    "Étendre : montage en ligne, photos, recaps YouTube.",
])
callout("Conclusion : la phase de préparation a transformé une intuition en un "
        "projet validé par la donnée. La demande est avérée, le modèle est "
        "rentable dès le départ, l'architecture est posée. Le cap : exécuter le "
        "MVP encaissable, puis construire le média « e-WRC de la vidéo ».")

story.append(Spacer(1, 8))
story.append(Paragraph("Rapport généré automatiquement — synthèse de la phase de "
             "préparation (étude de marché, modèle économique, architecture).", SMALL))


def footer(canvas, doc):
    canvas.saveState()
    canvas.setStrokeColor(LINE)
    canvas.line(20 * mm, 15 * mm, 190 * mm, 15 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(GREY)
    canvas.drawString(20 * mm, 10 * mm, "Projet plateforme rallye — rapport de préparation")
    canvas.drawRightString(190 * mm, 10 * mm, "Page %d" % doc.page)
    canvas.restoreState()


doc = SimpleDocTemplate(OUT, pagesize=A4, topMargin=18 * mm, bottomMargin=20 * mm,
                        leftMargin=20 * mm, rightMargin=20 * mm,
                        title="Rapport projet rallye", author="Synthèse préparation")
doc.build(story, onFirstPage=footer, onLaterPages=footer)
print("PDF généré :", OUT)
