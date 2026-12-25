"""Original English replay material. No network or external corpus required."""

from __future__ import annotations

# A hundred literal, non-software senses for terms likely to occur in training.
CONTRASTS = """\
The smallest state in the country has a long coastline.
A state highway crosses the river just north of town.
The state owns most of this forest.
We drove across the state line before noon.
The capital of France stands on the Seine.
The island chose a new capital after the flood.
The capital hosts a national parade every spring.
Our train arrived in the capital at sunset.
He left a generous tip for the waiter.
Does the restaurant bill include a tip?
The guide shared a tip about cheap restaurants.
A drop of rain hung from the tip of her nose.
The museum returned the ancient artifact to its owner.
An artifact from the tomb is on display upstairs.
The archaeologist dated the artifact to the Bronze Age.
Each artifact tells us something about daily life in the past.
The miners dug a tunnel through solid rock.
The railway tunnel took six years to build.
A rabbit vanished into a tunnel beneath the fence.
The old mine has a tunnel leading to the coast.
A radio listener requested a folk song.
Every listener in the audience fell silent.
She is a patient listener and a good friend.
The concert moved one listener to tears.
The current carried our boat out to sea.
A cold ocean current keeps the coast cool.
The current tenant grows roses on the balcony.
Swimming against the current soon tired us out.
The spring bubbles out of a crack in the hillside.
Cherry trees bloom here in early spring.
The spring in my watch needs repair.
The cat was ready to spring onto the table.
We sat in the shade of a palm tree.
A family tree hangs above the fireplace.
An owl nested in the hollow tree.
The tallest tree lost a branch in the storm.
A branch of the river flows past our farm.
The local branch of the bank closes at four.
A bird perched on the lowest branch.
She joined the northern branch of the union.
The bank was crowded on payday.
We spread a blanket on the river bank.
A bank of fog covered the harbor.
Grass grows along the steep bank of the canal.
The choir sang in a different key.
She turned the key in the rusty lock.
Fresh ingredients are the key to this recipe.
He hid a spare key under the flowerpot.
A bright star appeared above the field.
The wheat field stretches to the horizon.
The children ran across the playing field.
They spent a week doing field work in the desert.
The judge dismissed the case after lunch.
I packed the violin in its case.
The shop ordered a case of orange juice.
A glass case protects the crown.
The gardener planted a row of beans.
We found seats in the front row.
Please row the boat back to shore.
There is a row of shops beside the station.
The pitcher threw a fast ball.
A glass pitcher stood beside the cups.
The team needs a new coach this season.
The coach leaves for the airport at noon.
The light changed from red to green.
This bag is light enough for a child to carry.
Please light the candles before dinner.
Soft light came through the kitchen window.
A small fishing vessel entered the port.
The port handles most of the island's grain.
The ship turned to port to avoid the rocks.
They shared a glass of port after dinner.
We need a table for six near the window.
A round table stood in the middle of the room.
She laid the table for breakfast.
The carpenter repaired a loose table leg.
The child's temperature is back to normal.
Warm winters are becoming the norm here.
The word has a different meaning in this region.
It took a while to learn the local custom.
The judge asked for a short statement.
The violin has a rich and mellow tone.
A long queue formed outside the bakery.
Please put the letter in the post today.
They built a bridge across the valley.
The bridge of his nose was badly bruised.
A gentle slope leads down to the water.
A wooden frame surrounds the painting.
The model wore a blue coat on the runway.
The sculptor made a small clay model first.
The train stopped at a crowded platform.
The band's first record sold very well.
The wind lifted a sheet of paper into the air.
A thick layer of ice covered the pond.
The nurse checked his pulse twice.
We waited for the signal to cross the street.
She drew a map on the back of an envelope.
The bird spread its wings and took flight.
The farmer stored the grain in a dry barn.
The orchestra began the final movement softly.
""".splitlines()

# Additional everyday non-technical sense contrasts for Stage 2 full replay.
EXTRA_CONTRASTS = """\
Thin wood smoke drifted above the farmhouse chimneys at dawn.
The hikers smelled pine smoke long before they reached camp.
The dancer held a graceful pose beneath the stage lights.
She asked the painter to pose beside the sunlit window.
The old violin arrived in remarkably good condition.
The mountain road was closed due to icy weather conditions.
A tall cedar grew within a short radius of the village well.
The lighthouse beam sweeps a wide radius across the bay.
He collected rare postage stamps from across Europe.
The clerk put a blue ink stamp on every customs form.
The children built a tiny town inside the park sandbox.
A stray cat slept peacefully in the warm sandbox after noon.
They planted a young oak tree beside the garden gate.
Her brother found a summer job at the neighborhood bookstore.
A sturdy oak frame supported the heavy mirror in the hallway.
Water ran through a copper pipe beneath the stone courtyard.
The peach had velvety skin and smelled sweet and ripe.
This roasted coffee is a smooth blend of two highland beans.
We rested in the cool shade of the courtyard veranda.
Grandmother sewed a bright linen patch onto the torn quilt.
The merchant weighed fresh figs on a brass balance scale.
Fishermen waited for the afternoon shift in the sea breeze.
Snow began to drift quietly across the quiet country lane.
She fastened the silk ribbon with a small silver clip.
A sudden flush of pink crossed the eastern sky before sunrise.
Voters gathered early at the village hall for the local poll.
She pinned a brass brooch onto the lapel of her coat.
The caretaker checked the iron lock on the greenhouse door.
My grandfather kept a gold pocket watch in his vest pocket.
A stone guard house still stands beside the northern gate.
The harbor gate opens automatically when the tide rises.
A playful gray seal basked on the rocks near the pier.
The actor wore a carved wooden mask during the folk play.
Each luggage bag carried a bright paper tag with a name.
We unfolded a worn hiking map on the wooden picnic table.
Please fold the clean towels and place them in the closet.
The florist wrapped the lilies in brown kraft paper.
The craftsman learned to bind antique books by hand.
He hung his wet raincoat on a brass hook near the door.
Swallows dipped low above the quiet garden pool at dusk.
She dropped a silver coin into the wooden donation slot.
The grandfather clock gave a steady tick through the quiet room.
A stone bridge spans the narrow canyon above the waterfall.
He cut a thick chunk of farmhouse bread for the soup.
Would you like a warm slice of apple pie with tea?
The narrow path splits into two trails near the meadow.
Two gentle streams merge into a wider river in the valley.
Every autumn the orchard keeper prunes the apple branches.
A brisk broom sweep cleared the fallen leaves from the porch.
No trace of frost remained on the meadow after nine o'clock.
An independent audit confirmed the charity spent its funds wisely.
A cool draft blew under the wooden door all winter night.
They bought a sunny garden plot near the edge of town.
The young violinist earned first rank at the regional festival.
The composer revised the orchestral score before opening night.
Apple orchards yield a rich harvest after a mild spring.
The town received a generous grant to restore the old library.
Each fishing boat respected the seasonal catch quota.
He pulled a wool cap tightly over his ears against the wind.
Sunlight warmed the polished oak floor of the dining room.
The family planned a modest travel budget for the autumn trip.
She penciled brief notes in the wide margin of her novel.
A small offset in the brickwork gave the wall an interesting pattern.
The tall runner crossed the grassy park with an easy stride.
The crew dropped the heavy iron anchor into the calm cove.
The dancer turned on a quick pivot at the center of the stage.
The ceramic teapot had a braided bamboo handle.
Every guest received a wooden token for a free cup of cider.
She checked the index at the back of the botanical guide.
The terraced hillside offered a sweeping view of the coastline.
Painted wooden panels lined the walls of the historic library.
He sent a handwritten birthday card from Kyoto last week.
Each museum guide wore a small enamel badge on their jacket.
She tucked a paper tab between the chapters of her cookbook.
Raindrops tapped softly against the tall glass window pane.
Colorful festival banners fluttered above the cobblestone street.
The seaside cafe printed a new lunch menu every Friday.
Blue ceramic tiles decorated the fountain in the old square.
A neat stack of firewood stood sheltered beside the shed.
The mountain trail wound steadily upward through birch woods.
The mail carrier followed the same coastal route for twenty years.
Deep tree roots held the steep riverbank together during storms.
A single crimson maple leaf drifted onto the garden bench.
They tied a simple knot at the end of the climbing rope.
The potter smoothed the rim along the upper edge of the bowl.
Fine brass mesh covered the kitchen window to keep out moths.
The dog buried a large soup bone behind the rose bushes.
The carpenter shaped a tight wooden joint without using nails.
The coastal road followed a sweeping curve above the cliffs.
A gentle wave washed seashells onto the wet morning sand.
Our voices echoed softly across the empty stone courtyard.
He felt a sharp spike of excitement as the curtain rose.
A sudden burst of laughter rose from the corner table.
Heavy summer rains caused the narrow creek to flood its banks.
The plumber cleared leaves from the blocked courtyard drain.
A slow leak in the watering can left a trail across the patio.
We heard the loud crash of thunder beyond the western ridge.
A hard freeze turned the shallow birdbath into solid ice.
The farmer led the chestnut mare back into her warm stall.
The rowing crews prepared for the annual river race on Sunday.
The potter watched the wet clay spin smoothly on the wheel.
Morning birdsong woke the campers before the sun came up.
""".splitlines()

# Pair related subjects and predicates within each scene. Each pair is grammatical
# on its own, including collective subjects in the travel and community scenes.
_SCENES = [
    (
        "Our neighbors|The twins|My grandparents|Two students|The new tenants",
        "planted tomatoes along the garden wall|brought fresh bread for everyone|"
        "fed the ducks at the pond|painted the front door blue|"
        "put up a shelf in the kitchen|bought a rug at the market|"
        "invited us over for lunch|borrowed a ladder to pick apples|"
        "took the dog out before breakfast|washed the curtains on a sunny day",
    ),
    (
        "We|The hikers|My cousins|Several visitors|The travelers",
        "caught the last bus home|asked a farmer for directions|"
        "walked for hours in the rain|made a fire on the beach|"
        "stopped to admire the view|took a narrow road through the hills|"
        "rented bicycles near the station|slept in a cabin by the lake|"
        "watched the sun disappear behind the mountains|crossed the border by train",
    ),
    (
        "The children|Our friends|The students|Three girls|My nephews",
        "learned to swim last summer|joined a choir at school|"
        "read a story about a lost puppy|won a prize for their drawings|"
        "built a castle out of sand|made paper boats after lunch|"
        "wrote a song for the festival|went skating on the frozen lake|"
        "played chess until dinner|picked wild berries beside the trail",
    ),
    (
        "The guests|Both families|Our hosts|The musicians|The volunteers",
        "shared a pot of tea|sang a familiar tune together|"
        "stayed until the last dance|laughed at the magician's jokes|"
        "watched the fireworks from the roof|tasted every kind of cake|"
        "helped tidy the hall|brought flowers for the bride|"
        "posed for a photograph under the trees|sat by the fire all evening",
    ),
    (
        "A soft breeze|The west wind|A sudden gust|The morning wind|A chilly breeze",
        "swept across the fields|shook the leaves above us|"
        "carried the smell of salt inland|made the curtains move|"
        "sent ripples across the pond|blew through the open door|"
        "stirred the tall grass|disturbed the surface of the water|"
        "filled the white sails|scattered petals over the path",
    ),
    (
        "The little bakery|A nearby cafe|The hotel kitchen|Our favorite restaurant|The corner shop",
        "closed early for the holiday|sold out of bread by noon|"
        "offered free coffee to nurses|opened again in April|"
        "started serving breakfast at seven|needed a new oven|"
        "hired two more people for the summer|ordered milk from a local farm|"
        "donated food to the shelter|raised its prices in January",
    ),
    (
        "My aunt|The teacher|Our youngest daughter|A retired nurse|The pianist",
        "spoke warmly about her childhood|sent us a postcard from Spain|"
        "learned Italian while living abroad|knitted a scarf for her sister|"
        "left her umbrella on the train|gave a talk at the library|"
        "spent a year writing a book|promised to visit next month|"
        "taught me to bake a pie|kept a diary for many years",
    ),
    (
        "The doctor|A local artist|The young farmer|The shopkeeper|Our uncle",
        "told us a story about the village|rode a bicycle to work|"
        "helped a stranger find the hospital|carried a basket of oranges|"
        "grew up in a small coastal town|offered us a ride home|"
        "knew the names of all the local birds|rested on a bench in the square|"
        "remembered the winter when the river froze|bought two tickets for the concert",
    ),
]

# Expanded everyday non-technical scenes for Stage 2 full 4:1 replay mix.
_EXTRA_SCENES = [
    (
        "The head chef|Our grandmother|The young baker|A visiting cook|My older sister|The innkeeper|Two apprentices|The pastry chef",
        "simmered a rich vegetable broth all morning|chopped fresh basil and garlic for the sauce|"
        "kneaded sourdough dough on the marble counter|roasted chestnuts over the glowing embers|"
        "packed warm dumplings into bamboo baskets|whisked sweet cream until soft peaks formed|"
        "arranged sliced peaches on a flaky tart|measured out fragrant cinnamon and ginger|"
        "toasted sesame seeds in a heavy iron skillet|poured hot jasmine tea into clay cups|"
        "pickled crisp radishes in glass jars|braised tender beef with star anise and soy|"
        "sprinkled sea salt over the fresh flatbread|steamed wild mushrooms with green onions",
    ),
    (
        "The harbor pilot|Two deckhands|The ferry captain|An old fisherman|A coast guard crew|The young sailor|The dockmaster|Our ferry guide",
        "checked the weather flag before leaving port|coiled thick hemp ropes along the wet deck|"
        "steered smoothly past the granite breakwater|spotted a pod of dolphins near the buoy|"
        "repaired torn fishing nets beside the boathouse|lowered the gangplank as passengers boarded|"
        "watched storm clouds gather over the outer islands|painted the wooden hull bright white|"
        "recorded the morning tide height in a ledger|unloaded crates of fresh mackerel at dawn|"
        "cleaned salt spray from the brass compass|guided the tall schooner toward the inner pier|"
        "hung lanterns along the timber jetty at dusk|listened to the distant foghorn across the strait",
    ),
    (
        "The museum curator|A history professor|The archive clerk|Two graduate fellows|A local historian|The restoration artist|The tour guide|An art collector",
        "cataloged bronze coins from the river excavation|cleaned centuries of dust from the oil canvas|"
        "translated handwritten letters from the nineteenth century|mounted silk scrolls inside climate cases|"
        "prepared informative labels for the autumn exhibit|photographed fragile pottery shards under soft light|"
        "traced trade routes across an antique atlas|verified the provenance of a carved ivory comb|"
        "lectured on maritime guilds to a packed hall|arranged porcelain bowls by dynasty and kiln|"
        "examined brushstrokes with a magnifying glass|restored faded gilding on the wooden altar|"
        "published a slender volume of folk ballads|opened the rare manuscript room to visitors",
    ),
    (
        "The symphony conductor|Our cello teacher|The lead violinist|A jazz trumpeter|The choir director|Two percussionists|The young flutist|The concert organist",
        "tuned every instrument before the evening rehearsal|practiced difficult scales for two quiet hours|"
        "marked tempo changes lightly in pencil|rehearsed the gentle adagio until it flowed|"
        "replaced a frayed bow hair backstage|chose an uplifting folk melody for the encore|"
        "guided the brass section through a tricky passage|listened intently to the hall acoustics|"
        "recorded a live chamber recital on Sunday|arranged traditional lullabies for four strings|"
        "warmed up with slow breathing exercises|thanked the audience with a modest bow|"
        "carried velvet instrument cases up the stone steps|welcomed nervous students to their first recital",
    ),
    (
        "The head gardener|A botanist|My grandfather|Two park rangers|The nursery owner|A bee keeper|The orchardist|Our neighbor",
        "pruned overgrown rose bushes after the last frost|scattered wildflower seeds along the sunny slope|"
        "mulched the berry beds with shredded pine bark|grafted sweet pear branches onto sturdy rootstock|"
        "harvested ripe figs before the birds arrived|watered tender lettuce seedlings at sunrise|"
        "built a cedar trellis for climbing jasmine|labeled each medicinal herb in neat rows|"
        "collected rainwater in painted wooden barrels|trimmed the boxwood hedge with sharp shears|"
        "dug rich compost into the vegetable trenches|wrapped young citrus trees against the cold wind|"
        "pressed autumn fern fronds inside heavy books|inspected the beehives after a warm afternoon",
    ),
    (
        "The master carpenter|A stone mason|The glassblower|A ceramic potter|The weaver|A watchmaker|The bookbinder|A silversmith",
        "planed smooth walnut planks with steady strokes|carved delicate floral reliefs into limestone|"
        "shaped molten amber glass into slender vases|glazed stoneware mugs in deep cobalt blue|"
        "wove indigo wool threads across a wooden loom|oiled tiny brass gears beneath a bright lamp|"
        "stitched linen signatures onto raised cords|hammered hammered silver bracelets by hand|"
        "sharpened steel chisels on a wet whetstone|fitted mortise joints without a single nail|"
        "fired earthenware bowls in a wood-burning kiln|dyed raw silk skeins with crushed walnut hulls|"
        "polished a curved violin neck until it shone|sketched careful measurements in a pocket notebook",
    ),
    (
        "The expedition leader|Two mountain guides|A wildlife photographer|The botanist|Our camp cook|Three backpackers|A geology student|The trail volunteer",
        "pitched canvas tents beside the glacial stream|boiled fresh snow for hot ginger tea|"
        "tracked elusive mountain goats along the ridge|packed waterproof maps into sealed pouches|"
        "cleared fallen pine trunks from the switchbacks|sketched layered cliff strata in a field journal|"
        "checked climbing harnesses before crossing the pass|watched golden eagles circle above the gorge|"
        "built a low stone windbreak near the campfire|shared dried apricots and roasted almonds at noon|"
        "waded carefully across the cold braided river|photographed alpine gentians blooming near the snowline|"
        "marked the misty ridge trail with painted cairns|descended into the pine valley before twilight",
    ),
    (
        "The village doctor|A pediatric nurse|The pharmacist|Our family dentist|A physical therapist|The midwife|Two paramedics|The clinic receptionist",
        "checked every patient's blood pressure calmly|explained the herbal tea recipe in plain words|"
        "prepared sterile bandages for the rural clinic|visited elderly residents after the snowstorm|"
        "kept accurate vaccination records in tidy folders|taught gentle stretching exercises for sore backs|"
        "organized donated eyeglasses by prescription strength|reassured a worried parent with quiet patience|"
        "delivered fresh medicine across the flooded bridge|reminded everyone to drink water during summer heat|"
        "checked the clinic's cold storage every morning|listened closely to each visitor's concerns|"
        "arranged follow-up appointments for the next Tuesday|decorated the waiting room with bright drawings",
    ),
    (
        "The young astronomer|Our physics teacher|A planetarium guide|Two amateur stargazers|The observatory keeper|A retired navigator|The science writer|Three high schoolers",
        "aligned the brass telescope toward the western horizon|tracked Jupiter's four bright moons after midnight|"
        "sketched lunar craters along the shadow line|waited patiently for a clear winter sky|"
        "explained why autumn constellations shift each month|recorded meteor streaks on a long exposure|"
        "cleaned dust gently from the primary mirror|plotted the coming solar eclipse on a wall chart|"
        "shared warm cocoa on the chilly observatory roof|compared star charts from two different centuries|"
        "measured twilight brightness after the sun went down|pointed out the faint band of the Milky Way|"
        "lectured on ocean tides and lunar phases|packed heavy tripods back into the van at dawn",
    ),
    (
        "The newspaper editor|A sports reporter|The photojournalist|Our neighborhood columnist|A radio host|Two documentary makers|The proofreader|A freelance essayist",
        "interviewed retired railway workers at the depot|verified every historical date before going to press|"
        "photographed the lantern parade in the rain|edited a heartfelt profile of the town librarian|"
        "recorded coastal fishermen describing winter storms|trimmed three paragraphs to fit the front page|"
        "checked the spelling of every street name twice|gathered recipes from five local bakeries|"
        "broadcast live updates from the harvest fair|transcribed cassette tapes from thirty years ago|"
        "wrote a thoughtful review of the autumn play|searched old microfilms for the bridge's opening day|"
        "met community leaders at the coffee shop|printed extra copies for the weekend festival",
    ),
    (
        "The theater director|Our stage designer|The costume seamstress|A lighting technician|The lead actress|Two puppeteers|The playwright|A voice coach",
        "painted rolling hills onto the canvas backdrop|adjusted warm amber spotlights above the apron|"
        "altered velvet cloaks before dress rehearsal|guided young actors through their opening monologues|"
        "repaired wooden marionette strings backstage|rewrote the final dialogue for stronger rhythm|"
        "arranged vintage chairs across the parlor set|practiced clear projection toward the upper balcony|"
        "checked every prop table ten minutes before curtain|collected handbills after the matinee ended|"
        "cued gentle rain sounds from the side wing|welcomed schoolchildren to a backstage tour|"
        "folded silk curtains carefully into cedar trunks|celebrated opening night with apple cider",
    ),
    (
        "The elementary principal|Our math teacher|The school librarian|A swim coach|The art instructor|Two kindergarten aides|The bus driver|Our debate mentor",
        "arranged picture books along the low wooden shelves|prepared colorful paper lanterns for art class|"
        "cheered loudly from the edge of the swimming pool|helped shy newcomers find seats at lunch|"
        "decorated the hallway bulletin board with autumn leaves|checked attendance calmly before the field trip|"
        "organized a Saturday chess tournament in the gym|taught fifth graders how to fold paper cranes|"
        "repaired wobbly wooden desks during summer break|read classic fables aloud every Friday afternoon|"
        "guided children safely across the snowy crosswalk|planted sunflower seeds in small clay pots|"
        "praised thoughtful questions during the morning assembly|sorted watercolor brushes by size after class",
    ),
    (
        "The dairy farmer|A sheep herder|The beekeeper|Two vineyard hands|Our cousin on the ranch|The grain miller|An olive grower|A tea planter",
        "milked the spotted cows before the mist cleared|guided wooly sheep down from the high pasture|"
        "spun golden clover honey from fresh combs|picked ripe purple grapes into wicker baskets|"
        "mended split rail fences along the north meadow|ground roasted wheat between heavy millstones|"
        "pressed green olives in the cool stone barn|plucked tender young tea leaves on the misty ridge|"
        "stacked fragrant alfalfa bales inside the loft|checked irrigation ditches after the evening shower|"
        "loaded sacks of sweet potatoes onto the flatbed|fed cracked corn to the hens beside the coop|"
        "repaired a creaking wooden wagon wheel|watched red-tailed hawks glide above the plowed field",
    ),
    (
        "The marathon runner|Our tennis coach|The young archer|Two kayak paddlers|A figure skater|The mountain cyclist|A veteran swimmer|The gymnastics trainer",
        "stretched slowly along the riverfront jogging path|practiced crisp backhand volleys before sunrise|"
        "aimed steadily at the straw target across the lawn|glided silently through calm cypress reeds|"
        "perfected a clean triple spin on fresh ice|tuned bicycle brakes before the steep hill climb|"
        "counted steady laps across the sunlit outdoor pool|chalked both hands prior to the parallel bars|"
        "logged weekly mileage in a worn spiral notebook|cooled down with a brisk walk under the pines|"
        "adjusted racing cleats after the morning drizzle|packed extra socks and bananas for the meet|"
        "studied wind direction across the open stadium|congratulated rivals warmly at the finish line",
    ),
    (
        "The stationmaster|A veteran conductor|The dining car chef|Two railway mechanics|A sleepy commuter|Our travel companion|The ticket clerk|A postal sorter",
        "announced the express departure over the brass speaker|punched paper tickets along the crowded aisle|"
        "served steaming noodle bowls as mountains rolled past|inspected steel couplings under the platform lamps|"
        "watched terraced rice fields blur beyond the window|stored canvas suitcases on the overhead rack|"
        "handed out folded timetable brochures at window three|sorted canvas mailbags by coastal province|"
        "waved a green lantern as the night train departed|brewed strong black coffee in the sleeper car|"
        "pointed out an ancient pagoda across the river|checked pocket watches against the station clock|"
        "swept snow off the iron boarding steps|greeted returning students with a friendly smile",
    ),
    (
        "The young architect|A landscape designer|The structural engineer|Our city planner|Two restoration masons|The interior decorator|A timber framer|The lighting consultant",
        "sketched a sunlit courtyard surrounded by brick arches|chose native maples for the shaded pedestrian plaza|"
        "measured roof beam spans in the historic warehouse|proposed wider bicycle lanes beside the canal|"
        "matched lime mortar color to the original stonework|selected warm linen drapes for the reading room|"
        "planned wide eaves to shelter windows from summer rain|tested soft indirect lamps along the gallery wall|"
        "modeled daylight shadows using a cardboard scale house|preserved an old stone well inside the new park|"
        "compared bamboo flooring samples under morning light|reviewed drainage slopes after a heavy downpour|"
        "designed curved wooden benches around the fountain|walked the quiet neighborhood block at dusk",
    ),
    (
        "The elderly bookseller|A calligrapher|The stationery maker|Two antique dealers|A quiet poet|The map restorer|Our neighborhood cobbler|The tea merchant",
        "stacked clothbound novels neatly in the front window|ground pine soot ink on a smooth slate stone|"
        "pressed handmade mulberry paper onto drying boards|dusted brass candlesticks beside the glass counter|"
        "jotted brief verses on the back of a train receipt|mended torn parchment corners with Japanese tissue|"
        "stitched new leather soles onto well-worn boots|weighed aged oolong leaves on a small brass scale|"
        "recommended an obscure travelogue to a regular guest|wrapped fragile porcelain cups in soft cotton|"
        "framed a faded woodblock print of autumn cranes|hung a hand-painted wooden sign above the doorway|"
        "brewed roasted barley tea for visitors on cold days|locked the cedar shutters at half past eight",
    ),
    (
        "The marine biologist|A forest ecologist|Two bird watchers|The river warden|A glacier researcher|Our national park guide|A soil scientist|The wildlife rescuer",
        "counted nesting sea turtles along the quiet beach|measured trunk diameters in the old-growth cedar grove|"
        "spotted migrating cranes resting beside the marsh|tested dissolved oxygen in the clear mountain creek|"
        "logged seasonal ice retreat using fixed brass stakes|explained how lichen grows slowly on bare granite|"
        "collected damp loam samples beneath fallen oaks|nursed an injured barn owl back to full flight|"
        "mapped coral reef recovery around the southern cove|recorded frog calls beside the lily pond at night|"
        "removed tangled nylon lines from the rocky shoreline|banded young ospreys gently inside their cliff nest|"
        "noted early cherry blossoms three weeks ahead of normal|led families quietly along the boardwalk trail",
    ),
    (
        "My younger brother|Our eldest aunt|Two distant cousins|The newlyweds|My childhood friend|Our retired neighbor|The host family|My college roommate",
        "adopted a cheerful ginger cat from the shelter|organized old photo albums into dated boxes|"
        "baked sesame mooncakes for the autumn reunion|repainted the wooden porch swing soft sage green|"
        "planted fragrant osmanthus saplings near the fence|mailed homemade plum jam to relatives up north|"
        "hosted a lively dumpling party on New Year's Eve|spent Sunday morning browsing the flea market|"
        "repaired a squeaky rocking chair in the sunroom|learned three folk songs on an acoustic guitar|"
        "framed a watercolor painting of our hometown bridge|took a slow evening stroll around the lotus lake|"
        "shared funny stories from twenty summers ago|promised to meet again before the spring holidays",
    ),
    (
        "A sudden summer shower|The crisp autumn air|Soft winter sunlight|A blanket of morning fog|The warm spring rain|Gentle evening twilight|A brisk mountain breeze|Bright noon sunshine",
        "cooled the dusty cobblestones within minutes|turned the hillside maples bright amber and red|"
        "slanted gently across the quiet library tables|softened the outlines of the distant stone bridge|"
        "awakened green bamboo shoots along the garden wall|painted the calm river surface pale violet|"
        "carried the faint scent of wild plum blossoms|sparkled across ripples in the harbor basin|"
        "drifted steadily eastward over the tiled roofs|settled quietly into the wooded river valley|"
        "encouraged neighbors to bring chairs onto the porch|made the wet slate courtyard gleam like glass|"
        "lifted slowly from the terraced tea hills|lingered softly around the old bell tower",
    ),
    (
        "The seaside inn|A hilltop teahouse|The wooden windmill|Our town library|The stone abbey|A quiet botanical garden|The old lighthouse|The riverside market",
        "welcomed weary travelers with warm ginger soup|overlooked three winding bends of the clear river|"
        "stood gracefully above fields of golden barley|opened a sunlit reading room for young children|"
        "echoed with bells every morning at six o'clock|featured rare camellias blooming through winter|"
        "guided wooden cargo boats safely past the reef|filled the morning air with roasting chestnuts|"
        "celebrated its hundredth anniversary last autumn|sheltered hikers during an unexpected thunderstorm|"
        "displayed handwoven baskets crafted in nearby hills|attracted painters from across the province|"
        "closed its heavy oak gates promptly at sunset|remained everyone's favorite gathering spot on weekends",
    ),
    (
        "The ferry passengers|Several exchange students|A troupe of acrobats|Five birding enthusiasts|Two retired teachers|A group of sketch artists|Three cycling friends|Our walking club",
        "admired snow-capped peaks from the upper deck|sampled spicy street noodles after the rain stopped|"
        "rehearsed ribbon dances in the sunlit courtyard|raised binoculars toward the reed beds at dawn|"
        "compared favorite mysteries over cups of green tea|filled linen sketchbooks with doorway studies|"
        "paused beside an ancient stone bridge for water|followed the quiet towpath for six easy miles|"
        "shared umbrellas on the walk back to the inn|chatted warmly with the owner of the fruit stand|"
        "listened to street musicians playing near the arch|took a slow wooden boat across the misty lake|"
        "bought hand-carved wooden spoons as souvenirs|returned home tired and happy before dinner",
    ),
    (
        "The veteran florist|An experienced tailor|The neighborhood barber|A bicycle mechanic|The clock repairer|A piano tuner|The shoe maker|A lantern craftsman",
        "trimmed fresh peony stems at a sharp angle|measured wool tweed carefully for a winter coat|"
        "kept antique mirrors gleaming above the sink|trued a bent rear wheel with practiced fingers|"
        "regulated a brass pendulum chime to the second|listened closely for faint beats in the upper notes|"
        "waxed strong linen thread before stitching leather|stretched thin silk across delicate bamboo ribs|"
        "greeted every customer by name with a smile|swept wooden shavings cleanly beneath the workbench|"
        "displayed seasonal creations beside the glass window|passed down careful habits to a young apprentice|"
        "kept jars of spare buttons sorted by shade|opened shop promptly at eight every weekday",
    ),
    (
        "The coastal train|A wooden river barge|The red tramcar|A small mail plane|The mountain cable car|A horse-drawn carriage|The harbor water taxi|A bright yellow ferry",
        "glided smoothly past rocky cliffs and tide pools|carried sacks of fragrant rice down toward the delta|"
        "clanged its cheerful bell along the tree-lined avenue|landed gently on the grassy island airstrip|"
        "climbed steadily above misty cedar forests|rolled quietly along the shaded park loop|"
        "crossed the busy shipping channel in ten minutes|docked neatly beside the weathered timber pier|"
        "paused briefly at every small fishing village|brought fresh newspapers and letters before nine|"
        "offered clear views of the sunset over the bay|waited patiently for late passengers to board|"
        "shook slightly as it crossed the iron truss bridge|completed its final evening run right on schedule",
    ),
]

_TIME_ENDINGS = (
    "before breakfast",
    "after lunch",
    "by early afternoon",
    "just before sunset",
    "on Saturday morning",
    "during the spring festival",
    "under a clear sky",
    "without any hurry",
)


def _stage1_sentences() -> list[str]:
    general = [
        f"{subject} {predicate}."
        for subjects, predicates in _SCENES
        for subject in subjects.split("|")
        for predicate in predicates.split("|")
    ]
    return general + CONTRASTS


def replay_sentences(target: int = 500) -> list[str]:
    """Return 500 exact Stage 1 replay sentences by default, or expand cleanly for Stage 2 full."""
    if target < 1:
        raise ValueError("target must be positive")
    base = _stage1_sentences()
    if target <= len(base):
        return base[:target]

    extra: list[str] = list(EXTRA_CONTRASTS)
    for subjects, predicates in _EXTRA_SCENES:
        subj_list = subjects.split("|")
        pred_list = predicates.split("|")
        for subject in subj_list:
            for predicate in pred_list:
                extra.append(f"{subject} {predicate}.")

    # Additional varied time-framed sentences from the second half of extra scenes if needed.
    if len(base) + len(extra) < target:
        for idx, (subjects, predicates) in enumerate(_EXTRA_SCENES):
            ending = _TIME_ENDINGS[idx % len(_TIME_ENDINGS)]
            subj_list = subjects.split("|")
            pred_list = predicates.split("|")
            for s_i, subject in enumerate(subj_list):
                for p_i, predicate in enumerate(pred_list):
                    if (s_i + p_i) % 2 == 0 and ending not in predicate:
                        extra.append(f"{subject} {predicate} {ending}.")

    seen = {s.casefold() for s in base}
    combined = list(base)
    for sentence in extra:
        key = sentence.casefold()
        if key not in seen:
            seen.add(key)
            combined.append(sentence)
            if len(combined) >= target:
                break
    if len(combined) < target:
        raise ValueError(f"insufficient unique replay sentences: requested {target}, available {len(combined)}")
    return combined[:target]
