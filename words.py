"""The word of the day: (English, French). The day gives the place in the list, so a change here changes the past days too:
add new ones only if that doesn't matter. Its length must not be a multiple of 37 (see word_of)."""
from datetime import date

WORDS = (
    ("threshold", "seuil"), ("salt", "sel"), ("lantern", "lanterne"), ("echo", "écho"), ("harbour", "port"), ("dust", "poussière"),
    ("thread", "fil"), ("window", "fenêtre"), ("tide", "marée"), ("whisper", "murmure"), ("root", "racine"), ("mirror", "miroir"),
    ("ash", "cendre"), ("bridge", "pont"), ("feather", "plume"), ("hunger", "faim"), ("dawn", "aube"), ("stone", "pierre"),
    ("letter", "lettre"), ("orchard", "verger"), ("shadow", "ombre"), ("bread", "pain"), ("key", "clé"), ("fog", "brume"),
    ("drum", "tambour"), ("island", "île"), ("silence", "silence"), ("honey", "miel"), ("mask", "masque"), ("rain", "pluie"),
    ("ladder", "échelle"), ("glass", "verre"), ("wolf", "loup"), ("garden", "jardin"), ("scar", "cicatrice"), ("candle", "bougie"),
    ("map", "carte"), ("snow", "neige"), ("knot", "nœud"), ("bell", "cloche"), ("fever", "fièvre"), ("river", "rivière"),
    ("crown", "couronne"), ("moth", "papillon de nuit"), ("distance", "distance"), ("well", "puits"), ("gold", "or"), ("nest", "nid"),
    ("storm", "orage"), ("needle", "aiguille"), ("promise", "promesse"), ("horse", "cheval"), ("blue", "bleu"), ("smoke", "fumée"),
    ("door", "porte"), ("moss", "mousse"), ("song", "chanson"), ("iron", "fer"), ("moon", "lune"), ("hands", "mains"),
    ("sail", "voile"), ("fruit", "fruit"), ("ruin", "ruine"), ("sleep", "sommeil"), ("fire", "feu"), ("market", "marché"),
    ("shell", "coquillage"), ("winter", "hiver"), ("bone", "os"), ("ribbon", "ruban"), ("desert", "désert"), ("secret", "secret"),
    ("clock", "horloge"), ("field", "champ"), ("wing", "aile"), ("ink", "encre"), ("stranger", "inconnu"), ("star", "étoile"),
    ("road", "route"), ("table", "table"), ("wave", "vague"), ("gate", "portail"), ("childhood", "enfance"), ("tree", "arbre"),
    ("name", "nom"), ("breath", "souffle"), ("clay", "argile"), ("light", "lumière"), ("dance", "danse"), ("cloud", "nuage"),
    ("absence", "absence"), ("seed", "graine"), ("staircase", "escalier"), ("noon", "midi"), ("perfume", "parfum"), ("return", "retour"),
    ("cage", "cage"))


def word_of(day):
    """The word of a day "2027-01-01": each comes once before any comes back."""
    en, fr = WORDS[date.fromisoformat(day).toordinal() * 37 % len(WORDS)]
    return {"en": en, "fr": fr}
