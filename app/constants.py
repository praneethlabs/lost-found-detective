"""Domain constants, scoring weights, campus zones, and security limits."""

from typing import Dict, List, Set, Tuple

APP_TITLE = "Lost & Found Detective"
APP_VERSION = "1.0.0"

# Status & operational messages
GEMINI_STATUS_CONNECTED = "Gemini: connected"
GEMINI_STATUS_OFFLINE = "Gemini: offline (rule-based matching)"
RATE_LIMIT_EXCEEDED_MSG = "Rate limit exceeded. Please wait before retrying."
DEFAULT_ZONE_KEY = "student_union"
FALLBACK_EMBEDDING_KEY = "deterministic-fallback-v1"
MAX_AGENT_LOG_ENTRIES = 500
MAX_TIME_SKEW_SECONDS = 900
PICKUP_SLOT_LEAD_HOURS = 2
PICKUP_SLOT_DURATION_HOURS = 1
MIN_VERIFICATION_CLUES = 1
MAX_VERIFICATION_CLUES = 2
MIN_PASS_MATCH_COUNT = 2
MIN_PASS_SCORE_PERCENT = 60.0
MIN_SINGLE_CHECK_PASS_SCORE = 40.0
DEFAULT_LOG_LIMIT = 100
MAX_LOG_LIMIT = 250

# Allowed image formats and upload constraints
ALLOWED_IMAGE_MIME_TYPES: Set[str] = {
    "image/jpeg",
    "image/png",
    "image/webp",
}
MIME_TO_EXTENSION: Dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_IMAGE_DIMENSION_PX = 1024
IMAGE_COMPRESSION_QUALITY = 82

# Scoring weights (must sum to 1.0)
SCORE_WEIGHTS: Dict[str, float] = {
    "attribute_visual": 0.35,
    "description_embedding": 0.30,
    "time_proximity": 0.15,
    "location_proximity": 0.20,
}

# Item categories
ITEM_CATEGORIES: List[str] = [
    "electronics",
    "wallet_bag",
    "keys",
    "id_card",
    "eyewear",
    "clothing",
    "bottle_tumbler",
    "books_notes",
    "jewelry_watch",
    "other",
]

# Compatible category pairs for pre-filtering before AI calls
COMPATIBLE_CATEGORIES: Dict[str, Set[str]] = {
    "electronics": {"electronics", "other"},
    "wallet_bag": {"wallet_bag", "id_card", "other"},
    "keys": {"keys", "other"},
    "id_card": {"id_card", "wallet_bag", "other"},
    "eyewear": {"eyewear", "other"},
    "clothing": {"clothing", "other"},
    "bottle_tumbler": {"bottle_tumbler", "other"},
    "books_notes": {"books_notes", "other"},
    "jewelry_watch": {"jewelry_watch", "other"},
    "other": set(ITEM_CATEGORIES),
}

# Campus zones with coordinates (lat, lon), adjacency, and designated pickup point
CAMPUS_ZONES: Dict[str, Dict[str, object]] = {
    "main_library": {
        "label": "Main Library",
        "lat": 37.4275,
        "lon": -122.1700,
        "adjacent": ["science_quad", "student_union"],
        "pickup_point": "Main Library Front Information Desk",
    },
    "student_union": {
        "label": "Student Union & Cafeteria",
        "lat": 37.4241,
        "lon": -122.1708,
        "adjacent": ["main_library", "sports_complex", "transit_plaza"],
        "pickup_point": "Student Union Central Lost & Found Counter",
    },
    "science_quad": {
        "label": "Science & Engineering Quad",
        "lat": 37.4289,
        "lon": -122.1742,
        "adjacent": ["main_library", "arts_hall"],
        "pickup_point": "Engineering Atrium Security Kiosk",
    },
    "sports_complex": {
        "label": "Athletics & Recreation Center",
        "lat": 37.4310,
        "lon": -122.1620,
        "adjacent": ["student_union", "residence_north"],
        "pickup_point": "Recreation Center Check-In Desk",
    },
    "residence_north": {
        "label": "North Residence Halls",
        "lat": 37.4335,
        "lon": -122.1680,
        "adjacent": ["sports_complex", "arts_hall"],
        "pickup_point": "North Housing Service Center",
    },
    "arts_hall": {
        "label": "Arts & Humanities Hall",
        "lat": 37.4265,
        "lon": -122.1765,
        "adjacent": ["science_quad", "residence_north", "transit_plaza"],
        "pickup_point": "Arts Hall Lobby Reception",
    },
    "transit_plaza": {
        "label": "Campus Transit & Shuttle Plaza",
        "lat": 37.4222,
        "lon": -122.1675,
        "adjacent": ["student_union", "arts_hall"],
        "pickup_point": "Campus Safety & Transit Office (Building T1)",
    },
}

# Brand normalization aliases so model names match parent brands
BRAND_ALIASES: Dict[str, str] = {
    "apple": "Apple",
    "macbook": "Apple",
    "iphone": "Apple",
    "ipad": "Apple",
    "airpods": "Apple",
    "samsung": "Samsung",
    "galaxy": "Samsung",
    "sony": "Sony",
    "bose": "Bose",
    "dell": "Dell",
    "hp": "HP",
    "lenovo": "Lenovo",
    "hydroflask": "HydroFlask",
    "hydro flask": "HydroFlask",
    "yeti": "Yeti",
    "nalgene": "Nalgene",
    "ray-ban": "Ray-Ban",
    "oakley": "Oakley",
    "herschel": "Herschel",
    "patagonia": "Patagonia",
    "north face": "North Face",
    "nike": "Nike",
    "adidas": "Adidas",
    "fjallraven": "Fjallraven",
    "tile": "Tile",
    "anker": "Anker",
    "logitech": "Logitech",
    "nintendo": "Nintendo",
    "kindle": "Amazon",
    "pixel": "Google",
    "casio": "Casio",
    "seiko": "Seiko",
}

# Rule-based fallback keywords for offline/degraded mode
CATEGORY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "electronics": (
        "laptop",
        "macbook",
        "phone",
        "iphone",
        "pixel",
        "ipad",
        "tablet",
        "airpods",
        "earbuds",
        "headphones",
        "charger",
        "camera",
        "kindle",
        "usb",
    ),
    "wallet_bag": (
        "wallet",
        "purse",
        "backpack",
        "bag",
        "tote",
        "satchel",
        "pouch",
        "cardholder",
        "luggage",
    ),
    "keys": ("key", "keys", "keychain", "fob", "lanyard", "carabiner"),
    "id_card": ("id", "badge", "passport", "license", "student card", "access card"),
    "eyewear": ("glasses", "sunglasses", "spectacles", "ray-ban", "case"),
    "clothing": ("jacket", "hoodie", "coat", "scarf", "hat", "cap", "sweater", "gloves"),
    "bottle_tumbler": ("bottle", "hydroflask", "tumbler", "thermos", "yeti", "mug", "flask"),
    "books_notes": ("book", "notebook", "textbook", "journal", "binder", "folder"),
    "jewelry_watch": ("watch", "ring", "bracelet", "necklace", "earring", "fitbit", "apple watch"),
}

COMMON_COLORS: Tuple[str, ...] = (
    "black",
    "white",
    "silver",
    "gray",
    "grey",
    "blue",
    "navy",
    "red",
    "green",
    "olive",
    "yellow",
    "gold",
    "pink",
    "purple",
    "brown",
    "tan",
    "orange",
    "teal",
)

COMMON_MATERIALS: Tuple[str, ...] = (
    "leather",
    "metal",
    "aluminum",
    "stainless steel",
    "plastic",
    "fabric",
    "canvas",
    "nylon",
    "silicone",
    "glass",
    "wood",
    "cotton",
    "denim",
)

STOPWORDS: Set[str] = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "but",
    "in",
    "on",
    "at",
    "to",
    "for",
    "of",
    "with",
    "by",
    "from",
    "is",
    "was",
    "it",
    "my",
    "i",
    "near",
    "around",
    "very",
    "this",
    "that",
    "has",
    "have",
    "had",
    "there",
    "left",
    "lost",
    "found",
}
