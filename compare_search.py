"""Small hand-labelled retrieval check. No chat planner, network calls or orders."""

import os

import commerce
import embeddings
import retrieval
from store import Profile

QUERIES = [
    ("tangy crunchy street snack", "Bhel Puri"),
    ("creamy lentil curry", "Dal Makhani"),
    ("steamed breakfast", "Idli Sambar"),
    ("rich chocolate cake", "Chocolate Brownie"),
    ("minty water filled shells", "Pani Puri"),
    ("khatta meetha street chaat", "Pani Puri|Bhel Puri"),
    ("crispy south indian breakfast", "Masala Dosa|Mysore Masala Dosa|Medu Vada"),
    ("something like dal and rice in one pot", "Millet Khichdi"),
    ("stuffed potato flatbread", "Aloo Paratha"),
    ("ghar jaisa khana", "Veg Thali|Millet Khichdi|Dal Makhani"),
    ("fried potato in a bun", "Vada Pav"),
    ("cottage cheese gravy", "Kadai Paneer|Paneer Butter Masala"),
    ("gol gappe", "Pani Puri"),
    ("puffed rice with chutneys", "Bhel Puri"),
    ("soft rice cakes", "Idli Sambar"),
    ("sweet syrup balls", "Gulab Jamun"),
    ("हल्का नाश्ता", "Idli Sambar|Rava Upma|Sprouts Chaat"),
    ("आलू का पराठा", "Aloo Paratha"),
    ("पानी पूरी", "Pani Puri"),
    ("दाल मखनी", "Dal Makhani"),
    ("चना और भटूरा", "Chole Bhature"),
    ("खिचड़ी", "Millet Khichdi"),
    ("डोसा", "Masala Dosa|Mysore Masala Dosa"),
    ("गुलाब जामुन", "Gulab Jamun"),
]


def hits(profile, text, targets, hybrid):
    os.environ["TWIGGY_EMBEDDINGS"] = "auto" if hybrid else "off"
    result = commerce.search(profile, commerce.Filters(preference=text))
    dishes = sorted(
        (dish for place in result.restaurants for dish in place.matches),
        key=lambda dish: -dish.score,
    )
    ranked = list(dict.fromkeys(retrieval.family(dish.name) for dish in dishes))
    return bool(targets.intersection(ranked[:3])), result.retrieval


def main():
    os.environ["TWIGGY_EMBEDDINGS"] = "auto"
    if not embeddings.enabled() or retrieval.index() is None:
        raise SystemExit("Run python embeddings.py first.")
    rows = []
    for city in ["Bengaluru", "Delhi", "Mumbai"]:
        profile = Profile(city=city)
        available = {
            retrieval.family(dish["name"])
            for dish in commerce.dishes.values()
            if (restaurant := commerce.restaurants[dish["restaurant_id"]])["city"]
            == city
            and restaurant["is_open"]
            and commerce.allowed(dish, profile)
        }
        for text, labels in QUERIES:
            targets = set(labels.split("|"))
            if not targets.intersection(available):
                continue
            baseline, _ = hits(profile, text, targets, False)
            candidate, mode = hits(profile, text, targets, True)
            rows.append((baseline, candidate, mode))
            if baseline != candidate:
                print("Gain" if candidate else "Loss", city, text)
    print("Eligible city and preference pairs", len(rows))
    print("BM25 top-three hits", sum(a for a, _, _ in rows))
    print("Hybrid enabled top-three hits", sum(b for _, b, _ in rows))
    print("Used both rankers", sum(mode == "hybrid" for _, _, mode in rows))


if __name__ == "__main__":
    main()
