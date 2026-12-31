#!/usr/bin/env python3
"""Génère meds.json à partir des fichiers officiels de la BDPM.

Usage : python3 outils/generer_meds.py CIS_bdpm.txt CIS_COMPO_bdpm.txt meds.json [sortie.json]

Le troisième argument est la base actuelle : les libellés DCI déjà en place sont
conservés pour les spécialités inchangées, les autres sont calculés. Un bilan
(ajouts, retraits) est affiché ; rien n'est écrit si la nouvelle base paraît incomplète.
"""
import json, re, sys, unicodedata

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


def sans_parentheses(s):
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


MINERAUX = r"(sodium|potassium|calcium|magnesium|aluminium|fer|zinc|lithium|argent|cuivre|manganese|ammonium|titane|bismuth)"
PREFIXE = re.compile(r"^(mono|di|tri|hemi)?(chlorhydrate|sulfate|maleate|fumarate|tartrate|citrate|phosphate|acetate"
                     r"|mesilate|besilate|bromhydrate|bromure|chlorure|succinate|nitrate)s? d(e |')(?!" + MINERAUX + ")")
SUFFIXE = re.compile(r"( (base|anhydre|sodique|disodique|calcique|potassique|(mono|di|tri|hemi)hydrate))+$")


def sans_sel(s):
    """« Chlorhydrate de clonidine » -> « clonidine », sans toucher aux sels minéraux (chlorure de sodium...)."""
    n = norm(s)
    if len(n) != len(s):
        return s
    m = PREFIXE.match(n)
    if m:
        s, n = s[m.end():], n[m.end():]
    m = SUFFIXE.search(n)
    return s[:m.start()] if m and m.start() else s


def libelle(nom, subs):
    if not subs or len(subs) > MAX_SUBST:
        return ""
    subs = [sans_sel(s) for s in subs]
    n = norm(nom)
    def citee(s):
        mots = [m for m in re.findall(r"[a-z0-9]+", norm(s)) if len(m) > 3 and m not in SELS]
        return norm(s) in n or bool(mots and mots[0] in n)
    if all(citee(s) for s in subs):
        return nom  # générique : la DCI est déjà dans le nom
    dci = " + ".join(s.lower() for s in subs)
    dci = dci[:1].upper() + dci[1:]
    m = re.match(r"(.*?)(\s+\d.*|,.*)$", nom)
    marque, reste = (m.group(1), m.group(2)) if m else (nom, "")
    return f"{dci}{reste} ({marque})"


def main():
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    cis = lire(sys.argv[1], 7)
    compo = substances(lire(sys.argv[2], 8))
    ancienne = json.load(open(sys.argv[3], encoding="utf-8"))
    connus = {}
    for nom, lib in ancienne:
        connus.setdefault(cle(nom), []).append((nom, lib))
    base = []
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
        base.append([nom, lib])
    base.sort(key=lambda x: x[0])

    a, b = {cle(x[0]): x[0] for x in ancienne}, {cle(x[0]): x[0] for x in base}
    ajouts, retraits = sorted(b[k] for k in b.keys() - a.keys()), sorted(a[k] for k in a.keys() - b.keys())
    print(f"Ancienne : {len(ancienne)}  Nouvelle : {len(base)}  Noms ajoutés : {len(ajouts)}  Noms retirés : {len(retraits)}")
    if len(base) < 0.95 * len(ancienne) or len(retraits) > 0.05 * len(a):
        sys.exit("ARRÊT : trop de spécialités ont disparu, fichier sans doute incomplet. Rien n'a été écrit.")
    sortie = sys.argv[4] if len(sys.argv) == 5 else sys.argv[3]
    with open(sortie, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in base) + "\n]\n")


if __name__ == "__main__":
    main()
