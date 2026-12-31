#!/usr/bin/env python3
"""Génère meds.json à partir des fichiers officiels de la BDPM.

Usage : python3 outils/generer_meds.py CIS_bdpm.txt CIS_COMPO_bdpm.txt meds.json [sortie.json]

Le troisième argument est la base actuelle : les libellés DCI déjà en place sont
conservés pour les spécialités inchangées, les autres sont calculés. Un bilan
(ajouts, retraits) est affiché ; rien n'est écrit si la nouvelle base paraît incomplète.
"""
import itertools, json, math, re, sys, unicodedata

MAX_SUBST = 4  # au-delà, pas de libellé DCI (homéopathie, nutrition, vaccins à nombreuses valences)


def lire(chemin, mini):
    brut = open(chemin, "rb").read()
    try:
        texte = brut.decode("utf-8")
    except UnicodeDecodeError:
        texte = brut.decode("cp1252")
    lignes = [[c.strip() for c in l.split("\t")] for l in texte.splitlines() if l.strip()]
    courtes = [l for l in lignes if len(l) < mini]
    if courtes:
        sys.exit(f"{chemin} : {len(courtes)} lignes illisibles, par exemple {courtes[0]!r}")
    return lignes


def norm(s):
    s = unicodedata.normalize("NFD", s.replace("œ", "oe").replace("Œ", "OE"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def cle(nom):
    """Clé de comparaison : ignore espaces, apostrophes et accents."""
    return re.sub(r"[^a-z0-9,/%+.]", "", norm(nom))


MINERAUX = r"(sodium|potassium|calcium|magnesium|aluminium|fer|zinc|lithium|argent|cuivre|manganese|ammonium|titane|bismuth)"
INVERSE = re.compile(r"^(\S+) \(([^()]*? (?:de|d')|fluorure)\)", re.I)


def sans_parentheses(s):
    m = INVERSE.match(s)  # « SODIUM (VALPROATE DE) » -> « VALPROATE DE SODIUM »
    if m and re.fullmatch(MINERAUX + "|stanneux", norm(m.group(1))):
        lien = "" if m.group(2).endswith("'") else " "
        s = m.group(2) + lien + m.group(1) + s[m.end():]
    s = re.sub(r",? solution de$", "", s, flags=re.I)
    avant = None
    while avant != s:
        avant, s = s, re.sub(r"\s*\([^()]*\)", "", s)
    return re.sub(r"\s+", " ", s).strip(" ,")


def substances(lignes):
    """Par spécialité : fraction thérapeutique (FT) si elle existe, sinon substance active (SA)."""
    par_cis = {}
    for l in lignes:
        par_cis.setdefault(l[0], []).append((l[7], l[6], sans_parentheses(l[3])))
    res = {}
    for cis, subs in par_cis.items():
        avec_ft = {liaison for liaison, nature, _ in subs if nature == "FT"}
        noms = [n for liaison, nature, n in subs if n and (nature == "FT" or liaison not in avec_ft)]
        res[cis] = list(dict.fromkeys(noms))
    return res


SELS = {"acide", "chlorhydrate", "sulfate", "sodium", "sodique", "potassium", "calcium", "magnesium",
        "maleate", "fumarate", "tartrate", "citrate", "phosphate", "acetate", "mesilate", "besilate",
        "bromhydrate", "succinate", "nitrate", "anhydre", "monohydrate", "dihydrate", "base"}


PREFIXE = re.compile(r"^(mono|di|tri|hemi)?(chlorhydrate|sulfate|maleate|fumarate|tartrate|citrate|phosphate|acetate"
                     r"|mesilate|besilate|bromhydrate|bromure|chlorure|succinate|nitrate)s? d(e |')(?!" + MINERAUX + ")")
SUFFIXE = re.compile(r"( (base|anhydre|sodique|disodique|calcique|potassique|(mono|di|tri|tetra|penta|hexa|hepta|nona|hemi)hydrate))+$")


def sans_sel(s):
    """« Chlorhydrate de clonidine » -> « clonidine », sans toucher aux sels minéraux (chlorure de sodium...)."""
    n = norm(s)
    if len(n) != len(s):
        return s
    m = PREFIXE.match(n)
    if m:
        s, n = s[m.end():], n[m.end():]
    m = None if n.startswith("phosphate ") else SUFFIXE.search(n)
    return s[:m.start()] if m and m.start() else s


def partie_dci(nom, lib):
    """Début du libellé, avant le dosage ou la forme repris du nom."""
    m = re.match(r"(.*?)(\s+\(?\d.*|,.*)$", nom)
    return lib[:lib.index(m.group(2))] if m and m.group(2) in lib else lib


def fautif(nom, lib, subs):
    """Libellé dont une DCI est tronquée (« Valproate de ») ou réduite au minéral (« Sodium » pour chlorure de sodium)."""
    if not lib or lib == nom or not subs:
        return False
    exactes = {norm(s) for s in subs}
    for c in partie_dci(nom, lib).split(" + "):
        n = norm(c)
        if n in exactes:
            continue
        if re.search(r"\b(de|d'|du|des|la)$|\bsolution de\b", n) or n.count("(") != n.count(")"):
            return True
        if re.match(MINERAUX + r"( \w+hydrate)?$", n):
            return True
    return False


# Noms dont le dosage est exprimé en élément (fluor, magnésium, sélénium) et non en sel.
MANUELS = [
    (r"^MAGNE B6 48 mg/5 mg", "Magnésium + pyridoxine"),
    (r"^MAGINJECTABLE", "Magnésium"),
    (r"^SELENIUM INJECTABLE", "Sélénium sous forme de sélénite de sodium"),
    # Ordre des DCI relu à la main : la composition officielle ne permet pas de le déduire.
    (r"^KALETRA \(80", "Lopinavir + ritonavir"),
    (r"^PERGOVERIS \(", "Follitropine alfa + lutropine alfa"),
    (r"^(CALCIDOSE|CALCIPRAT|FIXICAL) VITAMINE D3", "Calcium élément + cholécalciférol"),
    (r"^MYDRANE", "Tropicamide + phényléphrine + lidocaïne"),
    (r"^DUODOPA", "Lévodopa + carbidopa"),
    (r"^(NUVARING|ETORING) 15 microgrammes/120", "Éthinylestradiol + étonogestrel"),
    (r"^EVRA 203", "Norelgestromine + éthinylestradiol"),
    (r"^SEPTANEST 40", "Articaïne + adrénaline"),
    (r"^AMYLMETACRESOL/ALCOOL DICHLOROBENZYLIQUE/LIDOCAINE", "Amylmétacrésol + alcool dichloro-2,4 benzylique + lidocaïne"),
    (r"^FLUODONTYL", "Fluor sous forme de fluorure de sodium"),
    (r"^FLUO(CARIL BI.FLUORE|GEL)", "Fluor sous forme de fluorure de sodium et de monofluorophosphate de sodium"),
]
UNITES = {"g": 1000, "mg": 1, "microgramme": 1e-3, "microgrammes": 1e-3}
VALEUR = r"(\d[\d ]*(?:,\d+)?)\s*(microgrammes?|mg|g|ui)?(?![a-z0-9])"


def dosages(texte):
    """Suite « a/b(/c) » du nom, en mg : [(valeur, unité UI ?), ...]."""
    m = re.search(VALEUR + r"(\s*/\s*" + VALEUR + ")+", norm(texte).replace("u.i.", "ui"))
    if not m:
        return []
    paires = [re.search(VALEUR, x).groups() for x in m.group(0).split("/")]
    unites = [u for _, u in paires]
    for i in range(len(unites) - 2, -1, -1):
        unites[i] = unites[i] or unites[i + 1]
    return [(float(v.replace(" ", "").replace(",", ".")) * UNITES.get(u, 1), u == "ui") for (v, _), u in zip(paires, unites)]


def mots(s):
    return {m for m in re.findall(r"[a-z0-9]+", norm(s)) if len(m) > 2 and m not in SELS | {"des", "les"}} or set(re.findall(r"[a-z0-9]+", norm(s)))


def ordonner(nom, dcis, lignes):
    """Remet les DCI dans l'ordre des dosages du nom. Renvoie (ordre, sûr ?)."""
    dos = dosages(nom)
    if len(dcis) < 2 or len(dos) != len(dcis) or len(set(dos)) != len(dos):
        return dcis, True
    groupes = {}
    for l in lignes:
        groupes.setdefault(l[7], []).append(l)
    def valeurs(dci):
        cands = [(len(mots(dci) & mots(sans_parentheses(l[3]))) / len(mots(dci) | mots(sans_parentheses(l[3]))), k)
                 for k, g in groupes.items() for l in g]
        k = max(cands)[1]
        res = []
        for l in groupes[k]:
            m = re.match(VALEUR, norm(l[4]).replace("u.i.", "ui"))
            if m:
                res.append((float(m.group(1).replace(" ", "").replace(",", ".")) * UNITES.get(m.group(2), 1), m.group(2) == "ui"))
        return res
    vals = {d: valeurs(d) for d in dcis}
    def cout(perm):
        return sum(min([1.0] + [abs(math.log(v / x)) for v, ui in vals[d] if ui == xui and v and x]) for d, (x, xui) in zip(perm, dos))
    def ecart(perm):
        """Dispersion des rapports composition/nom : repère une erreur d'échelle (« par g », « pour 100 mL »)."""
        choix = [[math.log(v / x) for v, ui in vals[d] if ui == xui and v and x] for d, (x, xui) in zip(perm, dos)]
        if not all(choix):
            return 0
        return min(max(c) - min(c) for c in itertools.product(*choix))
    classes = sorted(itertools.permutations(dcis), key=lambda q: (cout(q), list(q) != dcis))
    sur = cout(classes[1]) - cout(classes[0]) >= 0.3 and ecart(classes[0]) <= ecart(tuple(dcis)) + 0.01
    return (list(classes[0]) if sur else dcis), sur


def reprendre_ordre(anciennes, nouvelles):
    """Garde l'ordre des DCI de l'ancien libellé (le dosage du nom peut ne porter que sur la dernière)."""
    def rang(n):
        t = set(re.findall(r"[a-z0-9]{4,}", norm(n)))
        notes = [(len(t & set(re.findall(r"[a-z0-9]{4,}", norm(a)))), -i) for i, a in enumerate(anciennes)]
        meilleur = max(notes)
        return -meilleur[1] if meilleur[0] else -1
    return sorted(nouvelles, key=rang)


def libelle(nom, subs, maxi=MAX_SUBST, ordre=None):
    if not subs or len(subs) > maxi:
        return ""
    subs = [sans_sel(s) for s in subs]
    n = norm(nom)
    def citee(s):
        mots = [m for m in re.findall(r"[a-z0-9]+", norm(s)) if len(m) > 3 and m not in SELS]
        return norm(s) in n or bool(mots and mots[0] in n)
    if all(citee(s) for s in subs):
        return nom  # générique : la DCI est déjà dans le nom
    if ordre:
        subs = ordre(subs)
    dci = " + ".join(s.lower() for s in subs)
    dci = dci[:1].upper() + dci[1:]
    m = re.match(r"(.*?)(\s+\(?\d.*|,.*)$", nom)
    marque, reste = (m.group(1), m.group(2)) if m else (nom, "")
    n_reste = re.match(r"\s+(\d+)(?= )", reste)
    if n_reste and any(n_reste.group(1) in s.split() for s in subs):
        reste = reste[n_reste.end():]  # « macrogol 3350 3350 »
    if marque.endswith(" G"):  # « G 5 » : le chiffre est la teneur en glucose
        subs = sorted(subs, key=lambda s: norm(s).startswith("glucose"))
        dci = " + ".join(s.lower() for s in subs)
        dci = dci[:1].upper() + dci[1:]
    return f"{dci}{reste} ({marque})"


def main():
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    cis = lire(sys.argv[1], 7)
    brut = lire(sys.argv[2], 8)
    compo, lignes_compo = substances(brut), {}
    for l in brut:
        lignes_compo.setdefault(l[0], []).append(l)
    ancienne = json.load(open(sys.argv[3], encoding="utf-8"))
    connus = {}
    for nom, lib in ancienne:
        connus.setdefault(cle(nom), []).append((nom, lib))
    base, corriges, remis, incertains = [], [], [], []
    for l in cis:
        if norm(l[6]) != "commercialisee" or norm(l[5]).startswith("enreg homeo"):
            continue  # les dilutions homéopathiques à la carte noieraient la recherche
        nom = re.sub(r"\s+", " ", l[1].replace("’", "'"))
        dispo = connus.get(cle(nom), [])
        ancien_nom, ancien_lib = (dispo.pop(0) if len(dispo) > 1 else dispo[0]) if dispo else (None, None)
        if ancien_nom == nom:
            lib = ancien_lib
        elif ancien_nom is not None and ancien_lib == ancien_nom:
            lib = nom
        else:
            lib = libelle(nom, compo.get(l[0], []))
        subs = compo.get(l[0], [])
        if fautif(nom, lib, subs):
            avant = partie_dci(nom, lib).split(" + ")
            corrige = libelle(nom, subs, 99, lambda x: reprendre_ordre(avant, x))
            corriges.append((nom, lib, corrige))
            lib = corrige
        if lib and lib != nom:
            dci = partie_dci(nom, lib)
            manuel = next((t for motif, t in MANUELS if re.match(motif, nom)), None)
            if manuel:
                m = re.match(r"(.*?)(\s+\(?\d.*|,.*)$", nom)
                base.append([nom, f"{manuel}{m.group(2)} ({m.group(1)})"])
                continue
            dcis = dci.split(" + ")
            tri, sur = ordonner(nom, [norm(d) for d in dcis], lignes_compo.get(l[0], []))
            if not sur:
                incertains.append((nom, dci))
            elif tri != [norm(d) for d in dcis]:
                texte = " + ".join(dcis[[norm(d) for d in dcis].index(t)].lower() for t in tri)
                nouveau = texte[:1].upper() + texte[1:] + lib[len(dci):]
                remis.append((nom, lib, nouveau))
                lib = nouveau
        base.append([nom, lib])
    base.sort(key=lambda x: x[0])

    a, b = {cle(x[0]): x[0] for x in ancienne}, {cle(x[0]): x[0] for x in base}
    ajouts, retraits = sorted(b[k] for k in b.keys() - a.keys()), sorted(a[k] for k in a.keys() - b.keys())
    print(f"Ancienne : {len(ancienne)}  Nouvelle : {len(base)}  Noms ajoutés : {len(ajouts)}  Noms retirés : {len(retraits)}")
    print(f"Libellés DCI tronqués corrigés : {len(corriges)}  DCI remises dans l'ordre des dosages : {len(remis)}")
    for nom, dci in incertains:
        print(f"  Ordre à vérifier à la main : {nom} | {dci}")
    if len(base) < 0.95 * len(ancienne) or len(retraits) > 0.05 * len(a):
        sys.exit("ARRÊT : trop de spécialités ont disparu, fichier sans doute incomplet. Rien n'a été écrit.")
    sortie = sys.argv[4] if len(sys.argv) == 5 else sys.argv[3]
    with open(sortie, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in base) + "\n]\n")


if __name__ == "__main__":
    main()
