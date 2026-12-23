"""French search words -> what the Met calls it ("épée" finds swords). Written without accents, singular.
Left out on purpose: words that mean something else in English or in a name (robe, tour, bol, crane, or, carte, lance, famille rose, Pierre)."""

TABLE = """
chat: cat | chien: dog | cheval: horse | chevaux: horse | oiseau: bird | poisson: fish | lapin: rabbit | singe: monkey | ours: bear
tigre: tiger | aigle: eagle | chouette: owl | hibou: owl | hiboux: owl | canard: duck | coq: rooster | papillon: butterfly
abeille: bee | vache: cow | taureau: bull | mouton: sheep | cerf: deer | loup: wolf | renard: fox | souris: mouse | grenouille: frog | tortue: turtle
fleur: flower | arbre: tree | feuille: leaf | pomme: apple | raisin: grape | jardin: garden | foret: forest | paysage: landscape
montagne: mountain | riviere: river | mer: sea | vague: wave | plage: beach | ile: island | lune: moon | soleil: sun | etoile: star | ciel: sky | nuage: cloud
nuit: night | neige: snow | pluie: rain | hiver: winter | printemps: spring | automne: autumn | ete: summer
femme: woman women | homme: man men | enfant: child children | fille: girl | garcon: boy | mere: mother | pere: father
roi: king | reine: queen | empereur: emperor | princesse: princess | chevalier: knight | soldat: soldier | guerrier: warrior | danseuse: dancer
dieu: god | deesse: goddess | ange: angel | vierge: virgin | diable: devil | sirene: mermaid | licorne: unicorn | fantome: ghost
epee: sword | armure: armor | casque: helmet | bouclier: shield | couteau: knife | poignard: dagger | hache: axe | fusil: gun rifle | pistolet: pistol
arc: bow | fleche: arrow | guerre: war | bataille: battle
bijou: jewelry | bijoux: jewelry | bague: ring | collier: necklace | couronne: crown | pendentif: pendant | broche: brooch
masque: mask | chapeau: hat | chaussure: shoe | gant: glove | eventail: fan | manteau: coat | chemise: shirt | jupe: skirt | dentelle: lace | broderie: embroidery
tapis: carpet rug | tapisserie: tapestry | tissu: textile | meuble: furniture | chaise: chair | fauteuil: armchair | lit: bed | horloge: clock | montre: watch | miroir: mirror
lampe: lamp | bougie: candle | cuiller: spoon | cuillere: spoon | fourchette: fork | tasse: cup | assiette: plate | bouteille: bottle | verre: glass | boite: box | cle: key
tableau: painting | tableaux: painting | peinture: painting | dessin: drawing | gravure: engraving | estampe: print | photographie: photograph | affiche: poster
livre: book | lettre: letter | autoportrait: self-portrait | nu: nude | tombe: tomb | cercueil: coffin | momie: mummy
musique: music | guitare: guitar | violon: violin | tambour: drum | trompette: trumpet | harpe: harp | danse: dance | jeu: game | jeux: game | echecs: chess | jouet: toy | poupee: doll
maison: house | eglise: church | chateau: castle | pont: bridge | rue: street | ville: city | bateau: boat ship | navire: ship | voiture: carriage
argent: silver | bois: wood | marbre: marble | ivoire: ivory | soie: silk | laine: wool | cuir: leather | porcelaine: porcelain | ceramique: ceramic
bleu(e): blue | rouge: red | vert(e): green | jaune: yellow | noir(e): black
japon: japan | japonais(e): japan japanese | chine: china | chinois(e): china chinese | inde: india | indien(ne): india indian | coree: korea | coreen(ne): korea korean
egypte: egypt egyptian | egyptien(ne): egyptian | grece: greek | grec: greek | grecque: greek | romain(e): roman | perse: persian iran | afrique: africa african | africain(e): africa african
francais(e): french | italie: italy italian | italien(ne): italian | espagne: spain spanish | espagnol(e): spanish | allemagne: germany german | allemand(e): german
angleterre: british english | anglais(e): british english | hollandais(e): dutch | flamand(e): flemish | americain(e): american | mexique: mexico mexican | perou: peru peruvian
"""

FRENCH = {}
for entry in TABLE.strip().replace("\n", "|").split("|"):
    word, means = entry.strip().split(": ")
    word, _, feminine = word.rstrip(")").partition("(")  # "italien(ne)": italien and italienne
    FRENCH[word] = FRENCH[word + feminine] = means.split()


def in_english(word):
    """The English words for a French one (small letters, no accents), or []: "epees" -> ["sword"]."""
    return FRENCH.get(word) or FRENCH.get(word[:-1] if word.endswith(("s", "x")) else "", [])
