"""A short paragraph that explains a work, for all 260,000 of them: the Met's free data has no descriptions.
It's built from two things only: the work's own record (what, where, when, who, which subjects) and the notes
below, written by hand (what a kylix is, how an etching is made, what the Edo period was).
Notes are general knowledge about the kind of thing, never a claim about this one work.

Each table is "pattern: note", one per line, first match first. A pattern matches from the start of a word."""
import re
from datetime import date


def table(text):
    rows = (re.split(r"(?<!\(\?): ", line, maxsplit=1) for line in text.strip().splitlines())
    return [(re.compile(rf"\b(?:{pattern})", re.I), note) for pattern, note in rows]


# what the thing is (matched on the object's name)
KINDS = table("""
kyli[xk]: A kylix is a wide, shallow cup with two handles, made for drinking wine at parties.
skypho[si]: A skyphos is a deep wine cup with two handles.
calyx-krater|column-krater|bell-krater|volute-krater|krater: A krater is a big bowl for mixing wine with water, because Greeks rarely drank wine pure.
lekyth: A lekythos is a slim bottle for oil. Many were left in graves.
oinochoe|olpe: This is a type of jug, for pouring wine.
(?:neck-)?amphor(?:a|ae)\\b: An amphora is a tall two-handled jar, for storing wine or oil.
amphoriskos|alabastron|aryballos: This is a small bottle for perfumed oil.
stamnos|pelike: This is a wide two-handled jar, for wine or other liquids.
hydria: A hydria is a water jar with three handles: two to lift it, one to pour.
rhyton: A rhyton is a cup or pourer, often shaped like an animal's head.
lekanis: A lekanis is a low dish with a lid.
mastoid|kyathos: This is a type of small wine cup.
ostra[kc]: An ostrakon is a piece of broken pot or stone used as notepaper.
.*\\bshabti|ushabti: A shabti is a small figure put in a tomb, to do the dead person's work in the afterlife.
scarab(?!oid): Egyptians linked the scarab beetle with the sun and rebirth, and wore scarabs as lucky charms and seals.
amulet: An amulet is a small charm, worn or carried for protection.
canopic: Canopic jars held the organs taken out of a body when it was made into a mummy.
cylinder seal: Rolled over wet clay, a cylinder seal leaves a picture, like a signature.
stamp seal: Pressed into wet clay, a stamp seal leaves a mark, like a signature.
sealing: A sealing is the lump of clay that keeps the mark of a seal. It closed a jar, a door or a letter.
cuneiform: Cuneiform is one of the oldest kinds of writing: wedge shapes pressed into wet clay with a reed.
.*\\bcuneiform: Cuneiform is one of the oldest kinds of writing: wedge shapes pressed into wet clay with a reed.
netsuke: A netsuke is a small toggle. A kimono has no pockets, so it held a pouch or box hanging from the belt.
inr[oō]: An inrō is a small stack of boxes worn on the belt of a kimono, for a seal or medicine.
ojime: An ojime is a bead that slides on a cord to keep a pouch or box closed.
.*\\btsuba(?!m): A tsuba is the guard of a Japanese sword, between the blade and the hand.
.*\\bkozuka: A kozuka is the handle of the little knife kept in the side of a sword's scabbard.
.*\\bmenuki: Menuki are small ornaments on the grip of a Japanese sword.
.*\\bfuchi: Fuchi and kashira are the metal fittings at the two ends of a Japanese sword's grip.
hanging scroll: A hanging scroll is rolled up most of the time, and hung on a wall for a season or a guest.
handscroll: A handscroll is read a bit at a time, unrolled from right to left, like a slow film.
kris\\b: A kris is a dagger from Southeast Asia, often with a wavy blade.
thangka: A thangka is a Buddhist painting on cloth that can be rolled up and carried.
sutra: A sutra is a sacred text, here in the Buddhist tradition.
stencil: A stencil is cut in strong paper. In Japan, dyers used them to print patterns on cloth.
snuff ?bottle: It held snuff: powdered tobacco to sniff, a big fashion in Qing China.
snuff ?box: It held snuff: powdered tobacco to sniff. In the 1700s a fine box was something to show off.
rank badge: A rank badge was sewn on an official's robe: its animal showed his rank.
stele|stela: A stele is an upright stone slab with carved words or pictures.
fibula: A fibula is a pin for clothes, the ancestor of the safety pin.
celt: A celt is a polished blade, like an axe head.
spindle whorl: A whorl is a small weight that keeps a spindle turning, to spin thread.
folio|manuscript leaf|.*manuscript leaf|leaf from: It's one leaf of a book written by hand.
antiphonary: An antiphonary is a big book of songs for church services.
album leaf: It was made to be kept in an album, and looked at up close.
reliquary: A reliquary holds a relic: something linked to a saint.
chasuble: A chasuble is the outer robe a priest wears for Mass.
chalice(?!, (?:cup|fragment)): A chalice is the wine cup used at Mass.
censer|incense burner: Incense was burned in it, so the smoke perfumed a room, a temple or a church.
pilgrim's badge: Pilgrims bought cheap badges like this as a souvenir of the shrine they had visited.
sampler: A sampler is a piece of sewing practice. Many were made by girls learning their stitches and letters.
galloon: Galloon is a narrow woven ribbon, used to trim clothes and furniture.
gimp: Gimp is a decorative braid, used to trim clothes and furniture.
lappet: Lappets are the two long ribbons that hung from a lady's cap.
fichu: A fichu is a light scarf worn around the shoulders and neck.
porringer: A porringer is a small bowl with a flat handle, for soup or porridge.
tazza: A tazza is a shallow cup or dish on a foot.
étui|etui: An étui is a tiny case for small tools, like scissors and needles.
salt\\b(?! (?:spoon|shovel|or egg))|saltcellar: It held salt on the dinner table.
andiron: Andirons hold up the logs in a fireplace.
ewer: A ewer is a jug for pouring water, often to wash hands at the table.
beaker|goblet|tankard|tumbler: It's a drinking vessel.
intaglio: An intaglio is a gem with a picture cut into it, so it can be used as a seal.
cameo: A cameo has a picture that stands out from the stone, often in a second color.
medal\\b|medallion|plaquette: Medals and plaques like this were not money: they were made to honor someone, or to collect.
coin weight: It was used to check that a coin had its proper weight, so nobody was cheated.
coin\\b(?! purse): Coins carried a ruler's name and image from hand to hand, like news.
.*\\bcarte-de-visite: A carte-de-visite is a photograph the size of a visiting card. People swapped them and kept them in albums.
cabinet card: A cabinet card is a photograph on stiff card, big enough to stand on a shelf.
mugshot: Police photographs like this are called mugshots.
baseball card: Tobacco companies slipped cards like this into cigarette packs, and people collected the full set.
photogram: A photogram is a photograph made without a camera: objects are laid on light-sensitive paper.
valentine: Sending valentines became a craze in the 1800s, once post got cheap.
cr[eè]che figure: It comes from a crèche: a Christmas scene of the birth of Jesus, a great art in Naples.
painting, miniature: A miniature is a tiny painting, often a portrait to wear or carry.
halberd|partisan: It's a blade on a long pole, for foot soldiers and guards.
rapier: A rapier is a long, thin sword made for thrusting.
spur: Riders wore spurs on their heels, to urge a horse on.
stirrup(?! (?:jar|cup|vase|spout|bottle)): Stirrups hold a rider's feet: they made it much easier to stay on a horse.
relief: In a relief, the picture stands out from a flat background, halfway between a drawing and a statue.
capital: A capital is the carved top of a column.
finial: A finial is the ornament at the very top of something.
roundel: A roundel is a round panel or ornament.
stomacher: A stomacher is the stiff front panel of a woman's dress.
corset: A corset laces tight to shape the body to the fashion of its day.
earflare: Earflares were worn through large holes in the ear lobes, as a sign of rank.
architectural model: A model shows a building small. Some helped to plan it, others were made for a tomb, for the dead to use.
figurine|statuette: Small figures like this could be a gift to a god, a thing for a grave, or simply something nice to own.
bust\\b: A bust shows the head and shoulders. It's the classic way to honor a person.
head\\b: Heads often survive alone, because the neck is the weak point of a statue.
sculpture|statue\\b: A sculpture changes as you walk around it. A photo shows only one side.
teapot: Tea was an expensive luxury when it first reached Europe in the 1600s, so a teapot was something to show off.
teabowl|tea bowl: A tea bowl has no handle: you hold it in both hands.
tea jar|tea caddy: Tea leaves were precious, so they got a beautiful container of their own.
coffeepot|chocolate pot: Coffee and chocolate were exotic, fashionable drinks in Europe in the 1600s and 1700s.
sugar bowl|cream pot|cream jug|milk jug|creamer: It belongs to a tea table, where families liked to show their best things.
cup and saucer|cups and saucers|saucer: Some people once drank their tea from the saucer, to cool it down.
souvenir spoon: Collecting souvenir spoons was a big hobby around 1900. Each one stood for a place or an event.
spoon|fork\\b|ladle: For a long time, people carried their own cutlery with them when they traveled.
candlestick|candelabr|chandelier|sconce: Before gas and electricity, evenings were lit by candles, and good ones were expensive.
lamp\\b|lamps\\b|oil lamp|hanging lamp|mosque lamp: A lamp like this burned oil. For most of history, a small flame was all the light there was at night.
tile\\b|tiles\\b|star-shaped tile|hexagonal tile|wall tile: One tile is only a piece of the pattern: imagine a whole wall of them.
fan\\b|folding fan|fan leaf|brisé fan: A fan kept you cool, but it was also a fashion statement and a tiny painting to carry around.
mirror: Before glass mirrors were common, people looked at themselves in polished metal.
watch\\b|pocket watch|clock|table clock|mantel clock|longcase clock: Clocks and watches were the high technology of their day.
sundial: A sundial tells the time with a shadow.
ring\\b|finger ring|rings\\b: A ring could be a promise, a sign of rank, or a seal to sign letters with.
earring|pair of earrings|ear ornament: Earrings are among the oldest jewels in the world, worn by women and men.
necklace|pendant|bracelet|anklet|torque: Jewelry shows more than taste: it can say who you are, what you believe and how rich you are.
bead\\b|beads\\b: Beads are small and easy to carry, so they were traded over huge distances.
brooch|pin\\b|pins\\b|hairpin: Before buttons and zippers, pins held clothes together.
button\\b|buttons\\b: Buttons were once a luxury: fancy ones could cost more than the coat.
buckle|belt buckle|shoe buckle|belt clasp|belt plaque|belt ornament: Buckles did a simple job, and showed off at the same time.
key\\b|lock\\b|padlock: Locks and keys show what people wanted to protect.
box\\b|casket|small box: People have always liked a beautiful box for small, precious things.
textile fragment|carpet fragment: Cloth wears out fast, so often only a small piece survives.
sample\\b|textile sample|sample book|swatch: Samples like this showed buyers which patterns they could order.
handkerchief: A fine handkerchief was made to be seen, not used.
(?:[a-z]+ )?(?:dress|gown)\\b|robe à: A dress like this shows the shape its time found beautiful.
ensemble|suit\\b|coat\\b|jacket|waistcoat|vest\\b|cape\\b|evening coat: Before factories, clothes were cut and sewn by hand for one person.
robe\\b(?! à)|kimono|kosode: On a loose robe, it's the cloth that does the talking: its colors and patterns showed taste and rank.
shoe\\b(?! horn)|shoes\\b|slippers|boots\\b|pumps: Old shoes keep the shape of the person who walked in them.
hat\\b|bonnet|cap\\b|headdress|turban(?! helmet): For most of history, hardly anyone went out with their head bare. What you wore on it said who you were.
glove|gloves|mitts: Fine gloves were a sign that you didn't work with your hands.
stockings: Before machines, stockings were knitted by hand, stitch by stitch.
shawl: Shawls from Kashmir became a craze in Europe around 1800, and many places copied them.
collar\\b(?! (?:of mail|plate))|cuffs?\\b|sleeve(?! of mail): Collars and cuffs could be taken off, to wash them or to change the look of an outfit.
petticoat|bustle|crinoline: What was worn underneath gave a dress its shape.
purse|coin purse|bag\\b(?!-shaped)|pouch: Clothes often had no pockets, so small things went in a bag.
parasol: Pale skin was in fashion, so ladies hid from the sun.
quilt|coverlet: A quilt is layers of cloth sewn together: warm, and a good way to use up scraps.
tapestry\\b: Tapestries kept big, cold rooms warm. They cost more than paintings, and rolled up for travel.
tassel|fringe|trimming|braid\\b|edging|border\\b|insertion|flounce|ribbon: Trimmings were a trade of their own: they turned a plain dress, curtain or chair into a rich one.
side chair|armchair|chair\\b|settee|stool\\b|sofa: A chair tells you how people sat: straight and formal, or soft and relaxed.
table\\b(?! (?:knife|screen|fork|spoon|cover|napkin|cloth|fountain))|desk\\b|chest\\b|cabinet\\b|commode|chest of drawers|high chest|card table|secretary: Good furniture was one of the most expensive things a family owned, and it was passed on.
frame\\b(?! drum)|picture frame: A frame is a craft of its own. People often look right past it.
basket(?!-hilted): Baskets are among the oldest crafts there are, but few old ones survive.
bell\\b(?! beaker| pull)|bells\\b|hand bell: A bell calls people: to pray, to eat or to pay attention.
mask\\b|face mask|helmet mask: A mask lets its wearer become someone else: a spirit, an ancestor or a character.
drum\\b|slit drum|frame drum|flute|violin|guitar|lute\\b|harp\\b|harpsichord|piano|trumpet|clarinet|oboe|recorder|zither|whistle|rattle|horn\\b|bugle|lyre: An instrument in a museum is silent, but it was made to be heard.
helmet|cuirass|breastplate|gauntlet|armor\\b|turban helmet|shield\\b|buckler|mail\\b|shirt of mail|vambrace|pauldron|shaffron: Good armor had to do two things: stop a blade, and still let you move.
arrowhead|spearhead|spear\\b|spear point: The wooden shaft rots away, so the point is often all that's left.
dagger|knife|table knife|basket-hilted|sword|smallsword|saber|hunting sword: A fine blade was a weapon, but also a jewel to be seen with.
pistol|flintlock|wheellock|gun\\b|rifle|musket|pair of flintlock|pair of wheellock|matchlock: Early guns took a long time to load. The finest were decorated like jewelry, for hunting and showing off.
powder flask|powder horn|priming flask: It held gunpowder, and kept it dry.
axe|ax\\b|chisel|adze|blade\\b|tool\\b|hammer: Tools show the everyday work behind all the beautiful things.
weight\\b(?!, loom): Weights kept trade fair: everybody had to agree on what was heavy.
seal\\b|ring seal|stamp\\b: A seal is a personal mark, like a signature, pressed into wax or clay.
toy\\b|doll|marionette|puppet: Toys break and get thrown away, so old ones are rare.
chessm[ae]n|chess piece|chess set|playing card|game piece|gaming piece: Games traveled with traders and soldiers. Chess came from India, through Persia.
perfume bottle|scent bottle|perfume flask|unguent: It held perfume or scented oil, precious enough to deserve its own bottle.
facsimile: A facsimile is an exact copy. This matters when the original fades, breaks or can't travel.
illuminated|manuscript|bible|psalter|book of hours: Before printing, every book was copied by hand, and could take months.
trivet: A trivet keeps a hot pot, or a hot iron, off the table.
bobbin(?! lace): Bobbins hold the thread while lace or cloth is made.
mold\\b|mould\\b: With a mold, one design can be made again and again.
sherd|shard|pot fragment|ceramic fragment|vase fragment|fragment of a (?:bowl|vase|jar|cup|vessel): Even a small broken piece tells experts where and when a pot was made.
inlay: Inlay is a thin piece set into a surface, like a puzzle.
cone\\b: Clay cones were pushed into walls. In ancient Iraq they carried a king's message; in Egypt they marked the entrance of a tomb.
foundation: Things were buried under a new building, as a gift or a message to the gods.
rubbing(?! stone): A rubbing copies a carved stone: paper is pressed on it, then dabbed with ink.
trade card: A trade card is an early kind of advert.
cup plate: You rested your cup on a cup plate while you drank the tea from its saucer.
carpet|rug\\b: Most fine carpets are tied by hand, one small knot at a time. A big one could take years.
fragment, mosaic: Mosaic glass is made from slices of colored glass rods, melted together.
""")

# how it was made, or from what (matched on the medium; what matched is taken out, so "wood engraving" isn't also "wood")
MEDIA = table("""
daguerreotype: A daguerreotype is an early photograph on a silvered copper plate, shiny as a mirror. Each one is unique.
albumen(?: silver)?(?: prints?| photographs?)?(?: from (?:glass|paper|collodion glass|wet collodion glass) negatives?)?: Albumen photographs are printed on paper coated with egg white, which gives a soft shine.
salted paper(?: prints?)?(?: from (?:paper|glass) negatives?)?: Salted paper prints are among the first photographs on paper: the image sinks into the paper, so it looks soft.
gelatin silver(?: prints?)?(?: from glass negatives?)?: Gelatin silver is the classic black-and-white photograph of the 1900s.
platinum prints?: Platinum prints are known for their many soft grays.
cyanotypes?: A cyanotype is a photograph made with iron salts, which turn a deep blue in sunlight.
tintypes?: A tintype is a photograph on a thin sheet of iron: quick, cheap and tough.
ambrotypes?: An ambrotype is a photograph on glass, set on something dark so it looks right.
photogravures?: Photogravure turns a photograph into a metal plate, to print it with ink.
(?:commercial )?(?:color )?(?:chromo)?lithograph(?:s|y)?: For a lithograph, you draw on a flat stone with a greasy crayon: the ink sticks to the grease, and nowhere else.
(?:color )?woodblock prints?: For a woodblock print, the picture is carved in wood, inked, and pressed on paper, with a new block for each color.
chiaroscuro woodcuts?: A chiaroscuro woodcut uses several blocks in tones of one color, so it looks like a shaded drawing.
wood engravings?: A wood engraving is cut into very hard end-grain wood, so its lines can be tiny. Old newspapers used it for pictures.
woodcuts?: For a woodcut, the artist cuts away the wood around each line: what's left takes the ink.
mezzotints?: For a mezzotint, the whole plate is made rough and dark, then smoothed where there should be light.
aquatints?: Aquatint lets a metal plate print soft areas of gray, like a wash of watercolor.
drypoints?: In drypoint, lines are scratched straight into the metal, which gives them a soft, furry edge.
relief print: In a relief print, the raised parts of the block take the ink, like a rubber stamp.
(?:commercial )?(?:photolithograph|zincograph): This is a cousin of the lithograph, printed from a metal plate, or with the help of a photograph.
letterpress: Letterpress is the old way to print books: raised metal letters, inked and pressed on paper.
(?:hand-colored )?etchings?: For an etching, you draw with a needle through wax on a metal plate. Acid then bites the lines, and they hold the ink.
(?:steel )?engravings?: For an engraving, each line is cut into a metal plate by hand, then filled with ink and pressed on paper.
oil on canvas|oil on (?:wood|panel|copper|paper|cardboard)|oil: Oil paint dries slowly, so a painter can blend the colors and build them up in layers.
(?:egg )?tempera: Tempera is paint mixed with a binder such as egg yolk. It dries fast, so painters use many small strokes.
fresco: A fresco is painted on wet plaster, so the color becomes part of the wall.
(?:opaque|gum) watercolor|gouache: Gouache is watercolor that covers what's under it, so its colors look flat and strong.
watercolou?r: Watercolor is thin and see-through: the white of the paper shines through it.
pastel: Pastel is almost pure color in a stick, soft as powder.
(?:black|red|white|colored) chalk|chalk: Chalk is quick and soft, good for a living line or a shadow.
graphite: Graphite is what's inside a pencil.
charcoal: Charcoal is burnt wood: it makes deep blacks and smudges easily.
pen and (?:[a-z-]+,? )*ink|iron-?gall ink: Pen and ink can't be rubbed out, so every line had to be right.
bobbin lace: Bobbin lace is made by crossing and twisting dozens of threads, each wound on its own small bobbin.
needle lace|needlepoint|point de|needle: This was built up stitch by stitch, with a needle and thread.
crochet: Crochet is made with one hook and one thread.
drawnwork|cutwork: Here threads were pulled out, or holes cut, and then sewn around: an early form of lace.
(?:machine )?net\\b: Net is a fine open fabric, once made by hand and later by machine.
lace: Lace is mostly holes: a pattern of thread around empty space. The best cost as much as jewels.
tapestry: In tapestry weaving, the picture isn't sewn on: it's woven in, color by color.
velvet: Velvet is woven with extra threads that stand up as a soft pile.
compound weave|lampas|damask|brocade: The pattern is woven into the cloth on a complex loom, not printed or sewn.
embroider: Embroidery is drawing with a needle and thread on cloth.
(?:metal|metallic|silver|gold)[- ](?:wrapped )?threads?: Metal thread is often a thin strip of gold or silver wound around a thread, so the cloth catches the light.
silk: Silk comes from the cocoons of silkworms. China kept the secret for a very long time.
cotton: Cotton is light, washes well and takes bright dyes.
linen|flax: Linen is made from the stems of the flax plant. It's strong and cool to wear.
(?:camelid|alpaca)(?: hair| fiber)?: Camelid hair comes from animals such as llamas and alpacas. It's soft and takes strong colors.
wool: Wool is warm and takes dye well, so its colors can stay rich for centuries.
hard-paste porcelain: Hard-paste porcelain is white, thin and rings like a bell. China made it first, and Europe only found the recipe around 1710.
soft-paste porcelain: Soft-paste porcelain was Europe's try at copying Chinese porcelain, before it knew the real recipe.
bone china: Bone china is porcelain with bone ash in the clay, which makes it very white and strong.
jasperware: Jasperware is a fine matte stoneware, made famous by Josiah Wedgwood.
porcelain: Porcelain is a white clay fired so hot that it turns hard, smooth and a little see-through.
stonepaste|fritware: Stonepaste is mostly ground quartz. Potters in the Islamic world invented it to rival white Chinese porcelain.
tin-glazed earthenware|maiolica|delftware: Tin glaze turns brown clay white, which makes a perfect surface to paint on.
lusterware|luster: Luster is a thin film of metal on the glaze, so a clay pot shines like gold.
stoneware: Stoneware is clay fired so hot that it holds water even without a glaze.
faience: Egyptian faience isn't clay: it's ground quartz with a bright glaze, often blue like the sky or the Nile.
terracotta|earthenware|clay|pottery|ceramics?: Fired clay breaks easily but never rots, so it tells us a lot about the past.
stained glass|pot-metal glass: In stained glass, much of the color is in the glass itself, and daylight makes the picture glow.
(?:free-)?blown(?: [a-z-]+)*|glass; blown.*: Glass is blown like a bubble on the end of a pipe, while it's hot enough to flow.
glass(?!ine): Glass is mostly melted sand, shaped while it's glowing hot.
champlevé|cloisonné: In this kind of enamel, colored glass powder is melted into little cells in the metal.
enamel: Enamel is colored glass, ground to powder and melted on in a kiln.
copper-gold|gold-copper|tumbaga: Mixing gold with copper makes it harder, and easier to cast.
gilt[- ]bronze|ormolu: Gilt bronze is bronze with a thin skin of gold: it looks like solid gold, for much less.
bronze: Bronze is copper mixed with tin. It melts well, so it can be poured into a mold.
copper alloy|cupreous: Copper alloy is the careful name for bronze or brass, when nobody has tested which one it is.
brass: Brass is copper mixed with zinc, yellow and bright like gold.
sheffield plate: Sheffield plate is copper with a skin of silver on it: the look of silver for less money.
electrum: Electrum is a natural mix of gold and silver.
electrotype: An electrotype is an exact metal copy, grown on a mold with electricity.
pewter: Pewter is mostly tin. It was the everyday metal of the table, before cheap china.
steel: Steel is iron with a little carbon in it, which makes it hard enough to keep an edge.
cast iron: Cast iron is poured into a mold while it's liquid.
iron: Iron is hammered into shape while it's red hot.
silver: Silver is soft enough to hammer, bend and engrave. It was also money: a lot of old silver was melted down.
gold: Gold never rusts, so it can look new after thousands of years.
copper: Copper is soft and easy to hammer into shape.
lead\\b: Lead is soft, heavy and melts easily.
lacquer(?!ed): Lacquer is the sap of a tree, brushed on in many thin coats. Each one has to harden before the next.
ivory: Ivory comes from the tusks of animals, mostly elephants. It can be carved very finely.
nephrite|jadeite|jade: Jade is too tough to carve with a knife: it's slowly ground into shape with sand.
steatite: Steatite, or soapstone, is so soft that it's easy to carve.
alabaster|travertine: This stone is soft to carve, and thin parts let the light through.
marble: Marble can be polished until it looks almost like skin. Many ancient marbles were once painted.
limestone: Limestone is quite soft, so it's good for fine carving. It was often painted.
schist|sandstone|granite|granodiorite|diorite|basalt|quartzite|greywacke: Hard stone takes a long time to carve, but it lasts.
carnelian|agate|chalcedony|jasper|amethyst|garnet|sard\\b|rock crystal|hematite|lapis: Hard stones like this are cut with a drill and fine grit, not with a blade.
flint|obsidian|chert: This stone breaks into very sharp edges, so it makes good blades.
stucco|plaster: Stucco is a kind of plaster: fast to carve or mold while it's soft, then hard when it dries.
papyrus: Papyrus is an early kind of paper, made from a reed that grows by the Nile.
straw|reed\\b|rush\\b: Straw and reeds cost almost nothing: here it's the handwork that counts.
mud\\b|unfired: Mud that was never fired falls apart when wet. It lasts only in very dry places.
parchment|vellum: Parchment is animal skin, scraped thin and stretched. It's much tougher than paper.
mother-of-pearl|nacre: Mother-of-pearl is the shiny inside of a shell.
tortoise ?shell: Tortoiseshell can be softened with heat, bent, and polished.
shell: Shell is light and tough. People have made jewelry with it for tens of thousands of years.
feather: Feathers keep their color without any dye.
leather|hide\\b: Leather is animal skin, treated so it won't rot.
bone\\b|horn\\b|antler: Bone and horn were easy to find, and easy to carve.
mahogany|walnut|oak|maple|cherry|satinwood|rosewood|boxwood|ebony|poplar|limewood|pine|beech|birch|teak|(?:[a-z]+ )?wood\\b: Wood rots, burns and gets eaten by insects, so every old piece that survives is a bit lucky.
ink on (?:paper|silk)|ink and|ink: With ink there's no going back: each stroke stays.
bamboo: Bamboo grows fast, and is light, strong and easy to split.
amber: Amber is the resin of ancient trees, turned to stone.
stone\\b|greenstone|serpentin|slate|andesite|quartz\\b|soapstone|chlorite|gabbro|beryl|turquoise|gypsum: Stone lasts, so it's often what's left when the rest is gone.
""")

# words that sound like a material but aren't one here: "iron-brown", "lead-glazed", "silvered", "marbled paper",
# "ivory laid paper", "purple marble glass", "copper red glaze"
NOT_MADE_OF = re.compile(r"\b(?:(?:ivory|amber|turquoise|marble|lead|amethyst|garnet|iron|copper|silver|basalt|pine|tortoiseshell|lace|hematite)[ -]"
                         r"(?=(?:(?:white|blue|green) )?(?:glazes?|glass|ware|paper|stain|soot|splash|gall|laid|wove|wash|red|green|brown|oxide|white|colou?red)\b)"
                         r"|[a-z]+-(?:brown|oxide|red|rust|rich|green|white|colored|blue|flecked|glazed?|like|stained|plated|tooled|tin)|silver(?:ed|ing|y|point)"
                         r"|goldpoint|bronzed|marble(?:d|ized)|shellac|shell gold|plastered|cottonwood|agateware|pineapple|ironstone|oil-spot|oil-gilt|temperature"
                         r"|(?:lead|copper|iron)(?:-| )(?:glazed?|underglaze)|coconut shell|leatherette|amber(?:ina|ine|gris))\b(?! chalk)", re.I)

# the artist, when one sentence helps
ARTISTS = table("""
Rembrandt: Rembrandt (1606–1669) was a Dutch painter and printmaker, famous for his light, his shadows and his honest faces.
Albrecht Dürer: Dürer (1471–1528), from Nuremberg, made prints so fine that they made him famous all over Europe.
Katsushika Hokusai: Hokusai (1760–1849) is the artist of the “Great Wave”. He kept drawing until he was almost 90.
Utagawa Hiroshige: Hiroshige (1797–1858) is loved for his landscapes: rain, snow, and the road between Edo and Kyoto.
Kitagawa Utamaro: Utamaro is best known for his elegant close-up portraits of women.
Vincent van Gogh: Van Gogh (1853–1890) painted for only about ten years, and sold very little in his lifetime.
Edgar Degas: Degas (1834–1917) loved movement: dancers, horses and people caught off guard.
Edouard Manet|Édouard Manet: Manet (1832–1883) painted modern Paris in a bold, flat way that shocked people, and opened the door to the Impressionists.
Auguste Renoir|Pierre-Auguste Renoir: Renoir (1841–1919) was one of the Impressionists, known for his warm, soft pictures of people.
Paul Cézanne: Cézanne (1839–1906) built his pictures from blocks of color. Picasso and Matisse learned a lot from him.
Paul Gauguin: Gauguin (1848–1903) used strong, flat colors that don't try to copy nature.
Georges Seurat: Seurat (1859–1891) invented pointillism: tiny dots of color that mix in your eye.
Camille Pissarro: Pissarro (1830–1903) was the only painter to be in all eight Impressionist exhibitions.
Henri de Toulouse-Lautrec: Toulouse-Lautrec (1864–1901) drew the cafés, dancers and nightlife of Paris.
Goya: Goya (1746–1828) painted Spain's kings, but in his prints he showed war, fear and foolishness.
El Greco: El Greco (1541–1614), “the Greek”, was born on Crete and worked in Spain. His long, flame-like figures are easy to recognize.
Diego Rodríguez de Silva y Velázquez|Velázquez|Diego Velázquez: Velázquez (1599–1660) was the painter of the king of Spain, and a master of the portrait.
Johannes Vermeer: Vermeer (1632–1675) painted quiet rooms full of daylight. Only about 35 of his paintings are known.
Peter Paul Rubens: Rubens (1577–1640) ran a big, busy studio in Antwerp, and was a diplomat too.
Anthony van Dyck: Van Dyck (1599–1641) was the portrait painter of the English court.
Pieter Bruegel the Elder: Bruegel (died 1569) is famous for his lively scenes of village life.
Titian: Titian was the great painter of Renaissance Venice, known for his color.
Raphael: Raphael (1483–1520) was one of the three giants of the Italian High Renaissance, with Leonardo and Michelangelo.
Leonardo da Vinci: Leonardo (1452–1519) was a painter, engineer and scientist. He filled thousands of pages with drawings.
Michelangelo Buonarroti: Michelangelo (1475–1564) was a sculptor first, and also painted the ceiling of the Sistine Chapel.
Sandro Botticelli|Botticelli: Botticelli painted in Florence in the 1400s. He's best known for “The Birth of Venus”.
Caravaggio: Caravaggio (1571–1610) lit his scenes like a stage: bright faces in deep darkness.
Jacques Callot: Callot (1592–1635) was a master of etching who fitted whole crowds into tiny prints.
Stefano della Bella: Della Bella (1610–1664), from Florence, made around a thousand light, lively etchings.
Giovanni Battista Piranesi: Piranesi (1720–1778) is famous for his huge views of Rome, and for his imaginary prisons.
Giovanni Battista Tiepolo: Tiepolo (1696–1770), from Venice, painted airy ceilings full of sky.
Wenceslaus Hollar: Hollar (1607–1677) was born in Prague and recorded the England of his day in thousands of etchings.
Hendrick Goltzius: Goltzius (1558–1617) was a Dutch engraver famous for lines that swell and shrink.
William Hogarth: Hogarth (1697–1764) told moral stories in pictures, a bit like comics, and made fun of London.
Thomas Rowlandson: Rowlandson (1757–1827) drew funny, cruel pictures of life in England.
James Gillray: Gillray (1756–1815) made fierce political cartoons. Even Napoleon was a target.
William Blake: Blake (1757–1827) was a poet and an artist who drew his own visions.
Honoré Daumier: Daumier (1808–1879) made thousands of lithographs that laughed at judges, politicians and the middle class.
Joseph Mallord William Turner: Turner (1775–1851) painted weather and light so freely that his late works are almost abstract.
James McNeill Whistler: Whistler (1834–1903) was an American in London who wanted a picture to work like music: mood before story.
John Singer Sargent: Sargent (1856–1925) was the star portrait painter of his time, and could suggest silk with a few strokes.
Winslow Homer: Homer (1836–1910) started as a magazine artist in the American Civil War, and later painted the sea.
Thomas Eakins: Eakins (1844–1916), from Philadelphia, studied anatomy and photography to paint people as they really are.
Emanuel Leutze: Leutze (1816–1868) grew up in America and worked in Germany. He's known for his giant scenes from American history.
Louis Comfort Tiffany|Tiffany Studios: Tiffany (1848–1933) is famous for glass with the color inside it, in lamps, vases and windows.
Paul Revere: Paul Revere is known for his midnight ride in 1775, but his job was silversmith.
Auguste Rodin: Rodin (1840–1917) left his sculptures rough and alive, when others polished theirs smooth.
Julia Margaret Cameron: Cameron got her first camera at 48. Her close, slightly blurred portraits looked like nobody else's.
William Henry Fox Talbot: Talbot (1800–1877) invented the negative: one photograph could now make many prints.
Carleton E\\. Watkins: Watkins carried a giant camera into the mountains. His pictures of Yosemite helped to get it protected.
Alphonse Bertillon: Bertillon worked for the Paris police, and set the rules for the mugshot: one picture from the front, one from the side.
Nadar: Nadar photographed the famous people of Paris, and took a camera up in a balloon.
John Thomson: Thomson (1837–1921), from Scotland, was one of the first photographers to travel widely in China.
Brewster & Co.*: Brewster & Co. of New York built carriages for the rich. Drawings like this showed the design to a customer.
(?:Allen & Ginter|Goodwin & Co|Kinney Brothers|W\\. Duke|William S\\. Kimball).*: This tobacco company put picture cards in its cigarette packs. They kept the pack stiff, and people collected them.
José Guadalupe Posada: Posada (1852–1913), from Mexico, made cheap prints for everybody. His laughing skeletons became a symbol of the Day of the Dead.
Eugène Delacroix: Delacroix (1798–1863) was the leader of French Romantic painting: strong color, movement and feeling.
François Boucher: Boucher (1703–1770) was a favorite at the court of Louis XV, with playful, pastel-colored scenes.
Jean Honoré Fragonard: Fragonard (1732–1806) painted fast, light scenes of love and games, just before the French Revolution.
Thomas Chippendale: Chippendale (1718–1779) was a London furniture maker. His book of designs was copied everywhere, even in America.
Lucas Cranach the Elder: Cranach (1472–1553) was a German court painter and a friend of Martin Luther.
Lucas van Leyden: Lucas van Leyden (died 1533) was a Dutch engraver, already a master as a teenager.
Marcantonio Raimondi: Raimondi made engravings after Raphael's designs, which spread Raphael's style all over Europe.
Hans Holbein the Younger: Holbein (died 1543) painted the court of Henry VIII of England.
Mathew B\\. Brady: Brady (died 1896) ran the studio that photographed the American Civil War, and Abraham Lincoln.
Anna Atkins: Atkins (1799–1871) made one of the first books with photographs: blue pictures of seaweed.
Currier & Ives: Currier & Ives of New York sold cheap prints of American life by the million.
Suzuki Harunobu: Harunobu was one of the first to make woodblock prints in full color, in the 1760s.
Katsukawa Shunshō: Shunshō was known for his portraits of kabuki actors. Hokusai was his student.
André-Adolphe-Eugène Disdéri: Disdéri made small, cheap portrait cards a craze in the Paris of the 1850s.
Albert Bierstadt: Bierstadt (1830–1902) painted the American West on huge canvases, full of golden light.
Johann Joachim Kändler: Kändler (1706–1775) was the great sculptor of the Meissen porcelain factory.
David Octavius Hill: Hill, a painter, and Robert Adamson, a photographer, made some of the first great photographic portraits, in 1840s Edinburgh.
Meissen.*: Meissen, near Dresden, was the first factory in Europe to make true porcelain, in 1710.
S[eè]vres.*: Sèvres was the porcelain factory of the kings of France.
""")

# the place and the time: "place and collection | from | to: note", years BCE are negative
TIMES = [(re.compile(where.strip(), re.I), int(start), int(end), note) for where, start, end, note in (
    (*head.rsplit("|", 2), note) for head, note in (line.split(": ", 1) for line in """
Attic|-630|-300: Athens was known for its painted pots: black figures first, then, from about 530 BCE, red figures on black.
Minoan|-3500|-1050: The Minoans lived on Crete, in the Bronze Age, long before classical Greece. They loved the sea, plants and animals.
Mycenaean|-1700|-1050: The Mycenaeans ruled Greece in the Bronze Age, the world later sung by Homer.
Etruscan|-900|-50: The Etruscans lived in central Italy before Rome took over, and taught the Romans a lot.
Cypriot|-3000|300: Cyprus lies between Greece, Turkey and Egypt, and its art mixes ideas from all around it.
^Greek|-900|-700: This is the Geometric period, named after the lines, zigzags and circles on its pots.
^Greek|-700|-480: This is the Archaic period, when Greek cities grew and artists learned from Egypt and the Near East.
^Greek|-480|-323: This is the Classical period, the time of the Parthenon, Socrates and Greek theater.
^Greek|-323|-30: This is the Hellenistic period, after Alexander the Great, when Greek art spread as far as Central Asia.
^Roman|-100|100: This is the time when Rome went from a republic to an empire, and borrowed a lot from Greek art.
^Roman|100|500: The Roman Empire reached from Britain to Syria, and so did its fashions.
Coptic|200|900: Copts are the Christians of Egypt. The dry sand of Egypt kept their cloth safe for over a thousand years.
Egyptian Art|-9000|-3100: This is from before the pharaohs, when Egypt was still many small communities.
Egyptian Art|-3100|-2650: This is the time of the first pharaohs, when Egypt became one country.
Egyptian Art|-2650|-2130: This is around the Old Kingdom, the time of the great pyramids.
Egyptian Art|-2130|-2030: This is the First Intermediate Period, when Egypt was split between rival rulers.
Egyptian Art|-2030|-1640: This is the Middle Kingdom, a time Egyptians later saw as a golden age of art and writing.
Egyptian Art|-1640|-1550: This is the Second Intermediate Period, when kings of foreign origin, the Hyksos, ruled the north.
Egyptian Art|-1550|-1070: This is the New Kingdom, the time of Hatshepsut, Tutankhamun and Ramesses.
Egyptian Art|-1070|-664: This is the Third Intermediate Period, when power in Egypt was split.
Egyptian Art|-664|-332: This is the Late Period, when Egyptian kings and Persian ones took turns.
Egyptian Art|-332|-30: This is the Ptolemaic period, when a Greek family ruled Egypt. Cleopatra was the last of them.
Egyptian Art|-30|400: By now Egypt was part of the Roman Empire, and old and new styles lived side by side.
Assyrian|-950|-600: The Assyrian kings ruled a huge empire from what is now northern Iraq, and covered their palaces with carvings.
Sumerian|-3500|-2000: The Sumerians, in southern Iraq, built some of the first cities.
Babylonian|-2000|-300: Babylon, in today's Iraq, was one of the great cities of the ancient world.
Achaemenid|-560|-320: The Achaemenids ruled the first Persian Empire, from Egypt to the edge of India.
Parthian|-250|230: The Parthians ruled Iran and Iraq, and were Rome's great rival in the east.
Sasanian|200|700: The Sasanians ruled the last great Persian empire before Islam.
Ancient West Asian|-12000|-600: The first cities, and some of the first writing, come from this part of the world.
Japan|-10500|-300: This is the Jōmon period. Its pots are among the oldest in the world.
Japan|794|1185: This is the Heian period, when the court in Kyoto lived for poetry and beauty.
Japan|1185|1392: Around this time the samurai took power in Japan.
Japan|1392|1573: This is the Muromachi period, when Zen, the tea ceremony and ink painting shaped Japanese taste.
Japan|1573|1615: This is the Momoyama period, short and violent, with a taste for gold.
Japan|1615|1868: This is the Edo period: over 250 years of peace, with Japan mostly closed to the outside, and rich townspeople buying art.
Japan|1868|1912: This is the Meiji period, when Japan opened up and changed very fast.
^Chin|-1600|-256: This is the Bronze Age in China, when bronze was for rituals and for the powerful.
^Chin|-206|220: This is the Han dynasty, when the Silk Road opened. Tombs were filled with things for the next life.
^Chin|618|907: This is the Tang dynasty, when China's capital was one of the biggest, most open cities in the world.
^Chin|960|1279: This is the Song dynasty, admired for its landscapes and its simple, perfect ceramics.
^Chin|1271|1368: This is the Yuan dynasty, when the Mongols ruled China.
^Chin|1368|1644: This is the Ming dynasty, famous for its blue-and-white porcelain and for the Forbidden City.
^Chin|1644|1912: This is the Qing dynasty, China's last. Its workshops made huge amounts for the court, and for buyers abroad.
^Korea|918|1392: This is the Goryeo dynasty, famous for its soft green celadon.
^Korea|1392|1910: This is the Joseon dynasty, which liked things calm, plain and useful.
^India\\b|1526|1760: At this time the Mughal emperors ruled much of India, and artists mixed Persian and Indian ideas.
Pakistan|1|600: In Gandhara, in today's Pakistan, artists mixed Buddhist stories with Greek and Roman style.
^Iran|1500|1736: At this time the Safavid shahs ruled Iran, a great age for carpets, tiles and books.
^Turk|1400|1920: Turkey was then the heart of the Ottoman Empire, ruled from Istanbul.
Moche|1|900: The Moche lived on the desert coast of Peru, long before the Inca. They're known for their lifelike pottery.
Paracas|-900|200: The Paracas lived on the dry south coast of Peru, and wrapped their dead in amazing cloth.
Nasca|-200|800: The Nasca lived in southern Peru, and drew the giant lines in the desert.
Wari|500|1100: The Wari built an empire in the Andes, centuries before the Inca.
Chim[uú]|900|1500: The Chimú ruled the north coast of Peru until the Inca conquered them.
Inca|1300|1600: The Inca ruled the biggest empire of the ancient Americas, from the mountains of Peru.
Olmec|-1600|-300: The Olmec were one of the first great cultures of Mexico.
^Maya|-500|1600: The Maya built cities in Mexico and Central America, with their own writing and calendar.
Mexica|1300|1530: The Mexica, often called Aztecs, ruled from Tenochtitlan, today's Mexico City.
Edo peoples|1300|1960: Artists of the Kingdom of Benin, in today's Nigeria, worked for the king: brass and ivory were his to give.
Indonesia|600|1500: Java was then a land of rich Hindu and Buddhist kingdoms, linked to India by sea.
Thailand|500|1800: Buddhism shaped most of the old art of Thailand: calm faces, long curves, gold.
^Tibet|1000|1900: In Tibet, art was mostly made for Buddhist temples, and to help people meditate.
^Nepal|400|1900: The Newar artists of the Kathmandu Valley were so good that Tibet and China hired them.
^Cambodia|800|1450: This is the time of the Khmer Empire, which built Angkor.
Bactria|-2500|-1500: This culture lived around oasis towns in Central Asia. It was almost unknown until the 1970s.
Mezcala|-900|900: Mezcala figures, from Guerrero in Mexico, are carved with just a few straight cuts.
Colima|-300|400: In West Mexico, people were buried in deep shaft tombs, with lively clay figures.
Vic[uú]s|-300|700: The Vicús lived in the far north of Peru, and were very skilled with metal.
Ghassulian|-4600|-3400: This is the Copper Age in the southern Levant, when people there first learned to cast metal.
Crusader|1095|1300: The Crusaders ruled parts of the eastern Mediterranean coast for almost 200 years.
Lydian|-700|-540: Lydia, in today's Turkey, was the rich land of King Croesus, and made some of the first coins.
Cheyenne|1800|1930: For the peoples of the Great Plains, beadwork carried family, skill and beliefs, in a time of war and forced moves.
^Mexican|1521|1821: Mexico was then ruled by Spain. Its artists mixed Indigenous, European and even Asian ideas.
Byzantine|330|1453: Byzantium was the eastern Roman Empire: Greek-speaking, Christian, and ruled from today's Istanbul.
Frankish|400|850: The Franks took over much of today's France and Germany after Rome fell. They liked bright, shiny metalwork.
Islamic Art|600|1950: The Islamic world stretched from Spain to India. Its artists loved pattern, plants and beautiful writing.
@Photographs|1839|1860: Photography was brand new: it was announced to the world in 1839.
@Photographs|1861|1900: By now photographs could be printed in numbers, and almost everyone could own one.
^American|^ @The American|1600|1775: The United States didn't exist yet: this is the time of the colonies.
^American|^ @The American|1776|1860: At this time the United States was a young country, still finding its own style.
^American|^ @The American|1861|1900: At this time America was growing fast, with factories, railroads and new money.
@Europe|400|1100: This is the early Middle Ages, when the Church kept much of Europe's learning and art alive.
@Europe|1100|1400: This is the later Middle Ages, the time of cathedrals and knights. Most art was made for the Church.
@Europe|1400|1600: This is the time of the Renaissance, when artists looked back to Greece and Rome, and closely at nature.
@Europe|1600|1715: This is the time of the Baroque: movement, drama and strong light.
@Europe|1715|1789: This is the 1700s before the French Revolution, with a taste for elegance, curves and faraway places.
@Europe|1789|1850: This is an age of revolutions, in politics and in factories.
@Europe|1850|1900: Cities, trains and newspapers were changing daily life, and art changed with them.
@Europe|1900|1950: Around now, artists were breaking the old rules one by one.
""".strip().splitlines()))]
WESTERN = re.compile("European|Drawings and Prints|Medieval|Cloisters|Lehman|Modern|Libraries|Costume")

# places that go before the thing ("a French dish"); any other culture goes after it ("a dish from Japan")
ADJECTIVES = set("""Greek Roman American French Italian British German European Spanish Etruscan Dutch Mexican Frankish Russian Flemish
Byzantine Assyrian Paracas Moche Minoan Mycenaean Cypriot Coptic Sasanian Japanese Chinese Babylonian Austrian Indian Peruvian Swiss Irish Chimú Catalan
Vicús Belgian Nasca Achaemenid Inca Sumerian Bohemian Parthian Mezcala Egyptian Italic Wari Turkish Assyro-Babylonian Javanese Hungarian
Portuguese Netherlandish Neo-Sumerian Maya Tibetan Olmec Lydian Ghassulian Scythian Syrian Islamic Colima Philippine Scottish Thai Nabataean Swedish
Taíno Chancay Norwegian Danish Polish Persian Korean English Celtic Iberian Hittite Elamite Phoenician Urartian Viking Anglo-Saxon Venetian
Langobardic Ostrogothic Visigothic Merovingian Carolingian Armenian Czech Finnish Greek-Islands Cycladic Helladic Neolithic Canadian Ukrainian Romanian""".split())
PLACES = re.compile("Japan|China|Korea|India\\b|Iran|Iraq|Indonesia|Thailand|Tibet|Nepal|Pakistan|Peru\\b|Colombia|Cambodia|Vietnam|Myanmar|"
                    "Burma|Sri Lanka|Afghanistan|Bangladesh|Mongolia|Philippines|Laos|Egypt\\b|Syria\\b|Turkey|Mexico|Ecuador|Costa Rica|Panama|"
                    "Central Asia|North China|Bolivia|Guatemala|Honduras|Taiwan|Malaysia|Java\\b|Bali\\b")
REGIONS = {"Attic": "Attica, the land around Athens", "Laconian": "Laconia, the land of Sparta", "Corinthian": "Corinth", "Boeotian": "Boeotia",
           "Eastern Mediterranean": "the eastern Mediterranean", "South Italian": "the south of Italy", "Cypriot": "Cyprus", "Syrian": "Syria", "Mughal": "the Mughal Empire",
           "Apulian": "Apulia", "Campanian": "Campania", "Lucanian": "Lucania", "Tarentine": "Taranto", "Sicilian": "Sicily", "Paestan": "Paestum"}

SINGULAR = re.compile("series|chess|glass|dress|brass|cross|mattress|compass|harness|necklace|canvas|lens|bus|torus|ibis|iris|chrysalis|.*(?:ss|us|is|os|as)$")
PLURAL = re.compile("tweezers|scissors|chessmen|kylikes|skyphoi|men|women|feet|dice")
NO_ARTICLE = re.compile("armor|horse armor|lace|embroidery|jewelry|furniture|furnishing|trimming|galloon|gimp|cloth|chintz|wallpaper|needlework|"
                        "furniture hardware|glassware|silverware|velvet|brocade|damask|silk|fringe|edging|insertion|braid|yardage|mail\\b|material")
PROPER = re.compile("Buddha|Buddhist|Christ|Hindu|Jain|Virgin|Saint|Qur|Torah|Egypt|Greek|Roman|Chin|Japan|Ind|Toby|Bible|Madonna|Bes\\b|Isis|Osiris|Horus|Harpokrates|"
                    "Anubis|Bastet|Thoth|Ptah|Amun|Nike\\b|Apollo|Artemis|Taweret|Hathor|Medusa|Ares\\b|Aphrodite|Athena|Eros\\b|Hermes|Herakles|"
                    "Dionys|Zeus|Venus|Hercules|Sabbath|Hanukkah|Passover|Mars\\b|Cupid|Minerva|Mercury|Jupiter|Diana\\b")
# subjects are written with capitals: small letters for the ones that aren't names
NAMES_IN_S = set("""Jesus Venus Hercules Herakles Paris Bacchus Mars Dionysus Zeus Orpheus Icarus Perseus Theseus Bes Isis Osiris Horus Texas Moses
Eros Dionysos Athens Naples Versailles Judas Prometheus Silenus Artemis Adonis Ulysses Achilles Hermes Pegasus Oedipus Judas Thomas Dis Ceres Socrates
Augustus Janus Cyprus Marcus Narcissus Aeneas Damascus Hephaistos Proteus Aesculapius Triptolemus Iris Midas Demosthenes Orestes Priapus Vulcans Themis
Columbus Ahasuerus Antaeus Anubis Ares Diogenes Hades Harpokrates Holofernes Menelaus Patroclus Peleus Odysseus
Serapis Thetis Vertumnus Eos Christmas Amazons Argonauts Hippocrates Bellerophon Marsyas Ajax""".split())
SMALL = set("""Men Women Children Fish Deer Sheep Architecture Ornament Fruit Satire Dancing Reading Death Hunting Politics Drinking Smoking Sleeping
Food Poetry Fishing Caricature Suffering Calligraphy Writing Armor Snow Sadness Fire Music Playing Dining Theatre Bathing Family Science Fashion Army
Crowd Working Military Baseball Painting Sculpture Furniture Bamboo Winter Sun Moon Boxing Rain Dance Wind Summer Spring Autumn Love Sewing Cooking
Singing Riding Swimming Cloth Work Money War Wine Water Night Chess Goddess Putti""".split()) | {"Human Figures", "Coat of Arms", "Female Nudes", "Male Nudes",
    "Mythical Creatures", "Musical Instruments", "Playing Cards", "Bow and Arrow", "Stage Design", "Still Life"}

NOBODY = re.compile("anonym|unknown|unidentified|various|artist unknown|unrecorded", re.I)


NAMES = "Print", "Drawing", "Photograph", "Painting", "Sculpture", "Album", "Book", "Textile"
# a picture: the gold or iron in its paint isn't what it's made of
PICTURE = re.compile(r"(?:Prints|Drawings|Paintings|Photographs|Codices|Books|Illustrated)\b|.*(?:scroll|folio|album leaf|painting$|print$|drawing)", re.I)
IN_THE_PAINT = "gold silver copper lead bronze brass iron steel glass wood walnut leather marble stone shell clay"


def and_list(words):
    return " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))


def thing(work):
    """(what it is, is it several?) in small letters: "Kylix fragment; lipped inside" -> "kylix fragment"."""
    kind = re.sub(r"</?i>|\([^)]*\)|\([^)]*$|\[[^\]]*\]", "", work.get("kind") or "")
    group = work.get("classification") or ""
    name = " ".join(re.split(r"[;,:/|]| mounted | from the | inscribed ", kind)[0].split()).strip(" .?")
    if re.search(r"ornament|architecture|^books? |^album .*print|^collection|ephemera|^works? on", kind, re.I) or not name:
        name = next((n for n in NAMES if n in kind or n in group), "")
    if name.lower() in ("piece", "fragment", "length", "strip", "sample") and "Textile" in group:
        name += " of cloth"
    if not name or len(name) > 45 or re.search(r"do not use|undetermined|\d|unidentified|unknown|\?", name, re.I):
        name = "vessel" if "Vase" in group else next((n for n in NAMES if n in group), "work of art")
    name = {"Illustrated single work": "Picture"}.get(name, name)
    words = name.split()  # "Head of Akhenaten": after "of", a capital is a name
    name = " ".join(w if PROPER.match(w) or before == "of" else w.lower() for before, w in zip([""] + words, words))
    head = re.split(r" (?:with|of|for|in|on|and|or|depicting|showing) ", name)[0].split()[-1].lower()
    return name, bool(PLURAL.fullmatch(head) or head.endswith("s") and not SINGULAR.fullmatch(head))


def when(text):
    """How a date reads in a sentence: "ca. 1640" -> "made around 1640"."""
    text = re.sub(r"\s*[(\[]\?[)\]]|\?|^dated ", "", text).strip().replace("B.C.E.", "BCE").replace("B.C.", "BCE")
    if not text or len(text) > 45 or re.search(r"n\.d|undated|unknown|uncertain|date|;|:|\.\.", text, re.I):
        return ""
    if not re.match(r"[A-Z][a-z]+ \d", text):  # "April 12, 1865"
        text = text[0].lower() + text[1:]
    if text.startswith("probably "):
        return "probably " + when(text[9:])
    if m := re.match(r"(?:ca?\.|circa) ?", text):
        text = text[m.end():].replace("ca. ", "")
        return "made around " + ("the " if re.search(r"centur|millen|^\d+s\b", text) else "") + text
    if m := re.fullmatch(r"(\d\d)(\d\d)[–-](\d\d)", text):
        return f"made between {m[1]}{m[2]} and {m[1]}{m[3]}"
    if m := re.fullmatch(r"(\d{2,4})( BCE)?[–-](\d{2,4})( BCE| CE)?", text):
        return f"made between {m[1]}{m[2] or ''} and {m[3]}{m[4] or ''}"
    if re.fullmatch(r"\d{3,4}( BCE| CE)?", text):
        return f"made in {text}"
    if re.match(r"((early|late|mid)[ -])?\d{4}s\b|(early|late|mid|first|second|third|fourth|last|\d+(st|nd|rd|th))\b.*(centur|millen)", text):
        return "made in the " + re.sub(r"(half|quarter) (?=\d)", r"\1 of the ", text)
    return ("made " if re.match("(after|before) ", text) else "dated ") + text


def where(culture, department):
    """(words before the thing, words after it): "Greek, Attic" -> "Greek", "from Attica, the land around Athens"."""
    if not culture or re.match("unknown", culture, re.I):
        # the department says where it's kept, not where it's from
        area = {"Egyptian Art": "Egyptian", "Islamic Art": "Islamic", "Ancient West Asian Art": "ancient West Asian"}.get(department)
        return "", f"from the museum's {area} collection" if area else ""
    if "(?)" in culture:
        culture = "possibly " + culture.replace(" (?)", "")
    first, *rest = culture.split(", ")
    if first in ADJECTIVES:
        rest = [r for r in rest if r not in ADJECTIVES or r in REGIONS]
        if rest and re.match("(in|after|for|by|made) ", rest[0]) or any(re.search(r"market|probabl|possibl|\?|fabric|mount| or |[a-z]$(?<=ern)", r) for r in rest):
            return "", f"({culture.replace(' (', ', ').replace(')', '')})"
        return first, "from " + ", ".join(REGIONS.get(r, r) for r in rest) if rest else ""
    if PLACES.match(culture) and not re.search(r"\?|;| or |market", culture):
        return "", f"from {culture}"
    if re.fullmatch(r"[\w -]+ peoples?", culture):
        return "", f"by {'an artist of ' if culture.endswith('people') else ''}the {culture}"
    return "", f"({culture.replace(' (', ', ').replace(')', '')})"


def explain(work):
    """The paragraph for a work, as server.as_work() gives it."""
    text = {k: v or "" for k, v in work.items()}
    get = lambda key: text.get(key, "")
    culture, department, medium = get("culture"), get("department"), get("medium")

    name, several = thing(work)
    before, after = where(culture, department)
    words = f"{before} {name}".strip()
    if m := re.match("one of (a |the )?(pair|set) of ", name):  # "one of a pair of German pistols", not "a German one of"
        words = f"{m[0]}{before} {name[m.end():]}".replace("  ", " ")
    article = "" if several or NO_ARTICLE.fullmatch(name) or words.startswith("one of ") else \
        "an " if re.match(r"[aeiouéāō]|x-ray|heir|hour", words, re.I) and not re.match("eu|ew|uni|us|one|ute", words, re.I) else "a "
    makers = [re.sub(r"\s*[(\[][^)\]]*[)\]]", "", m.split("\u3000")[0]).strip(" .") for m in work["makers"]]
    makers = [m for m in makers if m and not NOBODY.match(m) and "century" not in m]
    credit = "credited to " + (and_list(makers) if len(makers) < 4 else f"{makers[0]} and {len(makers) - 1} others") if makers else ""
    made = " and ".join(filter(None, [when(get("date")), credit]))
    out = [f"{'These are' if several else 'This is'} {article}{' '.join(filter(None, [words, after]))}{', ' + made if made else ''}"]
    out[0] = out[0].rstrip(".") + "."

    y0, y1 = work.get("y0"), work.get("y1")
    dated = y0 is not None and y1 is not None and y0 <= y1 and bool(get("date"))
    if dated and y1 < 1400 and y1 - y0 <= 300:
        age = round((date.today().year - (y0 + y1) / 2) / 100) * 100
        out.append(f"That's about {age:,} years ago.")

    kind = re.sub(r"</?i>", "", get("kind"))
    out.append(what := next((n for pattern, n in KINDS if pattern.match(kind)), ""))
    if makers and "cigarette packs" not in what:  # the whole name: Hiroshige II and Raphael Sadeler are other people
        out.append(next((n for pattern, n in ARTISTS if pattern.fullmatch(makers[0])), ""))
    if "aience" in medium and not re.search("Egypt|Ancient West|Greek", department):
        medium = re.sub("faience", "maiolica", medium, flags=re.I)  # the same word for another recipe
    medium = NOT_MADE_OF.sub("", re.sub(r"\btin-glazed( earthenware)?", "maiolica", medium, flags=re.I))
    picture = PICTURE.match(get("classification")) or PICTURE.match(name)
    if re.search("print|rubbing", name) or "Prints" in get("classification"):
        medium = re.sub(r"\bink\b", "", medium)  # the ink of a press, not of a brush
    room = 1 if what else 2
    for pattern, how in MEDIA:
        if room and pattern.search(medium) and not (picture and pattern.search(IN_THE_PAINT)):
            medium = pattern.sub(" ", medium)
            if how not in out:
                out.append(how)
                room -= 1
    if tags := [t.lower() if t in SMALL or re.fullmatch("[A-Z][a-z]+s", t) and t not in NAMES_IN_S else t
                for t in get("tags").split(", ") if t]:
        out.append(f"What to look for: {and_list(tags[:4])}.")
    if dated:
        middle = (y0 + y1) / 2
        place = f"{culture} @{department}"
        western = WESTERN.search(department) and (not culture or culture.split(",")[0].split()[-1] in ADJECTIVES
                                                  and not re.search("Chin|Japan|India|Peru|Egypt|Mexic|Philippine|Java|Turk|Islam|Persian|Syria|Colima|Thai|Tibet|Korea", culture))
        out.append(next((n for pattern, start, end, n in TIMES if start <= middle < end and y1 - y0 <= 400
                         and (western if pattern.pattern == "@Europe" else pattern.search(place))), ""))
    out = [sentence for sentence in out if sentence]
    if len(out) == 1:
        out.append(f"It's in the Met's {department.removeprefix('The ')} collection.")
    return re.sub(r"\s+(,|(?=\s))", r"\1", " ".join(out))
