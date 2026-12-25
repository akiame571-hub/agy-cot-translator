"""Original English replay material. No network or external corpus required."""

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


def replay_sentences() -> list[str]:
    general = [
        f"{subject} {predicate}."
        for subjects, predicates in _SCENES
        for subject in subjects.split("|")
        for predicate in predicates.split("|")
    ]
    return general + CONTRASTS
