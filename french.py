"""French search words -> what the Met calls it ("épée" finds swords). Written without accents, singular.
Left out on purpose: words that mean something else in English or in a name (robe, tour, bol, crane, or, carte, lance, famille rose, Pierre, Doré, Le Brun, Frères,
La Fontaine, Nez Percé, pain, main, grand, armoire, chasse: a reliquary, tête: tête-à-tête)."""

import re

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
arc: bow | fleche: arrow | guerre: war | bataille: battle | naval(e): naval | persan(e): persian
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
squelette: skeleton | sorcier(e): witch wizard | sorciere: witch | monstre: monster | geant(e): giant | fee: fairy | pretre: priest | moine: monk
religieuse: nun | croix: cross | paradis: paradise | enfer: hell
samourai: samurai | pharaon: pharaoh | sarcophage: sarcophagus | pyramide: pyramid | hieroglyphe: hieroglyph | scarabee: scarab | obelisque: obelisk
tombeau: tomb | tombeaux: tomb | bouddha: buddha | gladiateur: gladiator | centaure: centaur | meduse: medusa
bebe: baby infant | baiser: kiss | bain: bath | baigneuse: bather | mariage: marriage wedding | mariee: bride | soeur: sister
jumeaux: twins | pecheur: fisherman | chasseur: hunter | paysan(ne): peasant | musicien(ne): musician
acteur: actor | actrice: actress | peintre: painter | marin: sailor | bourreau: executioner
tournesol: sunflower | cerisier: cherry | cerise: cherry | lys: lily | nenuphar: water-lily lily | pivoine: peony | tulipe: tulip | oeillet: carnation
champignon: mushroom | poire: pear | peche: peach fishing | citron: lemon | fraise: strawberry | noix: walnut | ble: wheat | cypres: cypress | chene: oak
sapin: fir | palmier: palm | bambou: bamboo | olivier: olive | vigne: vine
araignee: spider | fourmi: ant | mouche: fly | libellule: dragonfly | escargot: snail | crabe: crab | homard: lobster | crevette: shrimp | baleine: whale
dauphin: dolphin | requin: shark | pieuvre: octopus | carpe: carp | cygne: swan | oie: goose | poule: hen | paon: peacock | perroquet: parrot
corbeau: crow raven | corbeaux: crow raven | faucon: falcon hawk | cochon: pig | sanglier: boar | chevre: goat | ane: donkey | chameau: camel
girafe: giraffe | ecureuil: squirrel | herisson: hedgehog | lievre: hare | crapaud: toad | lezard: lizard | lionne: lioness
theiere: teapot | cafetiere: coffeepot | sucrier: sugar | saliere: saltcellar | bougeoir: candlestick | cruche: jug | gobelet: beaker | casserole: pan
panier: basket | parfum: perfume | tabatiere: snuffbox | peigne: comb | bourse: purse | parapluie: umbrella | ombrelle: parasol
lunettes: spectacles eyeglasses | boucle: buckle earring | perle: pearl | diamant: diamond | emeraude: emerald | rubis: ruby | bottes: boots
chaussette: sock | ceinture: belt | cravate: necktie | mouchoir: handkerchief | foulard: scarf
tabouret: stool | tiroir: drawer | berceau: cradle | berceaux: cradle | escalier: staircase | fenetre: window | porte: door
cheminee: fireplace chimneypiece | vitrail: stained-glass | vitraux: stained-glass | colonne: column | fontaines: fountain | buste: bust
mosaique: mosaic | fresque: fresco | aquarelle: watercolor | huile: oil | encre: ink | plume: feather | manuscrit: manuscript | timbre: stamp
monnaie: coin | medaille: medal
cathedrale: cathedral | chapelle: chapel | moulin: mill | ferme: farm | auberge: inn | theatre: theater | cirque: circus | gare: station | usine: factory
phare: lighthouse | palais: palace | ruine: ruin | lac: lake | cascade: waterfall | falaise: cliff | grotte: cave grotto | volcan: volcano
tempete: storm | orage: storm | brouillard: fog | feu: fire | incendie: fire | eau: water | glace: ice | ombre: shadow | matin: morning | soir: evening
aube: dawn | hirondelle: swallow | comete: comet | naufrage: shipwreck
cloche: bell | orgue: organ | orchestre: orchestra | chanson: song | jongleur: juggler | cartes: cards | balle: ball | balancoire: swing
arbalete: crossbow | selle: saddle | eperon: spur | etrier: stirrup | drapeau: flag | drapeaux: flag | sabre: saber | esclave: slave | paix: peace
mort(e): dead death | coeur: heart | oeil: eye | yeux: eyes | cheveux: hair | visage: face | pied: foot feet | oeuf: egg | fromage: cheese
gateau: cake | gateaux: cake | sucre: sugar | vin: wine | biere: beer | moisson: harvest | repas: meal
ancien(ne): ancient | grande: great large | petit(e): small little | vieux: old | vieille: old | blanc: white | gris(e): gray
assis(e): seated | turc: turkish | turque: turkish | russe: russian | tibetain(e): tibetan | islamique: islamic | cuivre: copper | fer: iron
acier: steel | etain: pewter tin | plomb: lead | terre: earthenware terracotta | cristal: crystal | coton: cotton | velours: velvet | papier: paper
laque: lacquer
noe: noah | moise: moses | cleopatre: cleopatra | hercule: hercules | apotre: apostle | nativite: nativity | noel: christmas | annonciation: annunciation
cene: last-supper | berger: shepherd | doree: gilt gilded | vendange: harvest | boeuf: ox cow | blanches: white
gothique: gothic | jeune: young | champ: field | caravage: caravaggio | titien: titian
"""

# what the words don't mean one by one; a space stands for a hyphen too
PHRASES = {
    "natures? mortes?": "still life", "couchers? de soleil": "sunset", "levers? de soleil": "sunrise", "clair de lune": "moonlight",
    "bords? de mer": "shore", "moyen age": "medieval", "tetes? de mort": "skull", "tetes? (?=d)": "head ", "arc en ciel": "rainbow", "cerfs? volants?": "kite",
    "chauves? souris": "bats", "champs? de ble": "wheat field", "feux? d'artifice": "fireworks", "boites? a musique": "music box",
    "jeux? d'echecs": "chess", "cartes? a jouer": "playing cards", "boucles? d'oreilles?": "earring", "sacs? a main": "purse",
    "scenes? de chasse": "hunting scene", "chasses? aux?": "hunting", "huiles? sur toile": "oil on canvas", "papiers? peints?": "wallpaper",
    "chemins? de fer": "railroad", "tour eiffel": "eiffel tower", "michel ange": "michelangelo", "leonard de vinci": "leonardo da vinci",
    "robes? de mariees?": "wedding dress", "nympheas?": "water lilies", "femmes? nues?": "female nude",
}
PHRASE = re.compile("|".join(rf"\b({french.replace(' ', '[ -]+')})\b" for french in PHRASES))

FRENCH = {}
for entry in TABLE.strip().replace("\n", "|").split("|"):
    word, means = entry.strip().split(": ")
    word, _, feminine = word.rstrip(")").partition("(")  # "italien(ne)": italien and italienne
    FRENCH[word] = FRENCH[word + feminine] = means.split()


def phrases_in_english(text):
    """The same search (small letters, no accents) with its French phrases in English: "nature morte" is a still life."""
    return PHRASE.sub(lambda found: list(PHRASES.values())[found.lastindex - 1], text.replace("\u2019", "'"))


def in_english(word):
    """The English words for a French one (small letters, no accents), or []: "epees" -> ["sword"]."""
    word = word.replace("œ", "oe")
    return FRENCH.get(word) or FRENCH.get(word[:-1] if word.endswith(("s", "x")) else "", [])
