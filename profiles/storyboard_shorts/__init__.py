"""Vertical sibling of the storyboard profile.

Posts to the same account: a vertical cut is the same channel's content
in a different shape, which is what channels.key_for assumes unless a
profile says otherwise.
"""

from ..storyboard import style
from . import visuals

__all__ = ["style", "visuals"]
PROFILE_NAME = "storyboard_shorts"
DEFAULT_VOICE = "chandan_en"
MOTION = "kenburns"

# What the pictures look like. Read by pipeline/images.py, which falls
# back to a photographic style when a profile says nothing -- and that
# default fought the story contract, which was asking for a storybook
# illustration at the same time. One source now, and it is this one.
IMAGE_STYLE = (
    "3D animated film still, stylised character animation, "
    "soft global illumination, warm saturated color, "
    "rounded shapes, shallow depth of field"
)

# Instagram weights the leading tags most heavily.
# Ordered by how people actually search for this, most specific first.
# YouTube shows the first three above the title, so those three have to
# earn their place: they name the collection, the kind of story, and
# who it is for.
# Ordered for an American audience of roughly three adults to every two
# children. The first three are what YouTube shows above the title.
#
# "#panchatantra" led until the channel was aimed at the United States,
# where almost nobody is searching for it -- it names the collection
# honestly and belongs here, but not in the three slots that have to do
# the finding. "#fables" and "#folktales" are what an American viewer
# actually types.
HASHTAGS = (
    "#fables", "#folktales", "#moralstories",
    "#storytime", "#shortstories", "#animalstories",
    "#panchatantra", "#aesop", "#bedtimestories",
    "#storiesforkids", "#moralstory", "#englishstories",
)

# Appended to the title, because a title that says only "The Monkey and
# the Crocodile" competes with every other telling of it. The suffix is
# what somebody actually types.
# Leads with what it is, then names the collection. "Panchatantra"
# alone tells an American viewer nothing about whether they want to
# watch; "An Ancient Fable" does, and the collection still gets its
# credit.
TITLE_SUFFIX = "An Ancient Fable | Panchatantra Moral Story"

# Roughly three adults to every two children. Stated rather than
# inferred from hashtags, because it decides how the story is
# written and how hard the content filter holds -- and because
# "made for kids" on YouTube is a separate switch with its own
# consequences, which this does not touch.
AUDIENCE = "family"

# Named in the description. Traditional tales are public domain, and
# saying which collection a story comes from is both honest and the
# phrase people search.
STORY_SOURCE = "Panchatantra"

YOUTUBE_CATEGORY_ID = "27"
LANGUAGE = "en"

# What a trending headline has to mention before it counts as relevant
# to a channel that retells fables. The first list was inherited from
# when this was a finance-and-history channel -- space, ocean, empire,
# shipwreck, fossil -- and matched nothing a fable is about, which is
# one reason the proposer reported zero topics every run. These are the
# words that actually appear in the titles of stories like these.
TREND_KEYWORDS = (
    "fable", "folk tale", "folktale", "moral", "story", "stories",
    "bedtime", "legend", "myth", "parable", "tale",
    "king", "jackal", "lion", "monkey", "crow", "tortoise", "elephant",
    "clever", "greed", "friendship", "trickster", "wisdom", "foolish",
)
